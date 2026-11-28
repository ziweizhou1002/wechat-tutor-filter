# -*- coding: utf-8 -*-
"""
微信家教群单子自动筛选工具 (v1.1.0 模块化主调度入口)
全程严格只读，绝不向任何微信群或联系人发送消息。
"""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import logging
import os
import re
import sys
import time
from typing import Callable, Optional

from core import __version__
from core.amap import GeoCache, evaluate_address, evaluate_address_with_error, haversine_distance
from core.config import (
    AppConfig,
    BASE_DIR,
    DESKTOP_DIR,
    ENV_FILE,
    GEO_CACHE_FILE,
    LOG_FILE,
    RESULT_FILE,
    STATE_FILE,
    load_config,
    load_env,
    parse_target_groups,
    validate_config,
)
from core.llm import (
    ask_deepseek_filter,
    check_spoken_english_requirement,
    check_teacher_gender_requirement,
    classify_subject,
    extract_closed_orders,
    extract_order_number,
    extract_teacher_requirement,
    extract_tutoring_time,
    get_content_fingerprint,
    is_english_subject,
    local_quick_filter,
)
from core.notifier import (
    clean_closed_orders_from_desktop_file,
    clean_overtime_orders_from_desktop_file,
    ensure_health_state,
    record_component_failure,
    record_component_success,
    send_bark_push,
    send_windows_toast,
    write_hit_to_desktop,
)
from core.tracememo import ensure_tracememo_running, fetch_group_messages, get_tracememo_token

# ---------------------------------------------------------------------------
# 向后兼容的模块级配置导出
# ---------------------------------------------------------------------------
CONFIG = load_env(ENV_FILE)
APP_CONFIG = load_config(ENV_FILE)
TARGET_GROUPS = APP_CONFIG.target_groups
TARGET_ROOM_ID = APP_CONFIG.target_room_id
TARGET_ROOM_NAME = APP_CONFIG.target_room_name
TRACEMEMO_API_URL = APP_CONFIG.tracememo_api_url
TRACEMEMO_EXE_PATH = APP_CONFIG.tracememo_exe_path
DEEPSEEK_API_KEY = APP_CONFIG.deepseek_api_key
DEEPSEEK_BASE_URL = APP_CONFIG.deepseek_base_url
DEEPSEEK_MODEL = APP_CONFIG.deepseek_model
AMAP_API_KEY = APP_CONFIG.amap_api_key
FILTER_CITY = APP_CONFIG.filter_city
CENTER_NAME = APP_CONFIG.center_name
CENTER_LNG = APP_CONFIG.center_lng
CENTER_LAT = APP_CONFIG.center_lat
METRO_STATION_LOC = APP_CONFIG.metro_station_loc
MIN_PRICE = APP_CONFIG.min_price
BARK_KEY = APP_CONFIG.bark_key
GEO_CACHE_TTL_DAYS = APP_CONFIG.geo_cache_ttl_days
ALERT_COOLDOWN_HOURS = APP_CONFIG.alert_cooldown_hours


def configure_logging(log_file: str = LOG_FILE) -> None:
    """配置 UTF-8 控制台与文件日志（兼容 pythonw.exe 无控制台静默运行）。"""
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if sys.stderr is not None and hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    handlers: list[logging.Handler] = [logging.FileHandler(log_file, encoding="utf-8")]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers,
        force=True,
    )


def load_state(state_file: str = STATE_FILE) -> dict:
    """读取持久化状态文件，无缝兼容 v1.0.0 state.json 结构。"""
    default_state = {
        "last_msg_id": 0,
        "group_cursors": {},
        "processed_ids": [],
        "pushed_order_numbers": [],
        "pushed_content_hashes": [],
        "closed_order_numbers": [],
    }
    if state_file and os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                data = json_load_safe(f.read())
                if isinstance(data, dict):
                    for k, v in default_state.items():
                        if k not in data:
                            data[k] = v if not isinstance(v, (dict, list)) else type(v)(v)
                    ensure_health_state(data)
                    return data
        except Exception:
            pass
    ensure_health_state(default_state)
    return default_state


def json_load_safe(raw: str):
    import json

    return json.loads(raw)


def save_state(state: dict, state_file: str = STATE_FILE) -> None:
    """原子写入状态文件并控制历史记录体积上限。"""
    import json

    try:
        if len(state.get("processed_ids", [])) > 2000:
            state["processed_ids"] = state["processed_ids"][-1500:]
        if len(state.get("pushed_order_numbers", [])) > 1500:
            state["pushed_order_numbers"] = state["pushed_order_numbers"][-1000:]
        if len(state.get("pushed_content_hashes", [])) > 1500:
            state["pushed_content_hashes"] = state["pushed_content_hashes"][-1000:]
        if len(state.get("closed_order_numbers", [])) > 3000:
            state["closed_order_numbers"] = state["closed_order_numbers"][-2000:]

        parent = os.path.dirname(state_file)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_file = f"{state_file}.tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, state_file)
    except Exception as e:
        logging.error(f"保存状态失败: {e}")


def _fetch_all_groups(cfg: AppConfig, token: str) -> list[tuple[str, str, Optional[list[dict]], Optional[str]]]:
    """并发拉取所有目标群聊消息。"""
    groups = cfg.target_groups
    if len(groups) <= 1:
        gid, gname = groups[0]
        msgs, err = fetch_group_messages(cfg, gid, token)
        return [(gid, gname, msgs, err)]

    results: list[tuple[str, str, Optional[list[dict]], Optional[str]]] = []
    with ThreadPoolExecutor(max_workers=min(4, len(groups))) as pool:
        future_map = [
            (gid, gname, pool.submit(fetch_group_messages, cfg, gid, token))
            for gid, gname in groups
        ]
        for gid, gname, fut in future_map:
            try:
                msgs, err = fut.result()
            except Exception as e:
                msgs, err = None, str(e)
            results.append((gid, gname, msgs, err))
    return results


def run_filter(
    manual_test: bool = False,
    test_limit: int = 30,
    candidate_msgs: Optional[list[dict]] = None,
    cfg: Optional[AppConfig] = None,
    geo_cache: Optional[GeoCache] = None,
    state_file: Optional[str] = None,
    result_file: Optional[str] = None,
    ask_llm_fn: Optional[Callable[[str, str, str, AppConfig], tuple[dict, Optional[str]]]] = None,
    eval_addr_fn: Optional[Callable[[str, AppConfig, Optional[GeoCache]], tuple[str, str, Optional[str]]]] = None,
    alert_send_fn: Optional[Callable[..., bool]] = None,
) -> list:
    """执行一轮多群只读抓取、跨群联合去重、通勤测算、AI 复核与双端推送。"""
    active_cfg = cfg or APP_CONFIG
    active_state_file = state_file or active_cfg.state_file or STATE_FILE
    active_result_file = result_file or active_cfg.result_file or RESULT_FILE
    active_geo_cache = (
        geo_cache
        if geo_cache is not None
        else GeoCache(active_cfg.geo_cache_file or GEO_CACHE_FILE, ttl_days=active_cfg.geo_cache_ttl_days)
    )
    llm_caller = ask_llm_fn or ask_deepseek_filter
    addr_caller = eval_addr_fn or evaluate_address_with_error

    is_test_mode = candidate_msgs is not None
    if not is_test_mode:
        cfg_errors = validate_config(active_cfg)
        if cfg_errors:
            for err in cfg_errors:
                logging.error(err)
            return []

    group_summary = ", ".join(f"{name}({gid})" for gid, name in active_cfg.target_groups) or "测试模式"
    logging.info(f"开始执行家教群筛选检查 (目标群: {group_summary})...")

    state = load_state(active_state_file)
    ensure_health_state(state)
    processed_ids = set(str(x) for x in state.get("processed_ids", []))
    pushed_orders = set(str(x) for x in state.get("pushed_order_numbers", []))
    pushed_hashes = set(str(x) for x in state.get("pushed_content_hashes", []))
    closed_orders = set(str(x) for x in state.get("closed_order_numbers", []))
    group_cursors = state.setdefault("group_cursors", {})

    candidates_to_check: list[tuple[str, str, dict]] = []

    if is_test_mode:
        logging.info(f"【专项测试模式】待检查指定候选消息: {len(candidate_msgs)} 条（测试推送不写入正式桌面文件）")
        cand_closed: set[str] = set()
        for m in candidate_msgs:
            c_list = extract_closed_orders(m.get("content", ""))
            if c_list:
                cand_closed.update(c_list)
        if cand_closed:
            closed_orders.update(cand_closed)
            state["closed_order_numbers"] = list(closed_orders)
            save_state(state, active_state_file)
            logging.info(f"【测试两遍过】提取已关闭单号 {len(cand_closed)} 个: {cand_closed}")

        for m in candidate_msgs:
            gid = str(m.get("group_id") or "test_group")
            gname = str(m.get("source_group") or active_cfg.target_groups[0][1] if active_cfg.target_groups else "测试群")
            candidates_to_check.append((gid, gname, m))
    else:
        tm_ok, tm_err = ensure_tracememo_running(active_cfg)
        token = get_tracememo_token(active_cfg)
        if not token:
            err_msg = tm_err or "无法获取 TraceMemo API Token，请确认 TraceMemo 正在运行"
            logging.error(err_msg)
            record_component_failure(
                state,
                "tracememo",
                err_msg,
                bark_key=active_cfg.bark_key,
                threshold=active_cfg.alert_failure_threshold,
                cooldown_hours=active_cfg.alert_cooldown_hours,
                send_fn=alert_send_fn,
            )
            save_state(state, active_state_file)
            return []

        fetched_raw = _fetch_all_groups(active_cfg, token)
        fetched_groups: list[tuple[str, str, list[dict]]] = []
        for gid, gname, msgs, fetch_err in fetched_raw:
            if msgs is None:
                record_component_failure(
                    state,
                    "tracememo",
                    f"拉取群 {gname}({gid}) 失败: {fetch_err or tm_err or '未知错误'}",
                    bark_key=active_cfg.bark_key,
                    threshold=active_cfg.alert_failure_threshold,
                    cooldown_hours=active_cfg.alert_cooldown_hours,
                    send_fn=alert_send_fn,
                )
            else:
                record_component_success(state, "tracememo")
                fetched_groups.append((gid, gname, msgs))
                logging.info(f"成功获取群 [{gname}] 消息总计 {len(msgs)} 条")

        if not fetched_groups:
            save_state(state, active_state_file)
            return []

        # 阶段 1：跨群扫描最近消息，汇集管理员结单编号到共享 closed_orders
        newly_closed: set[str] = set()
        for _, _, msgs in fetched_groups:
            scan_scope = msgs[-300:] if len(msgs) > 300 else msgs
            for m in scan_scope:
                c_list = extract_closed_orders(m.get("content", ""))
                if c_list:
                    newly_closed.update(c_list)

        if newly_closed - closed_orders:
            diff_count = len(newly_closed - closed_orders)
            closed_orders.update(newly_closed)
            logging.info(f"跨群扫描新增已关闭单号 {diff_count} 个，当前累计关闭单号总数: {len(closed_orders)}")
            state["closed_order_numbers"] = list(closed_orders)
            save_state(state, active_state_file)

        # 按群计算增量游标并组装待检列表
        for idx, (gid, gname, msgs) in enumerate(fetched_groups):
            g_last_id = int(group_cursors.get(gid, 0) or 0)
            if gid not in group_cursors and idx == 0 and int(state.get("last_msg_id", 0) or 0) > 0:
                g_last_id = int(state.get("last_msg_id", 0))

            if g_last_id == 0 and msgs:
                if len(msgs) > 30:
                    g_last_id = int(msgs[-30].get("id", 0))
                    logging.info(f"群 [{gname}] 初次初始化游标 ID: {g_last_id} (最新 ID: {msgs[-1].get('id')})")
                group_cursors[gid] = g_last_id

            if manual_test:
                group_candidates = msgs[-test_limit:]
            else:
                group_candidates = [
                    m
                    for m in msgs
                    if int(m.get("id", 0)) > g_last_id
                    and f"{gid}:{m.get('id')}" not in processed_ids
                    and (idx > 0 or str(m.get("id")) not in processed_ids)
                ]
            logging.info(f"群 [{gname}] 本次待检查新消息: {len(group_candidates)} 条 (游标 ID: {g_last_id})")
            for m in group_candidates:
                candidates_to_check.append((gid, gname, m))

    hits = []

    for gid, gname, msg in candidates_to_check:
        msg_id = msg.get("id")
        content = msg.get("content", "")
        msg_time = msg.get("datetime", "")

        curr_num_id = int(msg_id) if str(msg_id).isdigit() else 0
        if not is_test_mode and curr_num_id > int(group_cursors.get(gid, 0) or 0):
            group_cursors[gid] = curr_num_id

        if msg_id and not is_test_mode:
            processed_ids.add(f"{gid}:{msg_id}")

        if extract_closed_orders(content) and "【补习科目】" not in content and "补习科目" not in content:
            logging.info(f"管理员关闭通知消息已归档 (群: {gname}, ID {msg_id})")
            continue

        pass_quick, _ = local_quick_filter(content, min_price=active_cfg.min_price)
        if not pass_quick:
            continue

        order_no = extract_order_number(content)
        content_hash = get_content_fingerprint(content)

        if order_no and order_no in closed_orders:
            logging.info(f"已结束单子跳过 (群: {gname}, ID {msg_id}, 单号 {order_no})")
            continue

        if order_no and order_no in pushed_orders:
            logging.info(f"跨群单号去重跳过 (群: {gname}, ID {msg_id}, 单号 {order_no})")
            continue

        if content_hash and content_hash in pushed_hashes:
            logging.info(f"跨群内容指纹去重跳过 (群: {gname}, ID {msg_id})")
            continue

        gender_allowed, gender_reason, _ = check_teacher_gender_requirement(content)
        if not gender_allowed:
            logging.info(f"性别规则拦截 (群: {gname}, ID {msg_id}, 单号 {order_no or '无'}): {gender_reason}")
            continue

        spoken_info = check_spoken_english_requirement(content)
        if spoken_info[0]:
            logging.info(f"识别到口语要求 (群: {gname}, ID {msg_id}, 单号 {order_no or '无'}): “{spoken_info[2]}”")

        addr_match = re.search(r"(?:【?地址】?|位置)\s*[:：]\s*([^\n\r【】]+)", content)
        addr_text = addr_match.group(1).strip() if addr_match else ""
        addr_status, addr_desc, amap_err = addr_caller(addr_text, active_cfg, active_geo_cache)
        if amap_err:
            record_component_failure(
                state,
                "amap",
                amap_err,
                bark_key=active_cfg.bark_key,
                threshold=active_cfg.alert_failure_threshold,
                cooldown_hours=active_cfg.alert_cooldown_hours,
                send_fn=alert_send_fn,
            )
        else:
            record_component_success(state, "amap")

        if addr_status == "不符合":
            logging.info(f"通勤超时排除 (群: {gname}, ID {msg_id}): {addr_desc}")
            continue

        logging.info(f"通勤评估 [{addr_status}] (群: {gname}, ID {msg_id}): {addr_desc}，进入 DeepSeek 核验...")

        analysis, llm_err = llm_caller(content, addr_status, addr_desc, active_cfg)
        if llm_err:
            record_component_failure(
                state,
                "deepseek",
                llm_err,
                bark_key=active_cfg.bark_key,
                threshold=active_cfg.alert_failure_threshold,
                cooldown_hours=active_cfg.alert_cooldown_hours,
                send_fn=alert_send_fn,
            )
        else:
            record_component_success(state, "deepseek")

        if analysis.get("match") is True:
            subject_type = classify_subject(content, analysis)
            if subject_type not in ["physics", "english", "both"]:
                logging.info(f"科目不符合跳过 (群: {gname}, ID {msg_id}, 单号 {order_no}): {subject_type}")
                continue

            hits.append((msg, analysis, addr_status, addr_desc, order_no, spoken_info, subject_type, gname))
            logging.info(f"===> 成功命中！[{gname}] {analysis.get('summary')} (科目分类: {subject_type})")

            if not is_test_mode:
                write_hit_to_desktop(
                    msg_time,
                    content,
                    analysis,
                    addr_status,
                    addr_desc,
                    order_no=order_no,
                    spoken_info=spoken_info,
                    subject_type=subject_type,
                    source_group=gname,
                    result_file=active_result_file,
                    min_price=active_cfg.min_price,
                )

            sub = analysis.get("grade_subject") or analysis.get("subject") or ("物理" if subject_type == "physics" else "英语")
            pr = analysis.get("price", "时薪达标")
            loc = analysis.get("location", f"{active_cfg.center_name}周边/待确认")

            if subject_type == "physics":
                subj_tag = "⚡物理"
            elif subject_type == "english":
                subj_tag = "🎯英语"
            else:
                subj_tag = "🎯⚡英物"

            toast_title_tags = []
            toast_body_tags = []
            if is_test_mode:
                toast_title_tags.append("测试")
                toast_body_tags.append("[测试单]")
            toast_title_tags.append(subj_tag)
            toast_body_tags.append(f"[{subj_tag}]")
            if gname:
                toast_body_tags.append(f"[{gname}]")
            if spoken_info and spoken_info[0]:
                toast_title_tags.append("含口语")
                toast_body_tags.append("[含口语]")
            if addr_status == "待人工确认":
                toast_title_tags.append("待确认")
                toast_body_tags.append("[待确认]")

            toast_title = (
                f"【{'·'.join(toast_title_tags)}】"
                if is_test_mode
                else f"【家教提醒·{'·'.join(toast_title_tags)}】"
            )
            body_prefix = "".join(toast_body_tags) + " " if toast_body_tags else ""
            toast_body = f"{body_prefix}发现匹配单：{sub} | {pr} | {loc}"
            if not is_test_mode:
                send_windows_toast(toast_title, toast_body)

            commute_text = addr_desc if addr_desc else addr_status
            tutoring_time = extract_tutoring_time(content, analysis)
            teacher_req = extract_teacher_requirement(content)

            if is_test_mode:
                bark_title = f"【测试·家教·{subj_tag}】{sub}"
            else:
                bark_title = f"【家教·{subj_tag}】{sub}"
                if gname:
                    bark_title = f"{bark_title} ({gname})"

            bark_body_lines = []
            if is_test_mode:
                bark_body_lines.append("⚠️【此为本地验收测试，非群内真实单】")
            if gname:
                bark_body_lines.append(f"来源：{gname}")
            bark_body_lines.extend(
                [
                    f"单号：{order_no or '无'}",
                    f"科目：{sub}",
                    f"时薪：{pr}",
                    f"时间：{tutoring_time}",
                    f"地点：{loc}",
                    f"通勤：{commute_text}",
                    f"要求：{teacher_req}",
                ]
            )
            bark_body = "\n".join(bark_body_lines)
            if not is_test_mode:
                send_bark_push(bark_title, bark_body, active_cfg.bark_key)

            # 立即更新内存去重池，避免本轮多群重复转发重复命中
            if order_no:
                pushed_orders.add(order_no)
            if content_hash:
                pushed_hashes.add(content_hash)

            if not is_test_mode:
                state["pushed_order_numbers"] = list(pushed_orders)
                state["pushed_content_hashes"] = list(pushed_hashes)
                save_state(state, active_state_file)

    if not is_test_mode:
        cleaned = clean_closed_orders_from_desktop_file(closed_orders, active_result_file)
        if cleaned:
            logging.info(f"本轮检查已完成桌面过期条目清理，共清理 {len(cleaned)} 条: {cleaned}")
        cleaned_ot = clean_overtime_orders_from_desktop_file(
            active_cfg, geo_cache=active_geo_cache, file_path=active_result_file
        )
        if cleaned_ot:
            logging.info(f"本轮检查已完成桌面超时条目清理，共清理 {len(cleaned_ot)} 条: {cleaned_ot}")

        if not manual_test:
            if active_cfg.target_groups:
                primary_gid = active_cfg.target_groups[0][0]
                state["last_msg_id"] = int(group_cursors.get(primary_gid, state.get("last_msg_id", 0)) or 0)
            state["group_cursors"] = group_cursors
            state["processed_ids"] = list(processed_ids)
        save_state(state, active_state_file)

    logging.info(f"本次筛选完成，实际推送命中 {len(hits)} 条符合条件的单子。")
    return hits


def _uncaught_handler(ex_cls, ex, tb) -> None:
    logging.critical("未捕获的全局异常！", exc_info=(ex_cls, ex, tb))


_instance_mutex_handle = None


def acquire_process_lock() -> bool:
    """Windows 单实例互斥锁，防止后台重复拉起多个筛选器。"""
    global _instance_mutex_handle
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        mutex_name = "Local\\WeChatTutorFilter_SingleInstance_Mutex"
        _instance_mutex_handle = kernel32.CreateMutexW(None, False, mutex_name)
        if kernel32.GetLastError() == 183:
            return False
        return True
    except Exception as e:
        logging.warning(f"创建单实例互斥锁异常: {e}")
        return True


if __name__ == "__main__":
    configure_logging()
    sys.excepthook = _uncaught_handler

    if not acquire_process_lock():
        logging.info("【互斥拦截】检测到已有筛选器实例正在运行中，本次自动退出。")
        sys.exit(0)

    if "--daemon" in sys.argv:
        logging.info(f"【常驻后台 v{__version__}】启动家教单子自动筛选服务（PID: {os.getpid()}，每 5 分钟轮询一次）...")
        try:
            while True:
                try:
                    run_filter(manual_test=False)
                except Exception as e:
                    logging.error(f"轮询发生异常: {e}", exc_info=True)
                logging.info(f"本轮筛选完成，后台休眠 300 秒后进入下一轮... (PID: {os.getpid()})")
                time.sleep(300)
        except BaseException as e:
            logging.critical(f"守护主进程退出 (PID: {os.getpid()}): {e}", exc_info=True)
    else:
        is_manual = "--manual" in sys.argv
        run_filter(manual_test=is_manual, test_limit=30)

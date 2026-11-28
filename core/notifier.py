# -*- coding: utf-8 -*-
"""桌面清单写入与清理、Windows Toast、Bark 推送及连续异常冷却告警。"""

from datetime import datetime
import logging
import os
import re
import subprocess
import time
import urllib.parse
from typing import Callable, Optional

import requests

from .amap import GeoCache, evaluate_address
from .config import AppConfig, RESULT_FILE


def write_hit_to_desktop(
    msg_time: str,
    original_text: str,
    analysis: dict,
    addr_status: str,
    addr_desc: str,
    order_no: Optional[str] = None,
    spoken_info: Optional[tuple] = None,
    subject_type: str = "english",
    source_group: str = "",
    result_file: str = RESULT_FILE,
    min_price: float = 120.0,
) -> None:
    """将通过筛选的家教单写入桌面清单文件，并标注来源群聊。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    divider = "=" * 65

    spoken_header = ""
    if spoken_info and spoken_info[0]:
        spoken_header = f"【口语要求提示】：⚠️ 本单包含口语要求（“{spoken_info[2]}”），请人工核对决定是否接单！\n"

    if subject_type == "physics":
        subject_category_tag = "⚡ 【物理核心单】（正常推送 + 弹窗提醒 + Bark推送）"
        priority_tag = "【⚡物理】"
    elif subject_type == "english":
        subject_category_tag = "🎯 【英语核心单】（正常推送 + 弹窗提醒 + Bark推送）"
        priority_tag = "【🎯英语】"
    elif subject_type == "both":
        subject_category_tag = "🎯⚡ 【英语·物理核心单】（正常推送 + 弹窗提醒 + Bark推送）"
        priority_tag = "【🎯⚡英物】"
    else:
        subject_category_tag = "📋 【其他单目】"
        priority_tag = "【家教】"

    if addr_status == "待人工确认":
        audit_status = "⚠️ 待人工确认（高德无法确认 60 分钟内地铁直达，需人工核对实际路线）"
        summary_title = f"{priority_tag}【⚠️待人工确认】{analysis.get('summary', '候选家教单')}"
    else:
        audit_status = "已通过 高德测距 + DeepSeek 智能语义 双重严审"
        summary_title = f"{priority_tag}{analysis.get('summary', '符合条件的家教单')}"

    if spoken_info and spoken_info[0]:
        summary_title = f"【含口语要求】{summary_title}"

    order_str = f"（单号：{order_no}）" if order_no else ""
    source_line = f"【来源群聊】：{source_group}\n" if source_group else ""

    entry = f"""
{divider}
{spoken_header}{source_line}【科目分类】：{subject_category_tag}
【发现时间】：{now_str}
【消息时间】：{msg_time}{order_str}
【审核状态】：{audit_status}
【核心速览】：{summary_title}
【年级科目】：{analysis.get('grade_subject', analysis.get('subject', '物理/英语'))}
【课酬报价】：{analysis.get('price', f'>={int(min_price)}/h')}
【辅导时间】：{analysis.get('time', '周末/平时晚上')}
【上课地址】：{analysis.get('location', '待确认')}
【通勤测算】：{addr_status}（{addr_desc}）
【审核原因】：{analysis.get('reason', '各项均符合用户要求')}
----------------- 原始群消息 -----------------
{original_text.strip()}
{divider}
"""
    try:
        parent = os.path.dirname(result_file)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(result_file, "a", encoding="utf-8") as f:
            f.write(entry)
        logging.info(
            f"已将命中家教单记录到桌面文件: {result_file} "
            f"(来源: {source_group or '默认'}, 单号: {order_no or '无'}, 科目分类: {subject_type})"
        )
    except Exception as e:
        logging.error(f"写入桌面文件失败: {e}")


def clean_closed_orders_from_desktop_file(
    closed_orders: set[str],
    file_path: str = RESULT_FILE,
) -> list[str]:
    """扫描桌面结果文件，清理已经关闭/停止对接的条目。"""
    if not os.path.exists(file_path) or not closed_orders:
        return []

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        divider = "=" * 65
        blocks = content.split(divider)
        if len(blocks) <= 1:
            return []

        surviving_blocks = []
        cleaned_orders = []

        for b in blocks:
            b_str = b.strip()
            if not b_str:
                continue
            m = re.search(r"（单号[：:]\s*(\d{5,8})）", b_str)
            if not m:
                m = re.search(r"(\d{5,8})\s*号(?:家教|单)?", b_str)
            entry_order = m.group(1) if m else None
            if entry_order and entry_order in closed_orders:
                cleaned_orders.append(entry_order)
                logging.info(f"桌面文件清理已关闭过期条目: 单号 {entry_order}")
                continue
            surviving_blocks.append(b_str)

        if cleaned_orders:
            new_content = ""
            for sb in surviving_blocks:
                new_content += f"\n{divider}\n{sb}\n{divider}\n"
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(new_content.strip() + "\n" if new_content else "")
            logging.info(f"已成功从桌面文件清理 {len(cleaned_orders)} 条已关闭单子: {cleaned_orders}")

        return cleaned_orders
    except Exception as e:
        logging.error(f"清理桌面结果文件异常: {e}")
        return []


def clean_overtime_orders_from_desktop_file(
    cfg: AppConfig,
    geo_cache: Optional[GeoCache] = None,
    file_path: str = RESULT_FILE,
) -> list[str]:
    """按最新通勤算法重算桌面文件条目，总时间大于 60 分钟的自动清除。"""
    if not os.path.exists(file_path):
        return []

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        divider = "=" * 65
        raw_entries = content.split(divider)
        cleaned_entries = []
        removed_orders = []

        for entry in raw_entries:
            e = entry.strip()
            if not e:
                continue

            m_loc = re.search(r"【上课地址】：([^\n\r]+)", e)
            addr = m_loc.group(1).strip() if m_loc else ""

            m_no = re.search(r"单号[：:]?\s*(\d+)", e)
            order_no = m_no.group(1) if m_no else "无单号"

            m_sub = re.search(r"【年级科目】：([^\n\r]+)", e)
            sub = m_sub.group(1).strip() if m_sub else ""

            status, desc = evaluate_address(addr, cfg, geo_cache=geo_cache)
            if status == "不符合":
                logging.info(f"桌面文件清理超时条目: 单号 {order_no} | 科目: {sub} | 地址: {addr} | 原因: {desc}")
                removed_orders.append(f"{order_no}({sub}@{addr})")
            else:
                cleaned_entries.append(e)

        if removed_orders:
            new_content = ""
            for e in cleaned_entries:
                new_content += f"\n{divider}\n{e}\n{divider}\n"
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(new_content)
            logging.info(f"已按新通勤算法从桌面文件清理 {len(removed_orders)} 条超时条目: {removed_orders}")

        return removed_orders
    except Exception as e:
        logging.error(f"清理桌面超时条目异常: {e}")
        return []


def send_windows_toast(title: str, body: str) -> None:
    """使用 Windows 原生 Toast 弹窗通知，非 Windows 环境自动跳过。"""
    if os.name != "nt":
        return
    safe_title = str(title).replace("'", "''")
    safe_body = str(body).replace("'", "''")
    ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$textNodes = $template.GetElementsByTagName('text')
$textNodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}')) > $null
$textNodes.Item(1).AppendChild($template.CreateTextNode('{safe_body}')) > $null
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\cmd.exe')
$notification = [Windows.UI.Notifications.ToastNotification]::new($template)
$notifier.Show($notification)
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            timeout=5,
        )
    except Exception as e:
        logging.warning(f"弹窗通知发送失败: {e}")


def send_bark_push(
    title: str,
    body: str,
    bark_key: str,
    group: str = "家教",
    level: str = "",
) -> bool:
    """通过 Bark API 发送手机推送通知。"""
    if not bark_key:
        logging.debug("未配置 BARK_KEY，跳过 Bark 手机推送")
        return False

    try:
        quoted_key = urllib.parse.quote(bark_key, safe="")
        quoted_title = urllib.parse.quote(str(title), safe="")
        quoted_body = urllib.parse.quote(str(body), safe="")
        quoted_grp = urllib.parse.quote(str(group), safe="")
        url = f"https://api.day.app/{quoted_key}/{quoted_title}/{quoted_body}?group={quoted_grp}"
        if level:
            url += f"&level={urllib.parse.quote(str(level), safe='')}"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            logging.info(f"Bark 手机推送成功: {title}")
            return True
        logging.warning(f"Bark 手机推送返回非200状态: HTTP {resp.status_code} - {resp.text}")
        return False
    except Exception as e:
        logging.warning(f"Bark 手机推送发生异常: {e}")
        return False


def ensure_health_state(state: dict) -> dict:
    """确保 state 中包含完整的健康检查字段结构。"""
    health = state.get("health")
    if not isinstance(health, dict):
        health = {}
        state["health"] = health
    health.setdefault("consecutive_failures", 0)
    if not isinstance(health.get("component_failures"), dict):
        health["component_failures"] = {}
    for comp in ("tracememo", "deepseek", "amap"):
        health["component_failures"].setdefault(comp, 0)
    health.setdefault("last_error", "")
    health.setdefault("last_alert_ts", 0.0)
    if not isinstance(health.get("component_alert_ts"), dict):
        health["component_alert_ts"] = {}
    return health


def record_component_failure(
    state: dict,
    component: str,
    error_msg: str,
    bark_key: str = "",
    threshold: int = 3,
    cooldown_hours: float = 6.0,
    now: Optional[float] = None,
    send_fn: Optional[Callable[..., bool]] = None,
) -> bool:
    """记录组件运行失败次数，达到阈值且超过冷却期时发送高优先级 Bark 告警。"""
    cur_ts = time.time() if now is None else float(now)
    health = ensure_health_state(state)
    comp_failures = health["component_failures"]
    comp_failures[component] = int(comp_failures.get(component, 0)) + 1
    health["consecutive_failures"] = int(health.get("consecutive_failures", 0)) + 1
    health["last_error"] = f"[{component}] {error_msg}"

    fail_count = comp_failures[component]
    if fail_count < max(1, int(threshold)):
        return False

    cooldown_sec = max(0.0, float(cooldown_hours)) * 3600.0
    last_comp_alert = float(health["component_alert_ts"].get(component, 0.0) or 0.0)
    if last_comp_alert > 0.0 and (cur_ts - last_comp_alert) < cooldown_sec:
        logging.info(
            f"[{component}] 连续失败 {fail_count} 次，但处于告警冷却期内（剩余 {(cooldown_sec - (cur_ts - last_comp_alert)) / 60:.1f} 分钟），跳过推送"
        )
        return False

    if not bark_key and send_fn is None:
        logging.warning(f"[{component}] 连续失败 {fail_count} 次，但未配置 BARK_KEY，无法发送告警")
        return False

    title = f"【系统异常告警】{component} 连续失败 {fail_count} 次"
    body = (
        f"异常组件：{component}\n"
        f"连续失败：{fail_count} 次\n"
        f"最近错误：{error_msg}\n"
        f"告警冷却：{cooldown_hours:g} 小时"
    )
    sender = send_fn or send_bark_push
    sent = bool(sender(title, body, bark_key, group="系统告警", level="timeSensitive"))
    if sent:
        health["component_alert_ts"][component] = cur_ts
        health["last_alert_ts"] = cur_ts
    return sent


def record_component_success(state: dict, component: str) -> None:
    """组件恢复正常后清零对应失败计数。"""
    health = ensure_health_state(state)
    health["component_failures"][component] = 0
    if all(int(v or 0) == 0 for v in health["component_failures"].values()):
        health["consecutive_failures"] = 0
        health["last_error"] = ""

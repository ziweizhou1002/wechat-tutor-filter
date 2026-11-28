# -*- coding: utf-8 -*-
"""单号/指纹去重、本地规则初筛与 DeepSeek JSON 语义复核。"""

import hashlib
import json
import logging
import re
from typing import Optional

import requests

from .config import AppConfig, load_env


def extract_order_number(content: str) -> Optional[str]:
    """提取家教单号（如 102767号家教）。"""
    if not content:
        return None
    m = re.search(r"(\d{5,8})\s*号(?:家教|单)?", content)
    if m:
        return m.group(1)
    m = re.search(r"【?订单编号】?\s*[:：]?\s*(\d{5,8})", content)
    if m:
        return m.group(1)
    m = re.search(r"^\s*(\d{5,8})\b", content)
    if m:
        return m.group(1)
    return None


def get_content_fingerprint(content: str) -> str:
    """对原始消息剔除空白与符号后计算文本指纹，用于相同原始消息跨群严格去重。"""
    if not content:
        return ""
    norm = re.sub(r"[\s\r\n\t，。、：:；;！!？?【】（）()\-—_]", "", content)
    return hashlib.md5(norm.encode("utf-8")).hexdigest()[:16]


def extract_closed_orders(content: str) -> list[str]:
    """提取管理员发布的单子关闭消息（格式如 NNNNN号家教结束 / 停止对接）。"""
    if not content:
        return []
    if "结束" not in content and "停止对接" not in content:
        return []
    return re.findall(r"(\d{5,8})\s*号(?:家教)?\s*(?:结束|停止对接)", content)


def check_teacher_gender_requirement(content: str) -> tuple[bool, str, str]:
    """解析每条单子“对老师要求”里的性别词。"""
    m_req = re.search(
        r"(?:【?对老师(?:的)?要求】?|【?老师要求】?|【?教员要求】?|老师要求|要求老师)\s*[:：]?\s*([^\n\r【】]+)",
        content,
    )
    if m_req:
        req_text = m_req.group(1).strip()
    else:
        lines = content.split("\n")
        req_lines = [
            l
            for l in lines
            if any(k in l for k in ["老师", "教员", "名校", "经验"])
            and not any(k in l for k in ["学生性别", "学员性别"])
        ]
        req_text = " ".join(req_lines) if req_lines else content

    unisex_patterns = [
        "男/女", "女/男", "男女不限", "男女均可", "不限男女", "不限性别",
        "性别不限", "男女老师均可", "男老师女老师均可", "无性别要求", "男女皆可",
    ]
    for p in unisex_patterns:
        if p in req_text:
            return True, f"教师性别不限({p})", "不限性别"

    female_patterns = [
        "女老师", "女教员", "限女", "仅限女", "女生优先", "最好女", "限女生",
        "只要女", "女性", "女研究生", "女大学生",
    ]
    for fp in female_patterns:
        if fp in req_text:
            return False, f"明确要求女老师({fp})", "女老师"

    male_patterns = [
        "男老师", "男教员", "限男", "仅限男", "男生优先", "最好男", "限男生",
        "只要男", "男性", "男研究生", "男大学生",
    ]
    for mp in male_patterns:
        if mp in req_text:
            return True, f"要求男老师({mp})", "男老师"

    return True, "未限定教师性别", "不限性别"


def check_spoken_english_requirement(content: str) -> tuple[bool, str, str]:
    """检查是否有口语要求（口语优异、口语好、英语口语流利等）。"""
    spoken_patterns = [
        "口语优异", "口语好", "英语口语流利", "口语流利", "口语标准",
        "英语口语好", "口语发音标准", "发音标准", "纯正口语", "口语纯正",
        "英语口语优异", "口语优秀", "口语表达流利",
    ]
    for p in spoken_patterns:
        if p in content:
            return True, "【含口语要求·需人工确认】", p
    return False, "", ""


def classify_subject(content: str, analysis: Optional[dict] = None) -> str:
    """科目分类：physics / english / both / math / other。"""
    sub_text = ""
    if analysis:
        sub_text += " " + (analysis.get("grade_subject") or analysis.get("subject") or "")
    m_sub = re.search(r"(?:【?(?:补习科目|辅导科目|科目)】?)\s*[:：]?\s*([^\n\r【】]+)", content)
    if m_sub:
        sub_text += " " + m_sub.group(1)

    full_text = sub_text + " " + content
    sub_line = m_sub.group(1).strip() if m_sub else content
    is_eng = "英语" in sub_line or "英语" in content
    is_phy = any(k in sub_line for k in ["物理", "理综"]) or any(k in content for k in ["物理", "理综"])

    if m_sub:
        line_val = m_sub.group(1)
        if any(k in line_val for k in ["数学", "高数", "奥数", "语文", "化学", "生物", "历史", "地理", "政治"]):
            if "英语" not in line_val:
                is_eng = False
            if "物理" not in line_val and "理综" not in line_val:
                is_phy = False

    if is_eng and is_phy:
        return "both"
    if is_phy:
        return "physics"
    if is_eng:
        return "english"

    is_math = any(k in full_text for k in ["数学", "高数", "奥数", "几何", "代数", "导数", "数列"])
    if is_math:
        return "math"
    return "other"


def is_english_subject(content: str, analysis: Optional[dict] = None) -> bool:
    return classify_subject(content, analysis) in ["english", "both"]


def extract_tutoring_time(content: str, analysis: Optional[dict] = None) -> str:
    """提取辅导时间字段。"""
    m = re.search(r"(?:【?(?:补习时间|授课时间|辅导时间|上课时间|时间安排)】?)\s*[:：]?\s*([^\n\r【】]+)", content)
    if m and m.group(1).strip():
        return m.group(1).strip()
    if analysis and analysis.get("time"):
        return str(analysis.get("time")).strip()
    return "时间协商/周末为主"


def extract_teacher_requirement(content: str) -> str:
    """提取原始单子里的对老师/教员要求。"""
    m = re.search(
        r"(?:【?(?:对老师(?:的)?要求|老师要求|教员要求|要求老师|教师要求|家教要求)】?)\s*[:：]?\s*([^\n\r【】]+)",
        content,
    )
    if m and m.group(1).strip():
        return m.group(1).strip()

    for line in content.split("\n"):
        line_clean = line.strip()
        if any(k in line_clean for k in ["对老师要求", "老师要求", "教员要求", "教师要求"]):
            parts = re.split(r"[:：]", line_clean, maxsplit=1)
            if len(parts) > 1 and parts[1].strip():
                return parts[1].strip()
        elif "要求" in line_clean and not any(x in line_clean for x in ["科目", "年级", "地点", "时间", "薪", "成绩"]):
            parts = re.split(r"[:：]", line_clean, maxsplit=1)
            if len(parts) > 1 and parts[1].strip():
                return parts[1].strip()
            return line_clean

    return "男女不限/未限定特殊要求"


def local_quick_filter(content: str, min_price: float = 120.0) -> tuple[bool, str]:
    """本地高速初筛：过滤广告、非家教单、高三单、纯数学单与过低时薪。"""
    if not content or len(content) < 15:
        return False, "内容过短"

    if any(k in content for k in ["拉人结算", "每人限拉", "邀请同学", "外卖兼职", "刷单", "淘宝兼职"]):
        return False, "非家教单（推广/拉人）"

    tutor_tags = ["家教", "补习", "辅导", "学员", "求教", "号单", "年级", "课酬", "报价"]
    if not any(k in content for k in tutor_tags):
        return False, "无家教关键词"

    if (
        re.search(r"(?:【?学生年级】?|年级)\s*[:：]?\s*高三", content)
        or "高三年级" in content
        or "高考冲刺" in content
        or re.search(r"高三(?:数学|物理|英语|理综|学员|学生)", content)
    ):
        return False, "年级为高三（按要求排除）"

    m_sub = re.search(r"(?:【?(?:补习科目|辅导科目|科目)】?)\s*[:：]?\s*([^\n\r【】]+)", content)
    if m_sub:
        sub_line = m_sub.group(1).strip()
        sub_has_phy = any(k in sub_line for k in ["物理", "理综"])
        sub_has_eng = "英语" in sub_line
        if not (sub_has_phy or sub_has_eng):
            if any(k in sub_line for k in ["数学", "高数", "奥数", "几何", "代数"]):
                return False, f"纯数学单直接跳过（科目: {sub_line}）"
            return False, f"非物理/英语科目跳过（科目: {sub_line}）"

    has_phy = any(k in content for k in ["物理", "理综"])
    has_eng = "英语" in content
    if not (has_phy or has_eng):
        if any(k in content for k in ["数学", "高数", "奥数", "几何", "代数"]):
            return False, "纯数学单直接跳过（本地初筛）"
        return False, "科目不包含物理或英语"

    price_matches = re.findall(r"(\d+)\s*(?:元|/|块|一小时|每小时|/小时|/h)", content)
    prices = [int(p) for p in price_matches]

    total_price_matches = re.findall(r"(\d+)\s*(?:元|/|块)?\s*(?:每次|/)?\s*(?:2|两)\s*小时", content)
    for tp in total_price_matches:
        prices.append(int(tp) // 2)

    if prices and all(p < min_price for p in prices):
        return False, f"时薪过低 ({prices} < {int(min_price)})"

    return True, "通过本地初筛"


def ask_deepseek_filter(
    content: str,
    addr_eval_status: str,
    addr_eval_desc: str,
    cfg: AppConfig,
) -> tuple[dict, Optional[str]]:
    """调用 DeepSeek 官方 API 做精确综合判断，返回 (结果字典, 错误信息或 None)。"""
    api_key = cfg.deepseek_api_key
    base_url = cfg.deepseek_base_url
    model = cfg.deepseek_model
    if not api_key and cfg.env_file:
        env_cfg = load_env(cfg.env_file)
        api_key = env_cfg.get("DEEPSEEK_API_KEY", "").strip()
        base_url = env_cfg.get("DEEPSEEK_BASE_URL", base_url).rstrip("/")
        model = env_cfg.get("DEEPSEEK_MODEL", model)

    if not api_key:
        logging.warning("未配置 DEEPSEEK_API_KEY，跳过未核验候选单")
        return {"match": False, "reason": "未配置 DEEPSEEK_API_KEY，不记录未经 AI 审核的单子"}, None

    min_p = int(cfg.min_price)
    system_prompt = (
        "你是一个专业的微信家教群订单智能筛选助手。你的任务是审核家教群消息的内容是否符合用户的求职标准。\n"
        "【重要特别说明】：地理与通勤路线已由 Python 程序通过高德地图 API 完成高精度算法判定并确认合格（全程地铁时长 + 骑行/步行接驳时长 <= 60分钟 或为线上单）。你绝不需要去推测、计算或判断任何交通路线与距离！\n\n"
        "【你的审核职责（仅限于以下文本维度）】\n"
        "1. 辅导科目：仅限物理、英语（含理综）。【数学单坚决排除不符合】（凡是仅辅导数学/高数等直接判定为 match: false；若仅有语文、化学、生物等也判定为不符合）。\n"
        "2. 年级要求：小学各年级、初中各年级（初一/初二/初三）、高中高一、高二均符合；【坚决排除高三】（凡是高三年级、高三毕业班、高考冲刺单子一律判定为不符合）。\n"
        f"3. 价格下限：最低 {min_p} 元/小时（若按每次2小时结算需 >= {min_p * 2}元；若未注明价格可判定符合并注明待议）。明显低于{min_p}元/小时一律不符合。\n"
        "4. 可接时间：周末或者工作日晚上（包含周六日全天、平时晚上、时间协商等；如果仅限周一到周五白天则不符合）。\n"
        "5. 严格过滤：排除拉人拉新红包、刷单、与家教无关的杂乱消息。\n\n"
        "请严格只返回合法 JSON，格式如下：\n"
        "{\n"
        '  "match": true 或 false,\n'
        '  "grade_subject": "年级与科目提炼",\n'
        '  "price": "课酬提炼",\n'
        '  "time": "辅导时间提炼",\n'
        '  "location": "地址提炼",\n'
        '  "summary": "一句话核心速览",\n'
        '  "reason": "判定符合或不符合的原因（仅限科目/年级/价格/时间维度，不要评论路线）"\n'
        "}"
    )

    user_prompt = (
        f"群消息内容如下：\n"
        f"-----------------\n"
        f"{content}\n"
        f"-----------------\n"
        f"本地/高德测距初评参考：状态={addr_eval_status}，详情={addr_eval_desc}\n"
        f"请输出判断 JSON："
    )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }

    try:
        resp = requests.post(f"{base_url}/chat/completions", headers=headers, json=payload, timeout=20)
        if resp.status_code == 200:
            result_json = resp.json()
            raw_ans = result_json["choices"][0]["message"]["content"]
            return json.loads(raw_ans), None
        err = f"DeepSeek API 报错: HTTP {resp.status_code} - {resp.text}"
        logging.error(err)
        return {"match": False, "reason": f"DeepSeek API 报错: {resp.status_code}"}, err
    except Exception as e:
        err = f"调用 DeepSeek 异常: {e}"
        logging.error(err)
        return {"match": False, "reason": err}, err

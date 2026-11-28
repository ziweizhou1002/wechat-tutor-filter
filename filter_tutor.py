# -*- coding: utf-8 -*-
"""
微信家教群单子自动筛选工具 (TraceMemo Reader + DeepSeek + 高德地图)
全程严格只读，绝不向任何微信群或联系人发送消息。
仅查询用户指定的家教群。
"""

import os
import sys
import time
import json
import re
import math
import base64
import ctypes
import hashlib
import logging
from datetime import datetime
from ctypes import wintypes
import subprocess
import requests
import urllib.parse

# 脚本所在目录
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(BASE_DIR, ".env")
STATE_FILE = os.path.join(BASE_DIR, "state.json")
LOG_FILE = os.path.join(BASE_DIR, "tutor_filter.log")

# 桌面输出文件
DESKTOP_DIR = os.path.join(os.path.expanduser("~"), "Desktop")
RESULT_FILE = os.path.join(DESKTOP_DIR, "家教筛选结果.txt")

# 强制 stdout / stderr 为 utf-8 编码，防止 Windows 终端打印 ⚡/🎯 时抛出 GBK UnicodeEncodeError
if sys.stdout is not None and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
if sys.stderr is not None and hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

# 日志配置（兼容 pythonw.exe 无控制台静默运行）
log_handlers = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
if sys.stdout is not None:
    log_handlers.append(logging.StreamHandler(sys.stdout))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=log_handlers
)

# ---------------------------------------------------------------------------
# 环境变量读取
# ---------------------------------------------------------------------------
def load_env(env_path):
    env = {}
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env

def _get_cfg(*keys, default=""):
    for k in keys:
        val = CONFIG.get(k)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
        env_val = os.environ.get(k)
        if env_val is not None and str(env_val).strip() != "":
            return str(env_val).strip()
    return default

def _parse_float(val, default=None):
    try:
        return float(val) if val is not None and str(val).strip() != "" else default
    except (TypeError, ValueError):
        return default

CONFIG = load_env(ENV_FILE)
TARGET_ROOM_ID = _get_cfg("TARGET_GROUP_ID", "TARGET_ROOM_ID", default="")
TARGET_ROOM_NAME = _get_cfg("TARGET_GROUP_NAME", "TARGET_ROOM_NAME", default="")
TRACEMEMO_API_URL = _get_cfg("TRACEMEMO_API_URL", default="http://127.0.0.1:6131/api/v1").rstrip("/")
TRACEMEMO_EXE_PATH = _get_cfg("TRACEMEMO_EXE_PATH", default="")
DEEPSEEK_API_KEY = _get_cfg("DEEPSEEK_API_KEY", default="")
DEEPSEEK_BASE_URL = _get_cfg("DEEPSEEK_BASE_URL", default="https://api.deepseek.com").rstrip("/")
DEEPSEEK_MODEL = _get_cfg("DEEPSEEK_MODEL", default="deepseek-chat")
AMAP_API_KEY = _get_cfg("AMAP_API_KEY", default="")

# Bark 手机推送 Key (从 .env 读取，不硬编码；自动兼容完整 URL 或单纯 Key)
_raw_bark = _get_cfg("BARK_KEY", default="")
if "api.day.app/" in _raw_bark:
    BARK_KEY = _raw_bark.split("api.day.app/")[1].split("/")[0].split("?")[0].strip()
else:
    BARK_KEY = _raw_bark

# 筛选基准点与城市配置（全部从 .env / 环境变量读取）
FILTER_CITY = _get_cfg("FILTER_CITY", default="")
CENTER_NAME = _get_cfg("CENTER_NAME", "FILTER_CENTER_NAME", default="出发点")
CENTER_LNG = _parse_float(_get_cfg("CENTER_LNG", "FILTER_CENTER_LNG"), None)
CENTER_LAT = _parse_float(_get_cfg("CENTER_LAT", "FILTER_CENTER_LAT"), None)
METRO_STATION_LOC = _get_cfg("METRO_STATION_LOC", default="")
if not METRO_STATION_LOC and CENTER_LNG is not None and CENTER_LAT is not None:
    METRO_STATION_LOC = f"{CENTER_LNG},{CENTER_LAT}"
MIN_PRICE = _parse_float(_get_cfg("FILTER_MIN_HOURLY_PRICE"), 120.0)
_RESOLVED_CITY = None

def resolve_filter_city(amap_key):
    """优先使用 FILTER_CITY；未配置时通过高德逆地理编码从出发点坐标自动推断并缓存。"""
    global _RESOLVED_CITY
    if FILTER_CITY:
        return FILTER_CITY
    if _RESOLVED_CITY is not None:
        return _RESOLVED_CITY
    if not amap_key or CENTER_LNG is None or CENTER_LAT is None:
        _RESOLVED_CITY = ""
        return ""
    try:
        regeo_url = "https://restapi.amap.com/v3/geocode/regeo"
        res = requests.get(
            regeo_url,
            params={"key": amap_key, "location": f"{CENTER_LNG},{CENTER_LAT}"},
            timeout=6,
        ).json()
        comp = res.get("regeocode", {}).get("addressComponent", {})
        city = comp.get("city") or comp.get("province") or ""
        if isinstance(city, list):
            city = comp.get("province") or ""
        _RESOLVED_CITY = str(city).strip()
    except Exception:
        _RESOLVED_CITY = ""
    return _RESOLVED_CITY

# ---------------------------------------------------------------------------
# TraceMemo 本地 Token 安全提取 (DPAPI 解密)
# ---------------------------------------------------------------------------
class DATA_BLOB(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_byte))]

def unprotect_dpapi(encrypted_bytes):
    blob_in = DATA_BLOB(len(encrypted_bytes), ctypes.cast(ctypes.create_string_buffer(encrypted_bytes), ctypes.POINTER(ctypes.c_byte)))
    blob_out = DATA_BLOB()
    if ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    return None

def get_tracememo_token():
    token = CONFIG.get("TRACEMEMO_API_TOKEN") or os.environ.get("TRACEMEMO_API_TOKEN") or os.environ.get("WECHATEXPLORER_API_TOKEN")
    if token:
        return token

    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        local_state_path = os.path.expandvars(r"%APPDATA%\TraceMemo\Local State")
        token_bin_path = os.path.expandvars(r"%APPDATA%\TraceMemo\local-api-token.bin")
        if not os.path.exists(local_state_path) or not os.path.exists(token_bin_path):
            return None

        with open(local_state_path, "r", encoding="utf-8") as f:
            local_state = json.load(f)
        enc_key = base64.b64decode(local_state['os_crypt']['encrypted_key'])[5:]
        master_key = unprotect_dpapi(enc_key)
        if not master_key:
            return None

        with open(token_bin_path, "rb") as f:
            enc_token = f.read()

        nonce = enc_token[3:15]
        ciphertext_and_tag = enc_token[15:]
        token_bytes = AESGCM(master_key).decrypt(nonce, ciphertext_and_tag, None)
        return token_bytes.decode("utf-8")
    except Exception as e:
        logging.error(f"解密 TraceMemo Token 失败: {e}")
        return None

# ---------------------------------------------------------------------------
# 状态存取 (断点续查、已关闭单号、严格去重)
# ---------------------------------------------------------------------------
def load_state():
    default_state = {
        "last_msg_id": 0,
        "processed_ids": [],
        "pushed_order_numbers": [],
        "pushed_content_hashes": [],
        "closed_order_numbers": []
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                for k, v in default_state.items():
                    if k not in data:
                        data[k] = v
                return data
        except Exception:
            pass
    return default_state

def save_state(state):
    try:
        # 控制状态文件体积
        if len(state.get("processed_ids", [])) > 2000:
            state["processed_ids"] = state["processed_ids"][-1500:]
        if len(state.get("pushed_order_numbers", [])) > 1500:
            state["pushed_order_numbers"] = state["pushed_order_numbers"][-1000:]
        if len(state.get("pushed_content_hashes", [])) > 1500:
            state["pushed_content_hashes"] = state["pushed_content_hashes"][-1000:]
        if len(state.get("closed_order_numbers", [])) > 3000:
            state["closed_order_numbers"] = state["closed_order_numbers"][-2000:]
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.error(f"保存状态失败: {e}")

# ---------------------------------------------------------------------------
# 单号提取、指纹与管理员关闭消息解析
# ---------------------------------------------------------------------------
def extract_order_number(content):
    """提取家教单号（如 102767号家教）"""
    if not content:
        return None
    m = re.search(r'(\d{5,8})\s*号(?:家教|单)?', content)
    if m:
        return m.group(1)
    m = re.search(r'【?订单编号】?\s*[:：]?\s*(\d{5,8})', content)
    if m:
        return m.group(1)
    m = re.search(r'^\s*(\d{5,8})\b', content)
    if m:
        return m.group(1)
    return None

def get_content_fingerprint(content):
    """对原始消息剔除空白与符号后计算文本指纹，用于相同原始消息严格去重"""
    if not content:
        return ""
    norm = re.sub(r'[\s\r\n\t，。、：:；;！!？?【】（）()\-—_]', '', content)
    return hashlib.md5(norm.encode('utf-8')).hexdigest()[:16]

def extract_closed_orders(content):
    """
    提取管理员发布的单子关闭消息 (改动一)。
    格式：NNNNN号家教结束 / NNNNN号家教停止对接 / NNNNN号停止对接 等。
    单号为 5–8 位数字。一条消息中可能包含多个单号，逐个拆解返回列表。
    仅识别带明确“结束”或“停止对接”且带单号标记的管理员格式，避免误伤讨论。
    """
    if not content:
        return []
    if "结束" not in content and "停止对接" not in content:
        return []
    matches = re.findall(r'(\d{5,8})\s*号(?:家教)?\s*(?:结束|停止对接)', content)
    return matches

def clean_closed_orders_from_desktop_file(closed_orders, file_path=RESULT_FILE):
    """
    扫描桌面结果文件，清理掉已经关闭/停止对接的条目，避免用户按过期单子去联系 (改动一)。
    返回被清理的单号列表。
    """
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

            # 优先提取结构化单号（单号：NNNNN），兜底原始正文单号
            m = re.search(r'（单号[：:]\s*(\d{5,8})）', b_str)
            if not m:
                m = re.search(r'(\d{5,8})\s*号(?:家教|单)?', b_str)

            entry_order = m.group(1) if m else None

            if entry_order and entry_order in closed_orders:
                cleaned_orders.append(entry_order)
                logging.info(f"桌面文件清理已关闭过期单目: 单号 {entry_order}")
                continue

            surviving_blocks.append(b_str)

        if cleaned_orders:
            new_content = ""
            for sb in surviving_blocks:
                new_content += f"\n{divider}\n{sb}\n{divider}\n"
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(new_content.strip() + "\n")
            logging.info(f"已成功从桌面文件清理 {len(cleaned_orders)} 条已关闭单子: {cleaned_orders}")

        return cleaned_orders
    except Exception as e:
        logging.error(f"清理桌面结果文件异常: {e}")
        return []

# ---------------------------------------------------------------------------
# 规则 1：性别要求解析
# ---------------------------------------------------------------------------
def check_teacher_gender_requirement(content):
    """
    解析每条单子“对老师要求”里的性别词。
    只推送要求男老师、或不限性别的单子；明确要求女老师的单子不要推送，只写入日志文件备查。
    返回: (allowed: bool, reason: str, teacher_gender_tag: str)
    """
    m_req = re.search(r'(?:【?对老师(?:的)?要求】?|【?老师要求】?|【?教员要求】?|老师要求|要求老师)\s*[:：]?\s*([^\n\r【】]+)', content)
    if m_req:
        req_text = m_req.group(1).strip()
    else:
        lines = content.split('\n')
        req_lines = [l for l in lines if any(k in l for k in ["老师", "教员", "名校", "经验"]) and not any(k in l for k in ["学生性别", "学员性别"])]
        req_text = " ".join(req_lines) if req_lines else content

    # 1. 优先检查男女不限模式
    unisex_patterns = [
        "男/女", "女/男", "男女不限", "男女均可", "不限男女", "不限性别",
        "性别不限", "男女老师均可", "男老师女老师均可", "无性别要求", "男女皆可"
    ]
    for p in unisex_patterns:
        if p in req_text:
            return True, f"教师性别不限({p})", "不限性别"

    # 2. 检查是否明确要求女老师
    female_patterns = [
        "女老师", "女教员", "限女", "仅限女", "女生优先", "最好女", "限女生",
        "只要女", "女性", "女研究生", "女大学生"
    ]
    for fp in female_patterns:
        if fp in req_text:
            return False, f"明确要求女老师({fp})", "女老师"

    # 3. 检查是否要求男老师
    male_patterns = [
        "男老师", "男教员", "限男", "仅限男", "男生优先", "最好男", "限男生",
        "只要男", "男性", "男研究生", "男大学生"
    ]
    for mp in male_patterns:
        if mp in req_text:
            return True, f"要求男老师({mp})", "男老师"

    # 4. 未明确限定性别，放行
    return True, "未限定教师性别", "不限性别"

# ---------------------------------------------------------------------------
# 规则 2：口语要求单独标注
# ---------------------------------------------------------------------------
def check_spoken_english_requirement(content):
    """
    检查是否有口语要求（口语优异、口语好、英语口语流利等）
    返回: (has_spoken: bool, tag: str, spoken_word: str)
    """
    spoken_patterns = [
        "口语优异", "口语好", "英语口语流利", "口语流利", "口语标准",
        "英语口语好", "口语发音标准", "发音标准", "纯正口语", "口语纯正",
        "英语口语优异", "口语优秀", "口语表达流利"
    ]
    for p in spoken_patterns:
        if p in content:
            return True, f"【含口语要求·需人工确认】", p
    return False, "", ""

# ---------------------------------------------------------------------------
# 规则 3：科目分类与推送判定 (物理不再分档与英语同级推送，数学直接跳过)
# ---------------------------------------------------------------------------
def classify_subject(content, analysis=None):
    """
    科目分类与优先级判定：
    - 'physics': 物理单（含理综） -> ⚡ 同级推送（写文件 + 弹窗 + Bark）
    - 'english': 英语单 -> 🎯 同级推送（写文件 + 弹窗 + Bark）
    - 'both': 英语与物理 -> 🎯⚡ 同级推送
    - 'math': 纯数学单 -> 本地直接跳过
    - 'other': 其他科目 -> 跳过
    """
    sub_text = ""
    if analysis:
        sub_text += " " + (analysis.get("grade_subject") or analysis.get("subject") or "")
    m_sub = re.search(r'(?:【?(?:补习科目|辅导科目|科目)】?)\s*[:：]?\s*([^\n\r【】]+)', content)
    if m_sub:
        sub_text += " " + m_sub.group(1)
    
    full_text = sub_text + " " + content

    sub_line = m_sub.group(1).strip() if m_sub else content
    is_eng = "英语" in sub_line or "英语" in content
    is_phy = any(k in sub_line for k in ["物理", "理综"]) or any(k in content for k in ["物理", "理综"])

    # 如果科目行明确指定了其他科目且无英语/物理，避免被正文其他描述误伤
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

def is_english_subject(content, analysis=None):
    return classify_subject(content, analysis) in ["english", "both"]

# ---------------------------------------------------------------------------
# 字段辅助提取 (辅导时间 & 教员要求原样提取)
# ---------------------------------------------------------------------------
def extract_tutoring_time(content, analysis=None):
    """
    提取辅导时间字段，格式如：每周1次，每次2小时，周六日
    优先提取原始单子中【补习时间】/【授课时间】等行，备选 DeepSeek 提炼结果
    """
    m = re.search(r'(?:【?(?:补习时间|授课时间|辅导时间|上课时间|时间安排)】?)\s*[:：]?\s*([^\n\r【】]+)', content)
    if m:
        t = m.group(1).strip()
        if t:
            return t
    if analysis and analysis.get("time"):
        return str(analysis.get("time")).strip()
    return "时间协商/周末为主"

def extract_teacher_requirement(content):
    """
    提取原始单子里的对老师/教员要求（原样带上性别、口语、经验等）
    """
    m = re.search(r'(?:【?(?:对老师(?:的)?要求|老师要求|教员要求|要求老师|教师要求|家教要求)】?)\s*[:：]?\s*([^\n\r【】]+)', content)
    if m:
        req = m.group(1).strip()
        if req:
            return req

    # 逐行检索包含老师要求关键词的行
    for line in content.split('\n'):
        line_clean = line.strip()
        if any(k in line_clean for k in ["对老师要求", "老师要求", "教员要求", "教师要求"]):
            parts = re.split(r'[:：]', line_clean, maxsplit=1)
            if len(parts) > 1 and parts[1].strip():
                return parts[1].strip()
        elif "要求" in line_clean and not any(x in line_clean for x in ["科目", "年级", "地点", "时间", "薪", "成绩"]):
            parts = re.split(r'[:：]', line_clean, maxsplit=1)
            if len(parts) > 1 and parts[1].strip():
                return parts[1].strip()
            return line_clean

    return "男女不限/未限定特殊要求"

# ---------------------------------------------------------------------------
# 地理位置与通勤计算 (规则 3：模糊地址不直接放行)
# ---------------------------------------------------------------------------
def haversine_distance(lon1, lat1, lon2, lat2):
    """计算两经纬度之间的地球表面直线大圆距离（公里）"""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def evaluate_address(address_text):
    """
    通勤模型（新口径）：
    1. 起点为 .env 中配置的出发点坐标（CENTER_LNG, CENTER_LAT）及参考地铁站坐标（METRO_STATION_LOC）。
    2. 路由：地铁优先；仅当骑车直达能在20分钟内到达时，才直接骑车（不走地铁）。
    3. 总时间 = 地铁乘车时长（含站内换乘）+ 出地铁后接驳时间。
    4. 接驳时间 = （步行时间 + 骑车时间）/ 2，其中步行按5km/h、骑车按15km/h计算；不默认地铁口固定有自行车，接驳不许只按骑车算。
       （即接驳时间 = 8.0 * 接驳公里数 分钟）
    5. 一票否决：总时间大于60分钟的单子，返回“不符合”，后续流程不调 DeepSeek，不写文件，不弹窗，不推 Bark。
    6. 线上辅导：无通勤限制，直接返回“符合”。
    """
    if not address_text:
        return "待人工确认", "地址为空，待人工确认"

    addr = address_text.strip()
    
    # 1. 线上辅导
    if any(k in addr for k in ["线上", "网课", "腾讯会议", "远程", "不用去线下", "微信语音"]):
        return "符合", "线上辅导，无通勤时间限制"

    global AMAP_API_KEY
    if not AMAP_API_KEY:
        AMAP_API_KEY = load_env(ENV_FILE).get("AMAP_API_KEY", "").strip()

    if not AMAP_API_KEY:
        return "待人工确认", "未配置高德 API Key，保留人工核验"

    if CENTER_LNG is None or CENTER_LAT is None:
        return "待人工确认", "未配置出发点坐标（CENTER_LNG/CENTER_LAT），待人工确认"

    try:
        city = resolve_filter_city(AMAP_API_KEY)

        # 高德地理编码解析目的地坐标
        geo_url = "https://restapi.amap.com/v3/geocode/geo"
        geo_params = {"key": AMAP_API_KEY, "address": addr}
        if city:
            geo_params["city"] = city
        geo_res = requests.get(geo_url, params=geo_params, timeout=6).json()
        if not geo_res.get("geocodes"):
            return "待人工确认", f"高德地图未检索到具体坐标（{addr}），待人工确认"
        
        dest_loc = geo_res["geocodes"][0]["location"]
        dest_lng, dest_lat = map(float, dest_loc.split(","))

        # 计算目的地与出发点（CENTER_NAME）直线大圆距离
        direct_dist = haversine_distance(CENTER_LNG, CENTER_LAT, dest_lng, dest_lat)

        # 直线距离超出25公里，根据城市地铁与路网常规速度必然远超60分钟范围，一票否决
        if direct_dist > 25.0:
            return "不符合", f"直线距离约{direct_dist:.1f}km远超60分钟范围，超时一票否决"

        # 路由判定 1：仅当骑车直达能在20分钟内到达时，才直接骑车（不走地铁）
        # 骑车按 15 km/h 计算，结合路网弯曲系数 1.25，20分钟对应约 4.0 公里直线距离
        bike_direct_min = (direct_dist * 1.25 / 15.0) * 60.0
        if bike_direct_min <= 20.0:
            return "符合", f"{CENTER_NAME}骑车直达约{bike_direct_min:.1f}分钟(距离约{direct_dist:.1f}km <= 20分钟)"

        if not city:
            return "待人工确认", "未配置 FILTER_CITY，无法调用高德公交路径规划，待人工确认"

        # 路由判定 2：地铁优先（从参考地铁站 METRO_STATION_LOC 出发，未配置时回退出发点坐标）
        transit_url = "https://restapi.amap.com/v3/direction/transit/integrated"
        t_params = {
            "key": AMAP_API_KEY,
            "origin": METRO_STATION_LOC or f"{CENTER_LNG},{CENTER_LAT}",
            "destination": dest_loc,
            "city": city,
            "strategy": 0
        }
        
        t_res = None
        for attempt in range(2):
            try:
                resp = requests.get(transit_url, params=t_params, timeout=12)
                t_res = resp.json()
                break
            except Exception as ex:
                if attempt == 1:
                    raise ex
                time.sleep(0.5)

        transits = t_res.get("route", {}).get("transits", []) if t_res else []

        if not transits:
            return "待人工确认", f"直线距离约{direct_dist:.1f}km，高德未返回有效换乘数据，待人工确认"

        best_total = 9999.0
        best_detail = ""

        for t in transits:
            metro_min = 0
            last_stop_name = ""
            last_stop_loc = None

            for seg in t.get("segments", []):
                bus = seg.get("bus", {}).get("buslines", [])
                if bus:
                    b = bus[0]
                    dur_m = int(b.get("duration", 0)) // 60
                    metro_min += dur_m
                    last_stop_name = b.get("arrival_stop", {}).get("name", "")
                    if b.get("arrival_stop", {}).get("location"):
                        last_stop_loc = b.get("arrival_stop", {}).get("location")
                w = seg.get("walking", {})
                if bus and w and int(w.get("distance", 0)) < 600:
                    metro_min += int(w.get("duration", 0)) // 60

            # 下车后的末端接驳距离（米）
            last_seg = t.get("segments", [])[-1]
            egress_m = int(last_seg.get("walking", {}).get("distance", 0))
            if egress_m == 0 and last_stop_loc:
                slng, slat = map(float, last_stop_loc.split(","))
                egress_m = int(haversine_distance(slng, slat, dest_lng, dest_lat) * 1000 * 1.3)

            egress_km = egress_m / 1000.0
            # 接驳时间 = （步行时间 + 骑车时间）/ 2
            # 步行按5km/h = 12分/km，骑车按15km/h = 4分/km，平均即为 8.0分/km
            walk_min = (egress_km / 5.0) * 60.0
            bike_min = (egress_km / 15.0) * 60.0
            connect_min = (walk_min + bike_min) / 2.0
            total_commute = metro_min + connect_min

            if total_commute < best_total:
                best_total = total_commute
                best_detail = f"地铁乘车及换乘约{metro_min}分(至{last_stop_name}) + 接驳约{connect_min:.1f}分(距站{egress_km:.1f}km) = 全程约{total_commute:.1f}分钟"

        if best_total <= 60.0:
            return "符合", f"{best_detail} <= 60分钟"
        else:
            # 总时间大于60分钟一票否决
            return "不符合", f"{best_detail} > 60分钟，一票否决排除"

    except Exception as e:
        logging.warning(f"高德通勤测算异常: {e}")
        if 'direct_dist' in locals() and direct_dist > 20.0:
            return "不符合", f"测算异常且直线距离约{direct_dist:.1f}km偏远，一票否决排除"
        return "待人工确认", f"测算异常({e})，待人工确认"

def clean_overtime_orders_from_desktop_file(file_path=RESULT_FILE):
    """
    按新算法重算桌面文件里现有条目，总时间大于60分钟的全部清除（超时或远郊条目将被自动清除）。
    """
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

            # 提取上课地址
            m_loc = re.search(r'【上课地址】：([^\n\r]+)', e)
            addr = m_loc.group(1).strip() if m_loc else ""

            # 提取单号
            m_no = re.search(r'单号[：:]?\s*(\d+)', e)
            order_no = m_no.group(1) if m_no else "无单号"

            # 提取科目
            m_sub = re.search(r'【年级科目】：([^\n\r]+)', e)
            sub = m_sub.group(1).strip() if m_sub else ""

            # 按新口径重新评估
            status, desc = evaluate_address(addr)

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
            logging.info(f"已按新通勤算法从桌面文件清理 {len(removed_orders)} 条超时单目: {removed_orders}")

        return removed_orders
    except Exception as e:
        logging.error(f"清理桌面超时条目异常: {e}")
        return []

# ---------------------------------------------------------------------------
# 本地规则初筛 (科目 / 价格 / 年级 / 广告)
# ---------------------------------------------------------------------------
def local_quick_filter(content):
    """
    本地高速初筛：
    - 排除拉人、结算、推广
    - 检查是否为家教单
    - 检查年级：排除高三
    - 检查科目是否涉及数学/物理/英语
    - 粗略检查价格下限
    """
    if not content or len(content) < 15:
        return False, "内容过短"

    # 排除广告/推广/拉人
    if any(k in content for k in ["拉人结算", "每人限拉", "邀请同学", "外卖兼职", "刷单", "淘宝兼职"]):
        return False, "非家教单（推广/拉人）"

    # 必须具备家教特征
    tutor_tags = ["家教", "补习", "辅导", "学员", "求教", "号单", "年级", "课酬", "报价"]
    if not any(k in content for k in tutor_tags):
        return False, "无家教关键词"

    # 明确排除高三年级或高考冲刺订单
    if re.search(r'(?:【?学生年级】?|年级)\s*[:：]?\s*高三', content) or "高三年级" in content or "高考冲刺" in content or re.search(r'高三(?:数学|物理|英语|理综|学员|学生)', content):
        return False, "年级为高三（按要求排除）"

    # 科目初筛：仅保留物理、英语（含理综）；纯数学直接跳过（不调 DeepSeek，不写文件，不弹窗，不推 Bark）
    m_sub = re.search(r'(?:【?(?:补习科目|辅导科目|科目)】?)\s*[:：]?\s*([^\n\r【】]+)', content)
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

    # 提取价格数字
    price_matches = re.findall(r'(\d+)\s*(?:元|/|块|一小时|每小时|/小时|/h)', content)
    prices = [int(p) for p in price_matches]
    
    # 提取总价形如 240/2小时, 260每次两小时
    total_price_matches = re.findall(r'(\d+)\s*(?:元|/|块)?\s*(?:每次|/)?\s*(?:2|两)\s*小时', content)
    for tp in total_price_matches:
        prices.append(int(tp) // 2)

    # 如果提取到明确时薪且所有提取到的时薪都明显低于阈值，则过滤
    if prices and all(p < MIN_PRICE for p in prices):
        return False, f"时薪过低 ({prices} < {int(MIN_PRICE)})"

    return True, "通过本地初筛"

# ---------------------------------------------------------------------------
# DeepSeek 语义精确判断
# ---------------------------------------------------------------------------
def ask_deepseek_filter(content, addr_eval_status, addr_eval_desc):
    """
    调用 DeepSeek 官方 API 做精确综合判断
    严格只有经 DeepSeek 返回 match: True 才算命中
    """
    global DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
    cfg = load_env(ENV_FILE)
    DEEPSEEK_API_KEY = cfg.get("DEEPSEEK_API_KEY", "").strip()
    DEEPSEEK_BASE_URL = cfg.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    DEEPSEEK_MODEL = cfg.get("DEEPSEEK_MODEL", "deepseek-chat")

    if not DEEPSEEK_API_KEY:
        logging.warning("未配置 DEEPSEEK_API_KEY，跳过未核验候选单")
        return {
            "match": False,
            "reason": "未配置 DEEPSEEK_API_KEY，不记录未经 AI 审核的单子"
        }

    system_prompt = (
        "你是一个专业的微信家教群订单智能筛选助手。你的任务是审核家教群消息的内容是否符合用户的求职标准。\n"
        "【重要特别说明】：地理与通勤路线已由 Python 程序通过高德地图 API 完成高精度算法判定并确认合格（全程地铁时长 + 骑行/步行接驳时长 <= 60分钟 或为线上单）。你绝不需要去推测、计算或判断任何交通路线与距离！\n\n"
        "【你的审核职责（仅限于以下文本维度）】\n"
        "1. 辅导科目：仅限物理、英语（含理综）。【数学单坚决排除不符合】（凡是仅辅导数学/高数等直接判定为 match: false；若仅有语文、化学、生物等也判定为不符合）。\n"
        "2. 年级要求：小学各年级、初中各年级（初一/初二/初三）、高中高一、高二均符合；【坚决排除高三】（凡是高三年级、高三毕业班、高考冲刺单子一律判定为不符合）。\n"
        f"3. 价格下限：最低 {int(MIN_PRICE)} 元/小时（若按每次2小时结算需 >= {int(MIN_PRICE * 2)}元；若未注明价格可判定符合并注明待议）。明显低于{int(MIN_PRICE)}元/小时一律不符合。\n"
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
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"}
    }

    try:
        resp = requests.post(f"{DEEPSEEK_BASE_URL}/chat/completions", headers=headers, json=payload, timeout=20)
        if resp.status_code == 200:
            result_json = resp.json()
            raw_ans = result_json["choices"][0]["message"]["content"]
            return json.loads(raw_ans)
        else:
            logging.error(f"DeepSeek API 报错: HTTP {resp.status_code} - {resp.text}")
            return {"match": False, "reason": f"DeepSeek API 报错: {resp.status_code}"}
    except Exception as e:
        logging.error(f"调用 DeepSeek 异常: {e}")
        return {"match": False, "reason": f"调用 DeepSeek 异常: {e}"}

# ---------------------------------------------------------------------------
# 结果写入桌面文件 & Windows 弹窗通知 (改动二：科目优先级以英语为主)
# ---------------------------------------------------------------------------
def write_hit_to_desktop(msg_time, original_text, analysis, addr_status, addr_desc, order_no=None, spoken_info=None, subject_type="english"):
    """
    将通过筛选的家教单写入桌面文件。
    物理单标记 ⚡，英语单标记 🎯，英物双科标记 🎯⚡。
    口语要求、待人工确认地址均进行显著首行及核心速览标注。
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    divider = "=" * 65

    # 口语标注
    spoken_header = ""
    if spoken_info and spoken_info[0]:
        spoken_header = f"【口语要求提示】：⚠️ 本单包含口语要求（“{spoken_info[2]}”），请人工核对决定是否接单！\n"

    # 科目分类标识（物理⚡ / 英语🎯 / 纯数学直接跳过）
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

    # 审核状态与速览标题
    if addr_status == "待人工确认":
        audit_status = "⚠️ 待人工确认（高德无法确认 60 分钟内地铁直达，需人工核对实际路线）"
        summary_title = f"{priority_tag}【⚠️待人工确认】{analysis.get('summary', '候选家教单')}"
    else:
        audit_status = "已通过 高德测距 + DeepSeek 智能语义 双重严审"
        summary_title = f"{priority_tag}{analysis.get('summary', '符合条件的家教单')}"

    if spoken_info and spoken_info[0]:
        summary_title = f"【含口语要求】{summary_title}"

    order_str = f"（单号：{order_no}）" if order_no else ""

    entry = f"""
{divider}
{spoken_header}【科目分类】：{subject_category_tag}
【发现时间】：{now_str}
【消息时间】：{msg_time}{order_str}
【审核状态】：{audit_status}
【核心速览】：{summary_title}
【年级科目】：{analysis.get('grade_subject', analysis.get('subject', '物理/英语'))}
【课酬报价】：{analysis.get('price', f'>={int(MIN_PRICE)}/h')}
【辅导时间】：{analysis.get('time', '周末/平时晚上')}
【上课地址】：{analysis.get('location', '待确认')}
【通勤测算】：{addr_status}（{addr_desc}）
【审核原因】：{analysis.get('reason', '各项均符合用户要求')}
----------------- 原始群消息 -----------------
{original_text.strip()}
{divider}
"""
    try:
        with open(RESULT_FILE, "a", encoding="utf-8") as f:
            f.write(entry)
        logging.info(f"已将命中家教单记录到桌面文件: {RESULT_FILE} (单号: {order_no or '无'}, 科目分类: {subject_type})")
    except Exception as e:
        logging.error(f"写入桌面文件失败: {e}")

def send_windows_toast(title, body):
    """
    使用 Windows 原生 Toast 弹窗通知，轻量无黑框
    """
    ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$textNodes = $template.GetElementsByTagName('text')
$textNodes.Item(0).AppendChild($template.CreateTextNode('{title}')) > $null
$textNodes.Item(1).AppendChild($template.CreateTextNode('{body}')) > $null
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\cmd.exe')
$notification = [Windows.UI.Notifications.ToastNotification]::new($template)
$notifier.Show($notification)
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            timeout=5
        )
    except Exception as e:
        logging.warning(f"弹窗通知发送失败: {e}")

# ---------------------------------------------------------------------------
# Bark 手机推送通知 (iOS/Android Bark App)
# ---------------------------------------------------------------------------
def send_bark_push(title, body):
    """
    通过 Bark API 发送手机推送通知 (GET 请求，分组为“家教”)
    要求:
    1. BARK_KEY 从 .env 读取，不写死在代码中;
    2. 失败不影响主流程 (写日志后静默继续).
    """
    if not BARK_KEY:
        logging.debug("未配置 BARK_KEY，跳过 Bark 手机推送")
        return False

    try:
        quoted_key = urllib.parse.quote(BARK_KEY, safe="")
        quoted_title = urllib.parse.quote(str(title), safe="")
        quoted_body = urllib.parse.quote(str(body), safe="")
        quoted_grp = urllib.parse.quote("家教", safe="")
        url = f"https://api.day.app/{quoted_key}/{quoted_title}/{quoted_body}?group={quoted_grp}"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            logging.info(f"Bark 手机推送成功: {title}")
            return True
        else:
            logging.warning(f"Bark 手机推送返回非200状态: HTTP {resp.status_code} - {resp.text}")
            return False
    except Exception as e:
        logging.warning(f"Bark 手机推送发生异常: {e}")
        return False

# ---------------------------------------------------------------------------
# TraceMemo 服务自动保活与拉起
# ---------------------------------------------------------------------------
def ensure_tracememo_running():
    try:
        resp = requests.get(f"{TRACEMEMO_API_URL}/health", timeout=1)
        if resp.status_code == 200:
            return True
    except Exception:
        pass

    logging.info("检测到 TraceMemo Reader 未响应，正在尝试自动拉起...")
    try:
        tracememo_exe = TRACEMEMO_EXE_PATH
        if not tracememo_exe:
            logging.warning("未配置 TRACEMEMO_EXE_PATH，跳过自动拉起 TraceMemo（如需自动拉起请在 .env 中配置）")
            return False
        if not os.path.exists(tracememo_exe):
            logging.warning(f"配置的 TRACEMEMO_EXE_PATH 不存在: {tracememo_exe}")
            return False
        subprocess.Popen([tracememo_exe], cwd=os.path.dirname(tracememo_exe))
        for _ in range(8):
            time.sleep(1)
            try:
                if requests.get(f"{TRACEMEMO_API_URL}/health", timeout=1).status_code == 200:
                    logging.info("TraceMemo Reader 已成功自动启动并恢复通信！")
                    return True
            except Exception:
                pass
    except Exception as e:
        logging.error(f"拉起 TraceMemo 发生异常: {e}")
    return False

# ---------------------------------------------------------------------------
# 主轮询与单次执行逻辑
# ---------------------------------------------------------------------------
def run_filter(manual_test=False, test_limit=30, candidate_msgs=None):
    if candidate_msgs is None and not TARGET_ROOM_ID:
        logging.error("未配置目标群聊 ID（请在 .env 中设置 TARGET_GROUP_ID 或 TARGET_ROOM_ID），本次检查中止。")
        return []
    logging.info(f"开始执行家教群筛选检查 (目标群: {TARGET_ROOM_NAME or '未命名'} | {TARGET_ROOM_ID})...")
    ensure_tracememo_running()

    state = load_state()
    last_msg_id = int(state.get("last_msg_id", 0))
    processed_ids = set(str(x) for x in state.get("processed_ids", []))
    pushed_orders = set(str(x) for x in state.get("pushed_order_numbers", []))
    pushed_hashes = set(str(x) for x in state.get("pushed_content_hashes", []))
    closed_orders = set(str(x) for x in state.get("closed_order_numbers", []))

    is_test_mode = candidate_msgs is not None
    if candidate_msgs is not None:
        candidates_to_check = candidate_msgs
        logging.info(f"【专项测试模式】待检查指定候选消息: {len(candidates_to_check)} 条（测试推送标题将强制添加【测试】，不写入正式桌面文件）")
    else:
        token = get_tracememo_token()
        if not token:
            logging.error("无法获取 TraceMemo API Token，请确认 TraceMemo 正在运行！")
            return []

        headers = {"Authorization": f"Bearer {token}"}
        
        # 严格只读查询目标群聊消息
        try:
            url = f"{TRACEMEMO_API_URL}/chatlog"
            params = {"talker": TARGET_ROOM_ID}
            resp = requests.get(url, headers=headers, params=params, timeout=10)
            if resp.status_code != 200:
                logging.error(f"请求 TraceMemo API 失败: HTTP {resp.status_code} - {resp.text}")
                return []
            data = resp.json()
            messages = data.get("messages", [])
        except Exception as e:
            logging.error(f"连接 TraceMemo 发生异常: {e}")
            return []

        logging.info(f"成功获取该群消息总计 {len(messages)} 条")

        # 阶段 1：先扫描群内最近消息，收集所有已关闭/停止对接单号 (改动一)
        scan_scope = messages[-300:] if len(messages) > 300 else messages
        newly_closed = set()
        for m in scan_scope:
            c = m.get("content", "")
            c_list = extract_closed_orders(c)
            if c_list:
                newly_closed.update(c_list)

        if newly_closed - closed_orders:
            diff_count = len(newly_closed - closed_orders)
            closed_orders.update(newly_closed)
            logging.info(f"从群消息中解析并新增已关闭单号 {diff_count} 个，当前累计已关闭单号总数: {len(closed_orders)}")
            state["closed_order_numbers"] = list(closed_orders)
            save_state(state)

        # 初次运行初始化：记录最后 30 条作为新检查起点，避免回溯上万条早期历史
        if last_msg_id == 0 and messages:
            if len(messages) > 30:
                last_msg_id = int(messages[-30].get("id", 0))
                logging.info(f"初次初始化状态：将早期历史记录标记为已读，起始检查位置 ID: {last_msg_id} (最新 ID: {messages[-1].get('id')})")
            state["last_msg_id"] = last_msg_id
            save_state(state)

        if manual_test:
            candidates_to_check = messages[-test_limit:]
        else:
            candidates_to_check = [
                m for m in messages
                if int(m.get("id", 0)) > last_msg_id and str(m.get("id")) not in processed_ids
            ]

        logging.info(f"本次待检查新消息: {len(candidates_to_check)} 条 (基准最新 ID: {last_msg_id})")

    # 如果是传入测试消息模式，执行两遍过：先扫描第一遍收集已关闭单号 (改动一之两遍过)
    if candidate_msgs is not None:
        cand_closed = set()
        for m in candidate_msgs:
            c_list = extract_closed_orders(m.get("content", ""))
            if c_list:
                cand_closed.update(c_list)
        if cand_closed:
            closed_orders.update(cand_closed)
            state["closed_order_numbers"] = list(closed_orders)
            save_state(state)
            logging.info(f"【测试两遍过】第一遍扫描完成，从测试候选消息中提取已关闭单号 {len(cand_closed)} 个: {cand_closed}")

    hits = []

    for msg in candidates_to_check:
        msg_id = msg.get("id")
        content = msg.get("content", "")
        msg_time = msg.get("datetime", "")

        curr_num_id = int(msg_id) if str(msg_id).isdigit() else 0
        if curr_num_id > last_msg_id and candidate_msgs is None:
            last_msg_id = curr_num_id

        # 标记已处理 ID
        if msg_id and candidate_msgs is None:
            processed_ids.add(str(msg_id))

        # 检查是否为管理员关闭消息（纯关闭消息归档跳过，避免进入家教审核）
        if extract_closed_orders(content) and "【补习科目】" not in content and "补习科目" not in content:
            logging.info(f"管理员关闭通知消息已归档 (ID {msg_id})")
            continue

        # 步骤 1: 本地关键词初筛 (科目/价格/年级/广告过滤)
        pass_quick, reason = local_quick_filter(content)
        if not pass_quick:
            continue

        # 步骤 2: 提取单号与消息指纹
        order_no = extract_order_number(content)
        content_hash = get_content_fingerprint(content)

        # 步骤 2.1: 已关闭单号校验拦截 (改动一)
        if order_no and order_no in closed_orders:
            logging.info(f"已结束单子跳过 (ID {msg_id}, 单号 {order_no}): 该单已在关闭列表中(结束/停止对接)，不予推送")
            continue

        # 步骤 2.2: 重复推送检查 (规则 4)
        if order_no and order_no in pushed_orders:
            logging.info(f"去重跳过 (ID {msg_id}, 单号 {order_no}): 该单号此前已推送，不再重复推送")
            continue

        if content_hash in pushed_hashes:
            logging.info(f"去重跳过 (ID {msg_id}): 相同原始消息此前已推送，不再重复推送")
            continue

        # 步骤 3: 教师性别要求严格检查 (规则 1)
        gender_allowed, gender_reason, gender_tag = check_teacher_gender_requirement(content)
        if not gender_allowed:
            logging.info(f"性别规则拦截 (ID {msg_id}, 单号 {order_no or '无'}): {gender_reason}，已记录日志备查，不予推送")
            continue

        # 步骤 4: 口语要求检测 (规则 2)
        spoken_info = check_spoken_english_requirement(content)
        if spoken_info[0]:
            logging.info(f"识别到口语要求 (ID {msg_id}, 单号 {order_no or '无'}): “{spoken_info[2]}”，将进行醒目标注")

        # 步骤 5: 地址与通勤评估 (规则 3)
        addr_match = re.search(r'(?:【?地址】?|位置)\s*[:：]\s*([^\n\r【】]+)', content)
        addr_text = addr_match.group(1).strip() if addr_match else ""
        addr_status, addr_desc = evaluate_address(addr_text)

        if addr_status == "不符合":
            logging.info(f"通勤超时排除 (ID {msg_id}): {addr_desc}")
            continue

        logging.info(f"通勤评估状态 [{addr_status}] (ID {msg_id}): {addr_desc}，进入 DeepSeek 纯文本语义核验...")

        # 步骤 6: DeepSeek 纯文本语义核验
        analysis = ask_deepseek_filter(content, addr_status, addr_desc)
        if analysis.get("match") is True:
            # 判断科目分类（改动一/二：物理单与英语同级推送，纯数学直接跳过）
            subject_type = classify_subject(content, analysis)
            if subject_type not in ["physics", "english", "both"]:
                logging.info(f"科目不符合跳过 (ID {msg_id}, 单号 {order_no}): {subject_type}（数学或非物英科目）")
                continue

            hits.append((msg, analysis, addr_status, addr_desc, order_no, spoken_info, subject_type))
            logging.info(f"===> 成功命中！{analysis.get('summary')} (科目分类: {subject_type})")
            
            # 步骤 7: 写入桌面文件（测试单绝不写入正式桌面文件）
            if not is_test_mode:
                write_hit_to_desktop(msg_time, content, analysis, addr_status, addr_desc, order_no, spoken_info, subject_type=subject_type)
            else:
                logging.info(f"【测试模式】单号 {order_no} 为测试单，跳过写入正式桌面文件，保持正式文件纯净。")
            
            # 步骤 7.1: 弹窗与 Bark 手机推送 (物理单与英语同级推送)
            sub = analysis.get('grade_subject') or analysis.get('subject') or ('物理' if subject_type == 'physics' else '英语')
            pr = analysis.get('price', '时薪达标')
            loc = analysis.get('location', f'{CENTER_NAME}周边/待确认')

            # 标题与标签设置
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

            if spoken_info and spoken_info[0]:
                toast_title_tags.append("含口语")
                toast_body_tags.append("[含口语]")

            if addr_status == "待人工确认":
                toast_title_tags.append("待确认")
                toast_body_tags.append("[待确认]")

            toast_title = f"【{'·'.join(toast_title_tags)}】" if is_test_mode else f"【家教提醒·{'·'.join(toast_title_tags)}】"
            body_prefix = "".join(toast_body_tags) + " " if toast_body_tags else ""
            toast_body = f"{body_prefix}发现匹配单：{sub} | {pr} | {loc}"
            send_windows_toast(toast_title, toast_body)

            # Bark 手机推送 (标题带标识或科目名，正文包含单号、科目、时薪、时间、地点、通勤、要求)
            commute_text = addr_desc if addr_desc else addr_status
            tutoring_time = extract_tutoring_time(content, analysis)
            teacher_req = extract_teacher_requirement(content)

            if is_test_mode:
                bark_title = f"【测试·家教·{subj_tag}】{sub}"
            else:
                bark_title = f"【家教·{subj_tag}】{sub}"

            bark_body_lines = []
            if is_test_mode:
                bark_body_lines.append("⚠️【此为本地验收测试，非群内真实单】")

            bark_body_lines.extend([
                f"单号：{order_no or '无'}",
                f"科目：{sub}",
                f"时薪：{pr}",
                f"时间：{tutoring_time}",
                f"地点：{loc}",
                f"通勤：{commute_text}",
                f"要求：{teacher_req}"
            ])
            bark_body = "\n".join(bark_body_lines)
            send_bark_push(bark_title, bark_body)

            # 步骤 8: 记录已推送单号与指纹，完成去重持久化（测试模式不污染持久化状态）
            if not is_test_mode:
                if order_no:
                    pushed_orders.add(order_no)
                pushed_hashes.add(content_hash)

                state["pushed_order_numbers"] = list(pushed_orders)
                state["pushed_content_hashes"] = list(pushed_hashes)
                save_state(state)

    # 步骤 9: 轮询后扫描桌面结果文件，清理已关闭单目及新通勤算法下超时单目 (改动一及改动三)
    cleaned = clean_closed_orders_from_desktop_file(closed_orders, RESULT_FILE)
    if cleaned:
        logging.info(f"本轮检查已完成桌面过期单目清理，共清理 {len(cleaned)} 条: {cleaned}")
    cleaned_ot = clean_overtime_orders_from_desktop_file(RESULT_FILE)
    if cleaned_ot:
        logging.info(f"本轮检查已完成桌面超时单目清理，共清理 {len(cleaned_ot)} 条: {cleaned_ot}")

    # 保存已处理消息 ID 与最新游标
    if candidate_msgs is None and not manual_test:
        state["last_msg_id"] = last_msg_id
        state["processed_ids"] = list(processed_ids)
        save_state(state)

    logging.info(f"本次筛选完成，实际推送命中 {len(hits)} 条符合条件的单子。")
    return hits

# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def _uncaught_handler(ex_cls, ex, tb):
    logging.critical("未捕获的全局异常！", exc_info=(ex_cls, ex, tb))
sys.excepthook = _uncaught_handler

# ---------------------------------------------------------------------------
# 单实例互斥锁（确保已在运行则不启动新实例）
# ---------------------------------------------------------------------------
_instance_mutex_handle = None

def acquire_process_lock():
    global _instance_mutex_handle
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        mutex_name = "Local\\WeChatTutorFilter_SingleInstance_Mutex"
        _instance_mutex_handle = kernel32.CreateMutexW(None, False, mutex_name)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        return True
    except Exception as e:
        logging.warning(f"创建单实例互斥锁异常: {e}")
        return True

if __name__ == "__main__":
    if not acquire_process_lock():
        logging.info("【互斥拦截】检测到已有筛选器实例正在运行中，已在运行则不启动新实例，本次自动退出。")
        sys.exit(0)

    if "--daemon" in sys.argv:
        logging.info(f"【常驻后台】启动家教单子自动筛选服务（PID: {os.getpid()}，每 5 分钟轮询一次）...")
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

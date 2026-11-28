# -*- coding: utf-8 -*-
"""环境变量加载、新旧配置键兼容、多群解析与校验。"""

from dataclasses import dataclass, field
import os
from typing import Mapping, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.path.join(BASE_DIR, ".env")
STATE_FILE = os.path.join(BASE_DIR, "state.json")
GEO_CACHE_FILE = os.path.join(BASE_DIR, "geo_cache.json")
LOG_FILE = os.path.join(BASE_DIR, "tutor_filter.log")
DESKTOP_DIR = os.path.join(os.path.expanduser("~"), "Desktop")
RESULT_FILE = os.path.join(DESKTOP_DIR, "家教筛选结果.txt")


def load_env(env_path: str = ENV_FILE) -> dict[str, str]:
    """解析 .env 键值文件，不依赖第三方 dotenv 库。"""
    env: dict[str, str] = {}
    if env_path and os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def parse_target_groups(raw_ids: str, raw_names: str = "") -> list[tuple[str, str]]:
    """按英文逗号解析多个目标群 ID 与群名，群名缺失时回退为群 ID。"""
    ids = [part.strip() for part in (raw_ids or "").split(",") if part.strip()]
    names = [part.strip() for part in (raw_names or "").split(",")] if raw_names else []
    groups: list[tuple[str, str]] = []
    for idx, gid in enumerate(ids):
        gname = names[idx] if idx < len(names) and names[idx] else gid
        groups.append((gid, gname))
    return groups


def _get_cfg(
    config_map: Mapping[str, str],
    environ: Mapping[str, str],
    *keys: str,
    default: str = "",
) -> str:
    for k in keys:
        val = config_map.get(k)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
        env_val = environ.get(k)
        if env_val is not None and str(env_val).strip() != "":
            return str(env_val).strip()
    return default


def _parse_float(val: Optional[str], default: Optional[float] = None) -> Optional[float]:
    try:
        return float(val) if val is not None and str(val).strip() != "" else default
    except (TypeError, ValueError):
        return default


def _parse_int(val: Optional[str], default: int) -> int:
    try:
        return int(float(val)) if val is not None and str(val).strip() != "" else default
    except (TypeError, ValueError):
        return default


def _parse_bark_key(raw_bark: str) -> str:
    raw = (raw_bark or "").strip()
    if "api.day.app/" in raw:
        return raw.split("api.day.app/")[1].split("/")[0].split("?")[0].strip()
    return raw


@dataclass
class AppConfig:
    target_groups: list[tuple[str, str]] = field(default_factory=list)
    tracememo_api_url: str = "http://127.0.0.1:6131/api/v1"
    tracememo_api_token: str = ""
    tracememo_exe_path: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    amap_api_key: str = ""
    filter_city: str = ""
    center_name: str = "出发点"
    center_lng: Optional[float] = None
    center_lat: Optional[float] = None
    metro_station_loc: str = ""
    min_price: float = 120.0
    bark_key: str = ""
    geo_cache_ttl_days: float = 30.0
    alert_cooldown_hours: float = 6.0
    alert_failure_threshold: int = 3
    env_file: str = ENV_FILE
    state_file: str = STATE_FILE
    geo_cache_file: str = GEO_CACHE_FILE
    result_file: str = RESULT_FILE

    @property
    def target_room_id(self) -> str:
        return ",".join(gid for gid, _ in self.target_groups)

    @property
    def target_room_name(self) -> str:
        return ",".join(gname for _, gname in self.target_groups)


def load_config(
    env_path: str = ENV_FILE,
    environ: Optional[Mapping[str, str]] = None,
) -> AppConfig:
    """加载并合并 .env 与环境变量配置，兼容 v1.0.0 旧变量名。"""
    file_cfg = load_env(env_path)
    env_map = os.environ if environ is None else environ

    raw_ids = _get_cfg(file_cfg, env_map, "TARGET_GROUP_ID", "TARGET_ROOM_ID", default="")
    raw_names = _get_cfg(file_cfg, env_map, "TARGET_GROUP_NAME", "TARGET_ROOM_NAME", default="")
    target_groups = parse_target_groups(raw_ids, raw_names)

    center_lng = _parse_float(_get_cfg(file_cfg, env_map, "CENTER_LNG", "FILTER_CENTER_LNG"), None)
    center_lat = _parse_float(_get_cfg(file_cfg, env_map, "CENTER_LAT", "FILTER_CENTER_LAT"), None)
    metro_station_loc = _get_cfg(file_cfg, env_map, "METRO_STATION_LOC", default="")
    if not metro_station_loc and center_lng is not None and center_lat is not None:
        metro_station_loc = f"{center_lng},{center_lat}"

    min_price = _parse_float(_get_cfg(file_cfg, env_map, "FILTER_MIN_HOURLY_PRICE"), 120.0)
    geo_cache_ttl_days = _parse_float(_get_cfg(file_cfg, env_map, "GEO_CACHE_TTL_DAYS"), 30.0)
    alert_cooldown_hours = _parse_float(_get_cfg(file_cfg, env_map, "ALERT_COOLDOWN_HOURS"), 6.0)
    alert_failure_threshold = _parse_int(_get_cfg(file_cfg, env_map, "ALERT_FAILURE_THRESHOLD"), 3)

    return AppConfig(
        target_groups=target_groups,
        tracememo_api_url=_get_cfg(
            file_cfg, env_map, "TRACEMEMO_API_URL", default="http://127.0.0.1:6131/api/v1"
        ).rstrip("/"),
        tracememo_api_token=_get_cfg(
            file_cfg, env_map, "TRACEMEMO_API_TOKEN", "WECHATEXPLORER_API_TOKEN", default=""
        ),
        tracememo_exe_path=_get_cfg(file_cfg, env_map, "TRACEMEMO_EXE_PATH", default=""),
        deepseek_api_key=_get_cfg(file_cfg, env_map, "DEEPSEEK_API_KEY", default=""),
        deepseek_base_url=_get_cfg(
            file_cfg, env_map, "DEEPSEEK_BASE_URL", default="https://api.deepseek.com"
        ).rstrip("/"),
        deepseek_model=_get_cfg(file_cfg, env_map, "DEEPSEEK_MODEL", default="deepseek-chat"),
        amap_api_key=_get_cfg(file_cfg, env_map, "AMAP_API_KEY", default=""),
        filter_city=_get_cfg(file_cfg, env_map, "FILTER_CITY", default=""),
        center_name=_get_cfg(file_cfg, env_map, "CENTER_NAME", "FILTER_CENTER_NAME", default="出发点"),
        center_lng=center_lng,
        center_lat=center_lat,
        metro_station_loc=metro_station_loc,
        min_price=120.0 if min_price is None else min_price,
        bark_key=_parse_bark_key(_get_cfg(file_cfg, env_map, "BARK_KEY", default="")),
        geo_cache_ttl_days=30.0 if geo_cache_ttl_days is None else geo_cache_ttl_days,
        alert_cooldown_hours=6.0 if alert_cooldown_hours is None else alert_cooldown_hours,
        alert_failure_threshold=max(1, alert_failure_threshold),
        env_file=env_path,
    )


def validate_config(cfg: AppConfig) -> list[str]:
    """校验启动所需的核心配置项，返回缺失错误说明列表。"""
    errors: list[str] = []
    if not cfg.target_groups:
        errors.append("未配置目标群聊 ID（请在 .env 中设置 TARGET_GROUP_ID 或 TARGET_ROOM_ID）")
    return errors

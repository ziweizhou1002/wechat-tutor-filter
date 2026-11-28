# -*- coding: utf-8 -*-
"""高德地理编码、地铁/骑行通勤测算及本地 geo_cache.json 缓存管理。"""

import json
import logging
import math
import os
import re
import threading
import time
from typing import Optional

import requests

from .config import AppConfig, GEO_CACHE_FILE, load_env

_RESOLVED_CITY_CACHE: dict[tuple[str, Optional[float], Optional[float]], str] = {}


def haversine_distance(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """计算两经纬度之间的地球表面直线大圆距离（公里）。"""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c


def normalize_address(address: str) -> str:
    """对目标地址进行归一化，降低同址不同写法导致的缓存未命中。"""
    if not address:
        return ""
    s = address.strip().lower()
    s = re.sub(r"[\s\r\n\t，,。\.、：:；;！!？?\-—_()（）【】\[\]]+", "", s)
    return s


class GeoCache:
    """本地地理编码与通勤耗时缓存（默认 30 天 TTL，原子落盘）。"""

    def __init__(self, cache_path: str = GEO_CACHE_FILE, ttl_days: float = 30.0):
        self.cache_path = cache_path
        self.ttl_days = max(0.0, float(ttl_days))
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = {}
        self.load()

    @staticmethod
    def make_key(city: str, address: str, origin_sig: str = "") -> str:
        norm_addr = normalize_address(address)
        return f"{(city or '').strip()}|{origin_sig}|{norm_addr}"

    def load(self) -> None:
        with self._lock:
            if not self.cache_path or not os.path.exists(self.cache_path):
                self._entries = {}
                return
            try:
                with open(self.cache_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                    self._entries = data["entries"]
                elif isinstance(data, dict):
                    self._entries = data
                else:
                    self._entries = {}
            except Exception as e:
                logging.warning(f"读取地理缓存失败，将使用空缓存: {e}")
                self._entries = {}

    def get(
        self,
        city: str,
        address: str,
        origin_sig: str = "",
        now: Optional[float] = None,
    ) -> Optional[dict]:
        key = self.make_key(city, address, origin_sig)
        cur_ts = time.time() if now is None else float(now)
        ttl_sec = self.ttl_days * 86400.0
        with self._lock:
            entry = self._entries.get(key)
            if not isinstance(entry, dict):
                return None
            cached_at = entry.get("cached_at")
            if cached_at is None or (cur_ts - float(cached_at)) > ttl_sec:
                self._entries.pop(key, None)
                return None
            return dict(entry)

    def set(
        self,
        city: str,
        address: str,
        entry: dict,
        origin_sig: str = "",
        now: Optional[float] = None,
    ) -> None:
        key = self.make_key(city, address, origin_sig)
        cur_ts = time.time() if now is None else float(now)
        payload = dict(entry)
        payload.setdefault("city", (city or "").strip())
        payload.setdefault("address", address.strip())
        payload["cached_at"] = cur_ts
        with self._lock:
            self._entries[key] = payload

    def save(self) -> None:
        if not self.cache_path:
            return
        with self._lock:
            parent = os.path.dirname(self.cache_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp_path = f"{self.cache_path}.tmp"
            data = {"version": 1, "ttl_days": self.ttl_days, "entries": self._entries}
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.cache_path)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


def resolve_filter_city(cfg: AppConfig, amap_key: str) -> str:
    """优先使用 FILTER_CITY；未配置时通过高德逆地理编码从出发点坐标自动推断并缓存。"""
    if cfg.filter_city:
        return cfg.filter_city
    cache_key = (amap_key, cfg.center_lng, cfg.center_lat)
    if cache_key in _RESOLVED_CITY_CACHE:
        return _RESOLVED_CITY_CACHE[cache_key]
    if not amap_key or cfg.center_lng is None or cfg.center_lat is None:
        return ""
    try:
        regeo_url = "https://restapi.amap.com/v3/geocode/regeo"
        res = requests.get(
            regeo_url,
            params={"key": amap_key, "location": f"{cfg.center_lng},{cfg.center_lat}"},
            timeout=6,
        ).json()
        comp = res.get("regeocode", {}).get("addressComponent", {})
        city = comp.get("city") or comp.get("province") or ""
        if isinstance(city, list):
            city = comp.get("province") or ""
        resolved = str(city).strip()
    except Exception:
        resolved = ""
    _RESOLVED_CITY_CACHE[cache_key] = resolved
    return resolved


def evaluate_address_with_error(
    address_text: str,
    cfg: AppConfig,
    geo_cache: Optional[GeoCache] = None,
    now: Optional[float] = None,
) -> tuple[str, str, Optional[str]]:
    """
    通勤模型（命中有效本地缓存时跳过高德网络请求）：
    1. 起点为 .env 中配置的出发点坐标（CENTER_LNG, CENTER_LAT）及参考地铁站坐标（METRO_STATION_LOC）。
    2. 路由：地铁优先；仅当骑车直达能在 20 分钟内到达时，才直接骑车（不走地铁）。
    3. 总时间 = 地铁乘车时长（含站内换乘）+ 出地铁后接驳时间。
    4. 接驳时间 = （步行时间 + 骑车时间）/ 2，其中步行按 5km/h、骑车按 15km/h 计算。
    5. 一票否决：总时间大于 60 分钟返回“不符合”。
    6. 线上辅导：无通勤限制，直接返回“符合”。
    """
    if not address_text or not address_text.strip():
        return "待人工确认", "地址为空，待人工确认", None

    addr = address_text.strip()
    if any(k in addr for k in ["线上", "网课", "腾讯会议", "远程", "不用去线下", "微信语音"]):
        return "符合", "线上辅导，无通勤时间限制", None

    amap_key = cfg.amap_api_key
    if not amap_key and cfg.env_file:
        amap_key = load_env(cfg.env_file).get("AMAP_API_KEY", "").strip()
        if amap_key:
            cfg.amap_api_key = amap_key

    if not amap_key:
        return "待人工确认", "未配置高德 API Key，保留人工核验", None

    if cfg.center_lng is None or cfg.center_lat is None:
        return "待人工确认", "未配置出发点坐标（CENTER_LNG/CENTER_LAT），待人工确认", None

    city = resolve_filter_city(cfg, amap_key)
    origin_sig = f"{cfg.center_lng},{cfg.center_lat}|{cfg.metro_station_loc}"

    if geo_cache is not None:
        cached = geo_cache.get(city, addr, origin_sig=origin_sig, now=now)
        if cached and cached.get("status") and cached.get("desc"):
            logging.info(f"命中本地地理缓存，跳过高德请求: {addr} -> {cached['status']}")
            return cached["status"], cached["desc"], None

    direct_dist: Optional[float] = None
    try:
        geo_url = "https://restapi.amap.com/v3/geocode/geo"
        geo_params = {"key": amap_key, "address": addr}
        if city:
            geo_params["city"] = city
        geo_res = requests.get(geo_url, params=geo_params, timeout=6).json()
        if not geo_res.get("geocodes"):
            status, desc = "待人工确认", f"高德地图未检索到具体坐标（{addr}），待人工确认"
            if geo_cache is not None:
                geo_cache.set(
                    city,
                    addr,
                    {"dest_loc": "", "direct_dist_km": None, "commute_min": None, "status": status, "desc": desc},
                    origin_sig=origin_sig,
                    now=now,
                )
                geo_cache.save()
            return status, desc, None

        dest_loc = geo_res["geocodes"][0]["location"]
        dest_lng, dest_lat = map(float, dest_loc.split(","))
        direct_dist = haversine_distance(cfg.center_lng, cfg.center_lat, dest_lng, dest_lat)

        if direct_dist > 25.0:
            status, desc = "不符合", f"直线距离约{direct_dist:.1f}km远超60分钟范围，超时一票否决"
            if geo_cache is not None:
                geo_cache.set(
                    city,
                    addr,
                    {"dest_loc": dest_loc, "direct_dist_km": round(direct_dist, 3), "commute_min": None, "status": status, "desc": desc},
                    origin_sig=origin_sig,
                    now=now,
                )
                geo_cache.save()
            return status, desc, None

        bike_direct_min = (direct_dist * 1.25 / 15.0) * 60.0
        if bike_direct_min <= 20.0:
            status = "符合"
            desc = f"{cfg.center_name}骑车直达约{bike_direct_min:.1f}分钟(距离约{direct_dist:.1f}km <= 20分钟)"
            if geo_cache is not None:
                geo_cache.set(
                    city,
                    addr,
                    {"dest_loc": dest_loc, "direct_dist_km": round(direct_dist, 3), "commute_min": round(bike_direct_min, 1), "status": status, "desc": desc},
                    origin_sig=origin_sig,
                    now=now,
                )
                geo_cache.save()
            return status, desc, None

        if not city:
            return "待人工确认", "未配置 FILTER_CITY，无法调用高德公交路径规划，待人工确认", None

        transit_url = "https://restapi.amap.com/v3/direction/transit/integrated"
        t_params = {
            "key": amap_key,
            "origin": cfg.metro_station_loc or f"{cfg.center_lng},{cfg.center_lat}",
            "destination": dest_loc,
            "city": city,
            "strategy": 0,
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
            return "待人工确认", f"直线距离约{direct_dist:.1f}km，高德未返回有效换乘数据，待人工确认", None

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

            last_seg = t.get("segments", [])[-1]
            egress_m = int(last_seg.get("walking", {}).get("distance", 0))
            if egress_m == 0 and last_stop_loc:
                slng, slat = map(float, last_stop_loc.split(","))
                egress_m = int(haversine_distance(slng, slat, dest_lng, dest_lat) * 1000 * 1.3)

            egress_km = egress_m / 1000.0
            walk_min = (egress_km / 5.0) * 60.0
            bike_min = (egress_km / 15.0) * 60.0
            connect_min = (walk_min + bike_min) / 2.0
            total_commute = metro_min + connect_min

            if total_commute < best_total:
                best_total = total_commute
                best_detail = (
                    f"地铁乘车及换乘约{metro_min}分(至{last_stop_name}) + "
                    f"接驳约{connect_min:.1f}分(距站{egress_km:.1f}km) = 全程约{total_commute:.1f}分钟"
                )

        if best_total <= 60.0:
            status, desc = "符合", f"{best_detail} <= 60分钟"
        else:
            status, desc = "不符合", f"{best_detail} > 60分钟，一票否决排除"

        if geo_cache is not None:
            geo_cache.set(
                city,
                addr,
                {
                    "dest_loc": dest_loc,
                    "direct_dist_km": round(direct_dist, 3),
                    "commute_min": round(best_total, 1),
                    "status": status,
                    "desc": desc,
                },
                origin_sig=origin_sig,
                now=now,
            )
            geo_cache.save()
        return status, desc, None

    except Exception as e:
        logging.warning(f"高德通勤测算异常: {e}")
        if direct_dist is not None and direct_dist > 20.0:
            return "不符合", f"测算异常且直线距离约{direct_dist:.1f}km偏远，一票否决排除", str(e)
        return "待人工确认", f"测算异常({e})，待人工确认", str(e)


def evaluate_address(
    address_text: str,
    cfg: AppConfig,
    geo_cache: Optional[GeoCache] = None,
) -> tuple[str, str]:
    """向后兼容的通勤评估包装函数。"""
    status, desc, _ = evaluate_address_with_error(address_text, cfg, geo_cache=geo_cache)
    return status, desc

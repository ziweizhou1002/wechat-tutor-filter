# -*- coding: utf-8 -*-
"""单元测试：地理编码与通勤耗时缓存命中、过期与持久化。"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from core.amap import GeoCache, evaluate_address_with_error
from core.config import AppConfig


class TestGeoCache(unittest.TestCase):
    def test_cache_persistence_and_ttl_expiry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = os.path.join(tmpdir, "geo_cache.json")
            cache = GeoCache(cache_path=cache_path, ttl_days=30.0)
            cache.set(
                "北京市",
                "海淀区 某小区",
                {"status": "符合", "desc": "地铁约35分钟", "commute_min": 35.0},
                origin_sig="116.39,39.91|116.39,39.91",
                now=1000.0,
            )
            cache.save()

            reloaded = GeoCache(cache_path=cache_path, ttl_days=30.0)
            # 地址归一化匹配（去除空格标点）
            hit = reloaded.get("北京市", "海淀区某小区", origin_sig="116.39,39.91|116.39,39.91", now=1000.0 + 10 * 86400)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["status"], "符合")

            # 超过 30 天 TTL 应失效
            expired = reloaded.get("北京市", "海淀区某小区", origin_sig="116.39,39.91|116.39,39.91", now=1000.0 + 31 * 86400)
            self.assertIsNone(expired)

            # 出发点变更应视为不同键
            other_origin = reloaded.get("北京市", "海淀区某小区", origin_sig="116.50,39.95|116.50,39.95", now=1000.0 + 100)
            self.assertIsNone(other_origin)

    def test_evaluate_address_skips_http_on_cache_hit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = os.path.join(tmpdir, "geo_cache.json")
            cache = GeoCache(cache_path=cache_path, ttl_days=30.0)
            cfg = AppConfig(
                amap_api_key="dummy-amap-key",
                filter_city="北京市",
                center_name="示例校区",
                center_lng=116.397128,
                center_lat=39.916527,
                metro_station_loc="116.397128,39.916527",
                geo_cache_file=cache_path,
            )

            geo_resp = MagicMock()
            geo_resp.json.return_value = {"geocodes": [{"location": "116.410000,39.920000"}]}

            with patch("core.amap.requests.get", return_value=geo_resp) as mock_get:
                status1, desc1, err1 = evaluate_address_with_error("东城区某小区", cfg, geo_cache=cache, now=5000.0)
                self.assertEqual(status1, "符合")
                self.assertIsNone(err1)
                self.assertEqual(mock_get.call_count, 1)

                # 第二次命中缓存，不再触发 requests.get
                status2, desc2, err2 = evaluate_address_with_error("东城区 某小区", cfg, geo_cache=cache, now=5100.0)
                self.assertEqual((status2, desc2, err2), (status1, desc1, None))
                self.assertEqual(mock_get.call_count, 1)


if __name__ == "__main__":
    unittest.main()

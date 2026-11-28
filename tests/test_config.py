# -*- coding: utf-8 -*-
"""单元测试：环境变量新旧键兼容、多群解析与配置校验。"""

import os
import tempfile
import unittest

from core.config import load_config, parse_target_groups, validate_config


class TestConfig(unittest.TestCase):
    def test_parse_multi_groups_with_names_and_fallbacks(self):
        groups = parse_target_groups(
            "11111@chatroom, 22222@chatroom ,33333@chatroom",
            "家教群A, 家教群B",
        )
        self.assertEqual(
            groups,
            [
                ("11111@chatroom", "家教群A"),
                ("22222@chatroom", "家教群B"),
                ("33333@chatroom", "33333@chatroom"),
            ],
        )

    def test_legacy_env_keys_compatibility(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write(
                    "\n".join(
                        [
                            "TARGET_ROOM_ID=999888777@chatroom",
                            "TARGET_ROOM_NAME=旧版示例群",
                            "FILTER_CENTER_NAME=旧版校区",
                            "FILTER_CENTER_LNG=116.401",
                            "FILTER_CENTER_LAT=39.902",
                            "FILTER_MIN_HOURLY_PRICE=130",
                            "BARK_KEY=https://api.day.app/demoBarkKey123/",
                        ]
                    )
                )
            cfg = load_config(env_path=env_path, environ={})
            self.assertEqual(cfg.target_groups, [("999888777@chatroom", "旧版示例群")])
            self.assertEqual(cfg.center_name, "旧版校区")
            self.assertAlmostEqual(cfg.center_lng, 116.401)
            self.assertAlmostEqual(cfg.center_lat, 39.902)
            self.assertEqual(cfg.metro_station_loc, "116.401,39.902")
            self.assertEqual(cfg.min_price, 130.0)
            self.assertEqual(cfg.bark_key, "demoBarkKey123")
            self.assertEqual(cfg.geo_cache_ttl_days, 30.0)
            self.assertEqual(cfg.alert_cooldown_hours, 6.0)

    def test_new_env_keys_and_validation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write(
                    "\n".join(
                        [
                            "TARGET_GROUP_ID=10001@chatroom,10002@chatroom",
                            "TARGET_GROUP_NAME=示例群1,示例群2",
                            "GEO_CACHE_TTL_DAYS=15",
                            "ALERT_COOLDOWN_HOURS=12",
                        ]
                    )
                )
            cfg = load_config(env_path=env_path, environ={})
            self.assertEqual(len(cfg.target_groups), 2)
            self.assertEqual(cfg.geo_cache_ttl_days, 15.0)
            self.assertEqual(cfg.alert_cooldown_hours, 12.0)
            self.assertEqual(validate_config(cfg), [])

            empty_cfg = load_config(env_path=os.path.join(tmpdir, "missing.env"), environ={})
            self.assertTrue(len(validate_config(empty_cfg)) > 0)


if __name__ == "__main__":
    unittest.main()

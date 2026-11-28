# -*- coding: utf-8 -*-
"""单元测试：结单正则提取、跨群 MD5 去重、本地初筛与跨群过滤管道。"""

import os
import tempfile
import unittest

import filter_tutor
from core.amap import GeoCache
from core.config import AppConfig
from core.llm import extract_closed_orders, get_content_fingerprint, local_quick_filter


class TestDedupAndRules(unittest.TestCase):
    def test_extract_closed_orders(self):
        msg = "102767号家教结束，102801号停止对接，谢谢各位老师！"
        self.assertEqual(extract_closed_orders(msg), ["102767", "102801"])
        self.assertEqual(extract_closed_orders("今天有物理家教单吗"), [])

    def test_cross_group_content_fingerprint(self):
        a = "【108866号家教】海淀区某小区，高一物理，150元/小时！"
        b = "108866号家教： 海淀区某小区 高一物理 150元/小时"
        self.assertEqual(get_content_fingerprint(a), get_content_fingerprint(b))

    def test_local_quick_filter(self):
        ok_spam, _ = local_quick_filter("拉人结算红包，每人限拉3个，高一物理150元/小时", min_price=120)
        self.assertFalse(ok_spam)

        ok_low_price, _ = local_quick_filter("108867号家教，高一物理辅导，90元/小时，周末上课", min_price=120)
        self.assertFalse(ok_low_price)

        ok_two_hour_total, _ = local_quick_filter("108868号家教，高一物理辅导，300元每次两小时，周末", min_price=120)
        self.assertTrue(ok_two_hour_total)

        ok_math, _ = local_quick_filter("108869号家教，高一数学辅导，160元/小时，周末", min_price=120)
        self.assertFalse(ok_math)

    def test_cross_group_dedup_and_closed_order_in_run_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, "state.json")
            cache_path = os.path.join(tmpdir, "geo_cache.json")
            result_path = os.path.join(tmpdir, "result.txt")
            cfg = AppConfig(
                target_groups=[("g1@chatroom", "测试群A"), ("g2@chatroom", "测试群B")],
                state_file=state_path,
                geo_cache_file=cache_path,
                result_file=result_path,
                min_price=120.0,
            )
            llm_calls = []

            def fake_eval_addr(addr, c, cache):
                return "符合", "地铁约30分钟 <= 60分钟", None

            def fake_llm(content, status, desc, c):
                llm_calls.append(content)
                return (
                    {
                        "match": True,
                        "grade_subject": "高一物理",
                        "price": "150元/小时",
                        "time": "周六上午",
                        "location": "海淀区某小区",
                        "summary": "高一物理 150/h",
                        "reason": "符合",
                    },
                    None,
                )

            sample_order_a = "108866号家教：海淀区某小区，高一物理辅导，150元/小时，周六上午，要求重点大学老师，男女不限。"
            sample_order_closed = "108899号家教：海淀区某小区，高一英语辅导，150元/小时，周六下午，男女不限。"
            candidates = [
                {"id": 1, "group_id": "g1@chatroom", "source_group": "测试群A", "datetime": "2026-11-29 10:00", "content": sample_order_a},
                {"id": 2, "group_id": "g2@chatroom", "source_group": "测试群B", "datetime": "2026-11-29 10:01", "content": sample_order_a},
                {"id": 3, "group_id": "g1@chatroom", "source_group": "测试群A", "datetime": "2026-11-29 10:02", "content": sample_order_closed},
                {"id": 4, "group_id": "g2@chatroom", "source_group": "测试群B", "datetime": "2026-11-29 10:03", "content": "108899号家教结束"},
            ]

            hits = filter_tutor.run_filter(
                candidate_msgs=candidates,
                cfg=cfg,
                geo_cache=GeoCache(cache_path),
                state_file=state_path,
                result_file=result_path,
                ask_llm_fn=fake_llm,
                eval_addr_fn=fake_eval_addr,
            )
            # 108866 在两个群各出现一次，但只应命中并调用一次 LLM；108899 因群 B 已结单被拦截
            self.assertEqual(len(hits), 1)
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(hits[0][7], "测试群A")


if __name__ == "__main__":
    unittest.main()

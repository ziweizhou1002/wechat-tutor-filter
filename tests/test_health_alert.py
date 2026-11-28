# -*- coding: utf-8 -*-
"""单元测试：连续异常告警阈值、6 小时冷却去重与恢复清零。"""

import unittest

from core.notifier import ensure_health_state, record_component_failure, record_component_success


class TestHealthAlert(unittest.TestCase):
    def test_threshold_cooldown_and_recovery(self):
        state = {}
        ensure_health_state(state)
        sent_alerts = []

        def fake_send(title, body, bark_key, group="家教", level=""):
            sent_alerts.append((title, body, bark_key, group, level))
            return True

        # 第 1、2 次失败不触发告警
        self.assertFalse(record_component_failure(state, "tracememo", "conn refused", bark_key="k1", threshold=3, cooldown_hours=6.0, now=1000.0, send_fn=fake_send))
        self.assertFalse(record_component_failure(state, "tracememo", "conn refused", bark_key="k1", threshold=3, cooldown_hours=6.0, now=1300.0, send_fn=fake_send))
        self.assertEqual(len(sent_alerts), 0)

        # 第 3 次达到阈值，触发高优先级告警
        self.assertTrue(record_component_failure(state, "tracememo", "conn refused", bark_key="k1", threshold=3, cooldown_hours=6.0, now=1600.0, send_fn=fake_send))
        self.assertEqual(len(sent_alerts), 1)
        self.assertEqual(sent_alerts[0][3], "系统告警")
        self.assertEqual(sent_alerts[0][4], "timeSensitive")

        # 冷却期内（+2 小时）第 4 次失败不重复刷屏
        self.assertFalse(record_component_failure(state, "tracememo", "conn refused", bark_key="k1", threshold=3, cooldown_hours=6.0, now=1600.0 + 2 * 3600, send_fn=fake_send))
        self.assertEqual(len(sent_alerts), 1)

        # 超过 6 小时冷却期后再次触发告警
        self.assertTrue(record_component_failure(state, "tracememo", "conn refused", bark_key="k1", threshold=3, cooldown_hours=6.0, now=1600.0 + 6.1 * 3600, send_fn=fake_send))
        self.assertEqual(len(sent_alerts), 2)

        # 恢复成功后清零连续失败计数
        record_component_success(state, "tracememo")
        self.assertEqual(state["health"]["component_failures"]["tracememo"], 0)
        self.assertEqual(state["health"]["consecutive_failures"], 0)
        self.assertEqual(state["health"]["last_error"], "")


if __name__ == "__main__":
    unittest.main()

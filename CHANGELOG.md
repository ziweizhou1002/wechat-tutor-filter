# Changelog

All notable changes to this project will be documented in this file.

## [v1.1.0] - 2026-11-29

### Added
- **模块化包重构**：将原单文件脚本拆分为 `core/` 包（`config.py`、`tracememo.py`、`amap.py`、`llm.py`、`notifier.py`），保留根目录 `filter_tutor.py` 作为向后兼容的 CLI 与调度入口。
- **本地地理与通勤耗时缓存（`geo_cache.json`）**：以 `城市 + 出发点签名 + 归一化地址` 为键缓存高德地理编码与地铁通勤结果，默认有效期 `30` 天（`GEO_CACHE_TTL_DAYS`），命中有效缓存直接跳过网络请求。
- **多群并发监听与跨群联合去重**：`TARGET_GROUP_ID` / `TARGET_GROUP_NAME`（兼容旧键 `TARGET_ROOM_ID` / `TARGET_ROOM_NAME`）支持英文逗号分隔多个群聊；并发拉取多群消息并共享管理员结单池与单号/内容 MD5 去重池，在通知与清单中标注来源群名。
- **连续异常告警与健康检查**：在 `state.json` 中记录 `tracememo` / `amap` / `deepseek` 连续失败次数，连续失败达到 `3` 次时通过 Bark 发送 `timeSensitive` 高优先级系统告警，并内置 `6` 小时冷却防刷屏（`ALERT_COOLDOWN_HOURS`）。
- **离线单元测试与 CI**：新增基于标准库 `unittest` 的 `tests/` 测试套件及 `.github/workflows/test.yml` 自动测试流水线。

### Changed
- 更新 `.gitignore` 排除 `geo_cache.json`。
- 更新 `.env.example` 与 `README.md` 配置说明及目录结构。

## [v1.0.0] - 2026-11-29

### Added
- 初始开源版本：基于 TraceMemo 本地只读接口（DPAPI + AES-GCM 自动提取 Token）、高德地图地铁+接驳通勤测算、DeepSeek JSON 结构化复核、桌面清单写入、Windows Toast 与 Bark 推送，以及 Windows 计划任务自动注册脚本。

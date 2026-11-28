<div align="center">

# WeChat Tutor Filter

**基于本地只读接口、高德通勤测算与大模型的微信群智能筛选与 Bark 推送守护工具**

[![Version](https://img.shields.io/badge/Version-v1.1.0-2563EB)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4?logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![LLM](https://img.shields.io/badge/LLM-DeepSeek%20API-4D6BFE)](https://platform.deepseek.com/)
[![Map](https://img.shields.io/badge/Map-高德%20Web%20API-00B578)](https://lbs.amap.com/)
[![License](https://img.shields.io/badge/License-MIT-F59E0B)](LICENSE)

</div>

> [!IMPORTANT]
> **严格本地只读 · 零封号风险**：本工具仅通过 TraceMemo 本地 Reader 接口读取指定群聊的离线消息缓存，**绝不向任何微信群或联系人发送任何消息**，也不模拟鼠标键盘操作微信客户端，可放心长期后台运行。

> [!TIP]
> **不止于家教群**：整套「本地只读拉取 → 规则初筛与跨群去重 → 通勤评估 → LLM JSON 复核 → 桌面归档 + 手机推送」管道高度解耦。只需调整 `core/llm.py` 中的过滤关键词与 Prompt，即可一键复用于**租房群降噪、二手闲置监控、校招/实习内推群筛选**等高频信息场景。

---

## 核心特性

- **安全自动鉴权**：支持通过 Windows `DPAPI` + `AES-GCM` 自动从本地 TraceMemo 安全存储中解密提取 API Token，也支持在 `.env` 中手动指定。
- **多群并发监听与跨群联合去重**：支持在 `.env` 中以英文逗号配置多个目标微信群，后台并发拉取并共享管理员结单池与单号/内容 MD5 指纹去重池，同一转发单只审核并推送一次，同时标注来源群名。
- **高德通勤一票否决与本地缓存**：集成高德地理编码与公交路径规划测算「骑行直达」或「地铁乘车 + 末端接驳时间」，超出 60 分钟直接淘汰；结果持久化至本地 `geo_cache.json`（默认 30 天 TTL），命中有效缓存直接跳过高德请求。
- **两遍扫描与结单自动清理**：自动识别管理员发布的「结束 / 停止对接」通知，既跳过已结束的新消息，也会回溯清理桌面清单中已过期或超时的旧条目。
- **结构化 AI 复核**：调用 DeepSeek `json_object` 模式精确校验科目、年级、时薪与授课时段，自动提炼核心速览并标注口语等特殊要求。
- **连续异常告警与健康检查**：在 `state.json` 中追踪核心组件连续失败次数，连续失败达到 3 次自动触发高优先级 Bark 系统告警，并内置 6 小时冷却周期防止刷屏。
- **静默后台守护**：内置 Windows 单实例互斥锁（`CreateMutexW`），支持 `--daemon` 常驻轮询与 Windows 计划任务每 5 分钟静默触发。

---

## 系统工作流架构

```mermaid
flowchart TD
    A["Windows 计划任务或后台守护进程"] --> B["检查并保活 TraceMemo 本地 Reader"]
    B --> C["DPAPI 与 AES-GCM 解密本地 Token"]
    C --> D["并发只读拉取多个目标群聊消息 GET chatlog"]
    D -->|"连续失败 3 次"| M["发送高优先级 Bark 异常告警 6 小时冷却"]
    D --> E["阶段一 跨群扫描管理员结单消息并更新关闭列表"]
    E --> F["阶段二 本地初筛 广告 科目 年级 时薪"]
    F --> G["跨群单号与 MD5 指纹去重 并校验性别与口语规则"]
    G --> H{"本地 geo_cache 或高德测算 是否在 60 分钟内"}
    H -->|"超时或超距"| Z["直接拦截跳过"]
    H -->|"合规或线上"| I["DeepSeek 结构化 JSON 语义复核"]
    I -->|"匹配通过"| J["写入桌面清单并标注来源群 触发 Toast 与 Bark"]
    I -->|"不符合条件"| Z
    J --> K["清理桌面已结单或超时条目 并保存 state.json"]
```

---

## 效果预览（脱敏模拟样例）

以下均为完全虚构的示例数据，用于展示命中筛选后的双端提醒效果：

### 1. 手机 Bark 推送通知样例

```text
标题：【家教·⚡物理】高一物理同步辅导 (示例家教群A)
分组：家教
正文：
来源：示例家教群A
单号：108866
科目：高一物理
时薪：150元/小时（每次2小时，300元/次）
时间：每周六上午 9:00-11:00
地点：北京市海淀区某小区
通勤：地铁乘车及换乘约24分(至某地铁站) + 接驳约11.0分(距站1.4km) = 全程约35.0分钟 <= 60分钟
要求：男女不限，重点理工科院校在校生，有高中物理辅导经验优先
```

### 2. 桌面待处理清单片段样例（默认写入桌面 `家教筛选结果.txt`）

```text
=================================================================
【来源群聊】：示例家教群A
【科目分类】：⚡ 【物理核心单】（正常推送 + 弹窗提醒 + Bark推送）
【发现时间】：2026-11-28 19:30:12
【消息时间】：2026-11-28 19:28:05（单号：108866）
【审核状态】：已通过 高德测距 + DeepSeek 智能语义 双重严审
【核心速览】：【⚡物理】海淀区某小区高一物理周末班，150元/小时，地铁全程约35分钟
【年级科目】：高一物理
【课酬报价】：150元/小时
【辅导时间】：每周六上午 9:00-11:00
【上课地址】：北京市海淀区某小区
【通勤测算】：符合（地铁乘车及换乘约24分 + 接驳约11.0分 = 全程约35.0分钟 <= 60分钟）
【审核原因】：科目为物理、年级为高一、时薪150元达标、时间在周末、通勤35分钟符合要求。
----------------- 原始群消息 -----------------
108866号家教：海淀区某小区附近，高一物理辅导，周六上午两小时，150/小时，要求重点大学理科学员，男女不限，有经验优先。
=================================================================
```

---

## 目录结构

```text
wechat-tutor-filter/
├── filter_tutor.py             # 主调度与 CLI 入口（支持无参、--manual、--daemon，兼容旧入口）
├── core/                       # 核心业务包（v1.1.0 模块化拆分）
│   ├── __init__.py             # 包版本声明
│   ├── config.py               # 环境变量加载、新旧变量名兼容、多群解析与校验
│   ├── tracememo.py            # Windows DPAPI + AES-GCM 鉴权与并发群消息拉取
│   ├── amap.py                 # 地理编码、地铁通勤测算与本地 geo_cache.json 缓存管理
│   ├── llm.py                  # 本地初筛规则、跨群指纹去重与 DeepSeek JSON 复核
│   └── notifier.py             # 桌面清单生成、Toast/Bark 推送及连续异常冷却告警
├── tests/                      # 基于标准库 unittest 的离线单元测试套件
│   ├── test_config.py
│   ├── test_dedup_and_rules.py
│   ├── test_geo_cache.py
│   └── test_health_alert.py
├── .github/workflows/test.yml  # GitHub Actions 自动化单元测试工作流
├── .env.example                # 环境变量配置模板（含多群、缓存 TTL 与告警冷却配置）
├── requirements.txt            # Python 第三方依赖声明（requests, cryptography）
├── setup_task.bat              # 一键生成 task.xml 并注册 Windows 每 5 分钟计划任务
├── task.xml.example            # Windows 计划任务 XML 脱敏模板
├── register_task_elevated.vbs  # 提权运行 setup_task.bat 的辅助脚本
├── start_daemon.vbs            # 无黑框后台常驻启动脚本（--daemon 模式）
├── launch_tracememo.vbs        # 按 .env 中的 TRACEMEMO_EXE_PATH 启动 TraceMemo
├── CHANGELOG.md                # 版本变更日志
├── LICENSE                     # MIT 开源协议
├── README.md                   # 项目说明文档
│
│  # 以下为本地运行后生成且已被 .gitignore 严格排除的隐私/缓存/状态文件：
├── .env                        # [Ignored] 真实 API Key、目标群号与个人坐标配置
├── state.json                  # [Ignored] 运行状态（多群游标、去重指纹、已关闭单号、健康状态）
├── geo_cache.json              # [Ignored] 本地地理编码与通勤耗时缓存（默认 30 天 TTL）
├── task.xml                    # [Ignored] 由 setup_task.bat 动态生成的本机计划任务配置
└── tutor_filter.log            # [Ignored] 运行日志
```

---

## 通用化扩展指南

如果需要将该工具迁移到其他微信群信息流降噪场景，只需修改 [`core/llm.py`](core/llm.py) 中的两处函数即可：

1. **前置规则初筛 `local_quick_filter()`**：替换关键词白名单/黑名单（如把科目/年级过滤改为租房预算、户型、区域或岗位关键词），先用零成本正则过滤掉大部分无关消息。
2. **大模型复核 `ask_deepseek_filter()`**：修改 `system_prompt` 中的判断标准与返回的 JSON 字段含义（例如提取 `rent_price`、`subway_station`、`company_role` 等）。

---

## 快速开始

### 1. 环境准备

- **操作系统**：Windows 10 / 11
- **Python**：3.10 及以上（推荐 3.11）
- **本地数据源**：已安装并开启 [TraceMemo](https://github.com/lc044/WeChatMsg)（提供本地只读 API，默认端口 `6131`）
- **外部 API**：[DeepSeek API Key](https://platform.deepseek.com/) 与 [高德开放平台 Web 服务 Key](https://lbs.amap.com/)（Bark Key 为可选）

### 2. 安装依赖

```powershell
pip install -r requirements.txt
```

### 3. 配置环境变量

复制模板并填入你自己的真实配置：

```powershell
copy .env.example .env
```

| 配置项 | 必填 | 说明 | 示例值 |
| :--- | :---: | :--- | :--- |
| `TARGET_GROUP_ID` | 是 | 目标微信群聊 ID，支持英文逗号分隔多个群（兼容 `TARGET_ROOM_ID`） | `12345678900@chatroom,23456789011@chatroom` |
| `TARGET_GROUP_NAME` | 否 | 群名称列表，按位置与群 ID 对应（兼容 `TARGET_ROOM_NAME`） | `示例家教群A,示例家教群B` |
| `TRACEMEMO_API_URL` | 否 | TraceMemo 本地 Reader 接口地址 | `http://127.0.0.1:6131/api/v1` |
| `TRACEMEMO_API_TOKEN` | 否 | API Token；留空时自动从本地 DPAPI 存储解密 | ` ` |
| `TRACEMEMO_EXE_PATH` | 否 | TraceMemo 可执行文件路径，用于掉线自动拉起 | `C:\Path\To\TraceMemo\TraceMemo.exe` |
| `DEEPSEEK_API_KEY` | 是 | DeepSeek API Key | `sk-your-deepseek-api-key` |
| `DEEPSEEK_BASE_URL` | 否 | DeepSeek 接口地址 | `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | 否 | 审核使用的模型名称 | `deepseek-chat` |
| `AMAP_API_KEY` | 推荐 | 高德 Web 服务 Key（留空则跳过自动测距） | `your-amap-web-service-key` |
| `FILTER_CITY` | 推荐 | 高德地理编码与公交规划限定城市 | `北京市` |
| `CENTER_NAME` | 否 | 出发地名称，用于日志与提醒展示 | `示例大学XX校区` |
| `CENTER_LNG` / `CENTER_LAT` | 推荐 | 出发地经纬度 | `116.397128` / `39.916527` |
| `METRO_STATION_LOC` | 否 | 参考地铁站坐标（`经度,纬度`），留空回退出发点 | `116.397128,39.916527` |
| `FILTER_MIN_HOURLY_PRICE` | 否 | 最低时薪门槛（元/小时） | `120` |
| `GEO_CACHE_TTL_DAYS` | 否 | 本地地理与通勤耗时缓存有效期（天），默认 `30` | `30` |
| `ALERT_COOLDOWN_HOURS` | 否 | 连续失败 3 次触发异常告警后的冷却时间（小时），默认 `6` | `6` |
| `BARK_KEY` | 否 | iOS/Android Bark App 推送 Key | `your-bark-device-key` |

### 4. 运行与测试

- **运行离线单元测试**：
  ```powershell
  python -m unittest discover -s tests -v
  ```
- **单次增量检查**：
  ```powershell
  python filter_tutor.py
  ```
- **手动测试最近 30 条消息**：
  ```powershell
  python filter_tutor.py --manual
  ```
- **常驻守护轮询（每 5 分钟一次）**：
  ```powershell
  python filter_tutor.py --daemon
  # 或直接双击无黑框后台运行
  start_daemon.vbs
  ```
- **注册 Windows 计划任务（推荐）**：
  双击运行 `setup_task.bat`（若需管理员权限可运行 `register_task_elevated.vbs`）。脚本会自动识别当前目录与 `pythonw.exe` 路径，基于 `task.xml.example` 生成本机 `task.xml` 并注册每 5 分钟执行一次的 `WeChatTutorFilter` 定时任务。

---

## 免责声明

本项目仅供个人效率提升与本地离线数据整理学习使用。使用者应严格遵守相关软件使用条款、当地法律法规及个人隐私保护规范，切勿将本工具用于任何未经授权的数据采集、群发骚扰或商业用途。因使用本项目产生的任何风险由使用者自行承担。

## 开源协议

基于 [MIT License](LICENSE) 开源。

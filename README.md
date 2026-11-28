# WeChat Tutor Filter · 微信群智能筛选与 Bark 推送守护工具

基于 **TraceMemo 本地只读接口 + 高德地图通勤测算 + DeepSeek 语义审核 + Windows 原生弹窗 / Bark 手机推送** 的微信群消息自动化降噪工具。

> **严格只读声明**：本工具仅通过 TraceMemo 本地 Reader 接口读取指定群聊的历史消息缓存，**绝不向任何微信群或联系人发送任何消息**，不模拟鼠标键盘操作微信客户端，无封号风险。

---

## 核心特性

- **安全自动鉴权**：支持通过 Windows `DPAPI` + `AES-GCM` 自动从本地 TraceMemo 安全存储中解密读取 API Token，也可在 `.env` 中手动指定。
- **高精度通勤一票否决**：集成高德地图地理编码与公交/地铁综合路径规划，自动计算「骑行直达」或「地铁乘车 + 末端步行/骑行平均接驳时间」，超出 60 分钟的单子在调用大模型前直接淘汰，节省 Token 费用。
- **两遍扫描与已关闭单号自动清理**：自动识别群内管理员发布的「结束 / 停止对接」通知，不仅跳过已关闭新单，还会回溯清理桌面结果文件中已过期的旧单。
- **多维度严格去重**：结合消息 ID 游标、订单编号集合与标点归一化的内容 MD5 指纹，确保同一单号或转发重复单不重复打扰。
- **结构化 AI 复核**：通过 DeepSeek `json_object` 模式校验科目、年级、时薪、授课时间，自动提取关键字段并生成核心速览。
- **双端即时提醒**：命中后自动追加写入桌面文本清单，同时触发 **Windows 原生 Toast 弹窗** 与 **iOS/Android Bark 手机推送**。
- **静默后台守护**：内置 Windows 单实例互斥锁（`CreateMutexW`），支持 `--daemon` 常驻模式与 Windows 任务计划每 5 分钟静默轮询。

---

## 系统工作流架构

```mermaid
flowchart TD
    A["Windows 计划任务 / 后台守护进程"] --> B["确保 TraceMemo 本地 Reader 运行"]
    B --> C["DPAPI + AES-GCM 解密本地 Token"]
    C --> D["只读拉取目标群聊消息 GET /api/v1/chatlog"]
    D --> E["阶段 1：扫描管理员结单消息，更新 closed_orders"]
    E --> F["阶段 2：本地高速初筛（广告/科目/年级/时薪）"]
    F --> G["单号 & 内容 MD5 指纹去重 + 性别/口语规则解析"]
    G --> H{"高德通勤测算 <= 60 min?"}
    H -- "否（超距/超时）" --> Z["直接拦截跳过"]
    H -- "是 / 线上 / 待确认" --> I["DeepSeek 结构化 JSON 语义复核"]
    I -- "match = true" --> J["写入桌面清单 + Windows Toast + Bark 手机推送"]
    J --> K["清理桌面已结单/超时条目 & 持久化 state.json"]
```

---

## 通用化扩展（不止于家教群）

虽然默认规则针对高校兼职家教场景编写，但整套 **「本地只读拉取 → 正则初筛与去重 → 地理通勤评估 → LLM JSON 审核 → 桌面归档与 Bark 推送」** 管道高度通用。只需修改 `filter_tutor.py` 中的 `local_quick_filter()` 与 `ask_deepseek_filter()` 提示词，即可快速复用至：

- **租房群降噪**：按目标地铁站通勤时间筛选个人直租房源，过滤中介广告；
- **二手闲置群监控**：按品类、价格区间与自提距离监控毕业甩卖/数码出物信息；
- **实习 / 校招内推群筛选**：按岗位关键词、城市与截止状态自动归档有效内推码。

---

## 快速开始

### 1. 环境准备

- Windows 10 / 11
- Python 3.10 及以上（推荐 3.11）
- 本地已安装并可运行 [TraceMemo](https://github.com/lc044/WeChatMsg)（提供本地只读 API，默认端口 `6131`）
- DeepSeek API Key 与高德地图 Web 服务 API Key（Bark Key 为可选）

### 2. 安装依赖

```powershell
pip install -r requirements.txt
```

### 3. 配置环境变量

将 `.env.example` 复制为 `.env`，并按实际需求填写配置：

```powershell
copy .env.example .env
```

| 配置项 | 必填 | 说明 | 示例值 |
| :--- | :---: | :--- | :--- |
| `TARGET_GROUP_ID` | 是 | 目标微信群聊 ID（兼容 `TARGET_ROOM_ID`） | `12345678900@chatroom` |
| `TARGET_GROUP_NAME` | 否 | 群名称，仅用于日志展示（兼容 `TARGET_ROOM_NAME`） | `示例家教群` |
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
| `BARK_KEY` | 否 | iOS/Android Bark App 推送 Key | `your-bark-device-key` |

### 4. 运行方式

- **单次运行（增量检查）**：
  ```powershell
  python filter_tutor.py
  ```
- **手动测试最近 30 条消息**：
  ```powershell
  python filter_tutor.py --manual
  ```
- **前台/后台常驻守护（每 5 分钟轮询）**：
  ```powershell
  python filter_tutor.py --daemon
  # 或双击无黑框后台启动
  start_daemon.vbs
  ```
- **注册 Windows 计划任务（推荐，开机/定时自动运行）**：
  直接运行 `setup_task.bat`（如需提权可双击 `register_task_elevated.vbs`）。脚本会自动定位本机 `pythonw.exe` 与当前目录，基于 `task.xml.example` 生成本机 `task.xml` 并注册每 5 分钟执行一次的 `WeChatTutorFilter` 任务。

---

## 免责声明

本项目仅供个人效率提升与本地离线数据整理学习使用。使用者应严格遵守相关即时通讯软件的使用条款、当地法律法规及个人隐私保护规范，切勿将本工具用于任何未经授权的数据采集、群发骚扰或商业用途。因使用本项目产生的任何风险由使用者自行承担。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

# iKuaiMonitor

[![GitHub](https://img.shields.io/badge/GitHub-Evileyespoi/iKuaiMonitor-blue?style=flat-square)](https://github.com/Evileyespoi/iKuaiMonitor)
[![Python](https://img.shields.io/badge/Python-3.x-standard%20library%20only-green?style=flat-square)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Alpine%20%2F%20Debian%20%2F%20Ubuntu%20%2F%20CentOS-orange?style=flat-square)](https://www.alpinelinux.org/)
[![Init](https://img.shields.io/badge/Init-OpenRC%20%2F%20systemd-blue?style=flat-square)]()

**爱快（iKuai）终端流量监控 + Telegram 通知。**

每 5 秒从爱快读取被监控 IP 的实时上下行速率与累计流量；上行超速发送带宽告警，
仅当上一个整点小时内发生过告警才在整点发送流量折线图（如 9 点告警 → 10 点发图），
每天早晚各发一次流量监控报告。
支持多设备同时监控，全部数据来自爱快 `monitor_lanip` 接口，**不读取本机网卡计数**。

- **零第三方依赖**：纯 Python 标准库，含手写 PNG 编码器（不装 matplotlib / Pillow）
- **版本**：1.8.0（模块化重构，脚本 / 数据 / 日志 三段分离）
- **部署形态**：Alpine（OpenRC）/ Debian / Ubuntu / CentOS 等（systemd）均可常驻运行
- **配置文件**：`/etc/iKuaiMonitor/config.ini`；支持**配置热加载**（改完即生效，无需重启）
- **测试覆盖**：`selftest.py` 118 项断言 + `regress.py` 118 项回归断言，全绿

---

> [!WARNING]
> **凭据安全**
>
> 程序需要爱快路由器账号密码与 Telegram Bot Token。
>
> - `config.ini` 已由 `.gitignore` 排除，**永远不要**提交到 Git 或粘贴到公开 Issue / 聊天中；权限应为 `600`。
> - 建议在爱快上创建**只读账号**：程序只调用 `action=show` 读接口，只读账号即可运行，泄露也无法改路由器设置。
> - Token 一旦泄露，到 @BotFather 执行 `/revoke` 吊销并重签。
> - 若曾在公开场合粘贴过密码或 Token，请立即轮换（改爱快密码 + 重签 Bot Token + 改用 SSH 密钥登录）。

---

## 目录

1. [核心特性](#1-核心特性)
2. [数据口径](#2-数据口径)
3. [快速部署](#3-快速部署)
   - [3.1 获取与安装文件](#31-获取与安装文件)
   - [3.2 编辑配置](#32-编辑配置)
   - [3.3 获取 Telegram chat_id](#33-获取-telegram-chat_id)
   - [3.4 分步验证](#34-分步验证)
   - [3.5 安装为常驻服务](#35-安装为常驻服务)
     - [Alpine（OpenRC）](#alpineopenrc)
     - [通用 Linux（systemd）](#通用-linuxsystemd)
4. [配置参数速查](#4-配置参数速查)
5. [三种通知模板](#5-三种通知模板)
6. [多设备监控](#6-多设备监控)
7. [目录结构与日志](#7-目录结构与日志)
8. [命令行工具](#8-命令行工具)
9. [故障排查](#9-故障排查)
10. [测试与开发](#10-测试与开发)
11. [资源占用](#11-资源占用)

---

## 1. 核心特性

| 能力 | 说明 |
|---|---|
| 数据源 | 仅爱快 `monitor_lanip`，一次调用取回全部终端；多 IP 监控零额外请求 |
| 采集 | 每 5 秒一次，速率与爱快面板同口径（B/s） |
| 带宽告警 | 上下行阈值独立，`0` 表示不监控该方向；60 秒滑动窗口内超阈达 3 次即触发，冷却期可配 |
| 流量折线图 | 每小时整点；**仅当上一个整点小时内发生过告警才发送**（9 点告警 → 10 点发图），避免刷屏 |
| 流量监控报告 | 每日定时（默认 08:00 / 20:00），含各设备状态、告警明细与全部设备合计 |
| 图表 | 内置 PNG 编码器，默认 1600×900；放大尺寸时图内文字等比放大；阈值虚线 + 双峰值时刻 |
| 日志 | 按用途分目录、按天轮转、保留 7 天且总大小 ≤ 100 MB，只删归档不动活动文件 |
| 容错 | 会话失效自动重登、脏数据安全转换、Telegram 失败指数退避、环境代理污染隔离 |
| 安全 | 配置文件不入库、密码可交互式写入、支持 `IKUAI_PASSWORD` 环境变量注入 |

---

## 2. 数据口径

所有数值都取自爱快，与爱快管理面板保持一致：

| 通知中的字段 | 数据来源 | 单位 / 含义 |
|---|---|---|
| 实时上行速率 / 下行速率 / 当前速率 | `upload` / `download` | 爱快实时速率，B/s，展示为 `KB/s (Mbps)` |
| 实时上下行速率（告警） | 同上 | 当前瞬时速率，展示为 `↑X KB/s ↓Y KB/s` |
| 本小时实时速率累计（报告合计） | 各设备 `upload` / `download` 之和 | 当前瞬时速率之和，KB/s |
| 累计上行 / 累计下行 / 设备累计上下行 | `total_up` / `total_down` | 爱快累计计数器原值，展示为 `B / KB / MB / GB / TB` |
| 当前连接数 | `connect_num` | — |
| 在线时长 | `timestamp`（回退 `uptime`） | `N天N时N分` |

**本小时累计流量**由爱快累计计数器差分得到（`Δtotal`），用于记录这一小时实际走了多少流量；
若爱快计数器清零（变小），本轮增量记 `0` 并写 `ik_counter_reset` 事件，不会算出负数。

> **实测提示**：爱快对少量容器 / 虚拟机内终端可能无法按 IP 归集流量（面板本身也显示 0）。
> 若某 IP 在爱快面板上速率与累计都是 0，请先确认爱快端统计是否正常，程序不做本机网卡统计。

---

## 3. 快速部署

支持 **Alpine（OpenRC）** 与 **Debian / Ubuntu / CentOS 等通用 Linux（systemd）** 两套方案，
核心逻辑完全一致，仅「开机自启」这一步的服务管理方式不同。

### 3.1 获取与安装文件

**方式 A：git clone（推荐，便于后续升级）**

```bash
apk add --no-cache python3 git      # Alpine
# apt-get install -y python3 git    # Debian/Ubuntu
# yum install -y python3 git        # CentOS/RHEL

mkdir -p /etc/iKuaiMonitor
git clone https://github.com/Evileyespoi/iKuaiMonitor.git /etc/iKuaiMonitor
```

> 若仓库为私有，`git clone` 时需提供有权限的账号凭据。

**方式 B：手动上传**

把本仓库全部内容（含 `src/` 子目录）放到 `/etc/iKuaiMonitor/` 即可，需包含：
`iKuaiMonitor.py`、`chatid.py`、`selftest.py`、`regress.py`、`install.sh`、
`iKuaiMonitor.initd`、`iKuaiMonitor.service`、`config.ini.example`、`src/`。

### 3.2 编辑配置

```bash
cd /etc/iKuaiMonitor
cp config.ini.example config.ini
chmod 600 config.ini
vi config.ini
```

最少需要填写：

```ini
[ikuai]
host = 192.168.1.1
username = your_readonly_user
password = YOUR_PASSWORD

[telegram]
token = YOUR_BOT_TOKEN
chat_id = YOUR_CHAT_ID
proxy = http://192.168.1.252:1088    # 国内直连不通，需 HTTP/mixed 代理（不支持 SOCKS5）

[monitor]
targets = 192.168.1.220=myserver
```

密码也可交互式写入（不进 shell 历史）：

```bash
python3 /etc/iKuaiMonitor/iKuaiMonitor.py --set-password --config /etc/iKuaiMonitor/config.ini
```

或用环境变量覆盖（优先级高于配置文件）：

```bash
IKUAI_PASSWORD='你的密码' python3 /etc/iKuaiMonitor/iKuaiMonitor.py --once
```

### 3.3 获取 Telegram chat_id

先在 Telegram 里给 bot 发任意一条消息，然后：

```bash
python3 /etc/iKuaiMonitor/chatid.py --config /etc/iKuaiMonitor/config.ini
```

把得到的数字填回 `config.ini` 的 `chat_id`（个人对话是正数，群组/频道是负数）。

### 3.4 分步验证

```bash
CFG=/etc/iKuaiMonitor/config.ini
PY=/etc/iKuaiMonitor/iKuaiMonitor.py

# 1) 验证爱快取数（打印原始响应与目标速率）
python3 $PY --probe --config $CFG

# 2) 模拟预览三种消息模板（假数据，不发送 Telegram）
python3 $PY --simulate --config $CFG

# 3) 验证 Telegram 通路
python3 $PY --test-telegram --config $CFG

# 4) 分别真实试发三种消息
python3 $PY --alert-now  --config $CFG
python3 $PY --chart-now  --config $CFG
python3 $PY --report-now --config $CFG
```

> 代理须为 **HTTP / CONNECT** 类型；Python 标准库不支持 SOCKS5。
> 无代理时程序会显式禁用环境 `http_proxy`，避免内网爱快请求被代理劫持；配置 `[telegram] proxy` 仅作用于 Telegram 出口。

### 3.5 安装为常驻服务

#### Alpine（OpenRC）

```bash
cd /etc/iKuaiMonitor
./install.sh
# 或手动：
cp iKuaiMonitor.initd /etc/init.d/iKuaiMonitor
chmod +x /etc/init.d/iKuaiMonitor
rc-update add iKuaiMonitor default
rc-service iKuaiMonitor start
rc-service iKuaiMonitor status
```

服务管理：

```bash
rc-service iKuaiMonitor start|stop|restart|status
rc-update add iKuaiMonitor default     # 开机自启（install.sh 已自动注册）
```

#### 通用 Linux（systemd）

适用于 Debian / Ubuntu / CentOS / RHEL 等使用 systemd 的发行版：

```bash
cd /etc/iKuaiMonitor
cp iKuaiMonitor.service /etc/systemd/system/iKuaiMonitor.service
systemctl daemon-reload
systemctl enable --now iKuaiMonitor     # 启动 + 开机自启
systemctl status iKuaiMonitor
```

服务管理：

```bash
systemctl start|stop|restart|status iKuaiMonitor
systemctl enable iKuaiMonitor           # 开机自启
```

> **二选一**：OpenRC（Alpine）与 systemd（其它发行版）不要同时启用，避免双实例重复采样。

#### 关于「配置热加载」

程序主循环每轮都会检测 `config.ini` 的修改时间（mtime），**改完保存即可生效，无需重启服务**。
若配置写错（语法 / 数值非法），程序会**自动沿用旧配置继续运行、绝不崩溃**，并通过 Telegram
主动发送一条「配置热加载失败」告警；修正保存后会自动恢复加载。

因此日常改参数（阈值、目标、冷却等）直接 `vi config.ini` 保存即可，不必 `restart`。

---

## 4. 配置参数速查

完整中文注释见 [config.ini.example](config.ini.example)。以下为默认值速查表：

### `[ikuai]` 爱快连接

| 参数 | 默认 | 说明 |
|---|---|---|
| `host` / `port` | `192.168.1.1` / `80` | 爱快管理地址；HTTPS 时改 `https=true`、`port=443` |
| `https` | `false` | 是否使用 HTTPS |
| `username` / `password` | `admin` / 空 | 建议只读账号；支持环境变量 `IKUAI_PASSWORD` |
| `timeout` | `8` | 单次 HTTP 超时（秒） |
| `verify_ssl` | `false` | 自签证书可跳过校验 |
| `legacy_pass_field` | `true` | 兼容 3.x 固件 salt 登录字段 |

### `[telegram]` 通知

| 参数 | 默认 | 说明 |
|---|---|---|
| `token` / `chat_id` | 空（必填） | BotFather token 与接收会话 ID |
| `proxy` | 空 | HTTP/mixed 代理 URL，如 `http://192.168.1.252:1088`；仅作用于 Telegram 出口 |
| `timeout` | `15` | Telegram 请求超时（秒） |

### `[display]` 显示

| 参数 | 默认 | 说明 |
|---|---|---|
| `show_ip` | `false` | `false` 只显示名称；`true` 显示 `名称 (IP)`。报告按模板固定显示 IP 行 |
| `region` | `北京` | 折线图/报告时间行前缀，如 `北京:2026年12月25日 8点26分19秒`。告警时间行不带地区 |
| `show_date` | `true` | 是否显示完整日期 |

### `[monitor]` 采集

| 参数 | 默认 | 说明 |
|---|---|---|
| `poll_interval` | `5` | 采样间隔（秒）；5 秒 = 每小时 720 个点 |
| `targets` | 必填 | `IP=名称`，多个逗号分隔；`192.168.1.220=myserver,192.168.1.240=DSM` |
| `names` | 空 | 额外 IP → 名称映射（可选） |
| `tz_offset` | `8` | 时区偏移（小时），影响整点调度与当天/本小时统计 |

### `[alert]` 带宽告警

触发规则：**在 `window` 秒滑动窗口内，超阈采样点累计达到 `count` 次**（不要求连续），且不在冷却期内。

| 参数 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 是否启用 |
| `threshold_up` | `1500` | 上行阈值；**`0` = 不监控上行** |
| `threshold_down` | `1500` | 下行阈值；**`0` = 不监控下行**；两者都为 0 则关闭告警 |
| `threshold_unit` | `KB` | `KB` / `MB` / `B` / `KBIT` / `MBIT`。`KB` 与爱快面板一致，注意 `KB` ≠ `kb` |
| `mode` | `either` | `either` 任一方向超自身阈值；`sum` 上下行之和超两阈值之和 |
| `window` | `60` | 滑动窗口（秒） |
| `count` | `3` | 窗口内超阈次数门槛 |
| `cooldown` | `600` | 告警间隔（秒），防刷屏；仅在发送成功后计入 |
| `show_mbps` | `true` | 速率是否同时显示 Mbps，如 `1848.3 KB/s (15.14 Mbps)` |

> **单位提醒**：`threshold_unit = KB` → 1500 KB/s ≈ 12.29 Mbps（爱快面板口径）；
> `threshold_unit = KBIT` → 1500 kbit/s ≈ 1.5 Mbps。两者相差 **8.19 倍**，按真实意图选择。
>
> 例：**只监控上行** → `threshold_up = 1500`、`threshold_down = 0`；
> **超过就发**（含瞬时毛刺）→ `count = 1`。

### `[chart]` 流量折线图

| 参数 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 是否启用 |
| `interval` | `3600` | 发送间隔（秒），3600 = 每小时整点 |
| `window` | `3600` | 图表覆盖窗口（秒），与 `interval` 一致可画出「上一整点 ~ 当前整点」 |
| `align` | `true` | 对齐到整点 |
| `only_on_alert` | `true` | `true` = 仅当该小时发生过带宽告警才发送；`false` = 每小时都发 |
| `width` / `height` | `1600` / `900` | 图像尺寸（像素），图内文字等比缩放；单边上限 4096 |

可选尺寸：`900×520`（旧默认）、`1280×720`、`1600×900`（推荐，1 小时 720 点曲线更清晰）、`1920×1080`。
Telegram 限制为宽+高 ≤ 10000、文件 ≤ 10 MB。

### `[report]` 流量监控报告

| 参数 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 是否启用 |
| `times` | `08:00,20:00` | 每日发送时刻（24 小时制，逗号分隔，可配多个） |

### `[storage]` / `[logging]`

| 参数 | 默认 | 说明 |
|---|---|---|
| `storage.dir` | `/etc/iKuaiMonitor/data` | 数据根目录 |
| `storage.retention_hours` | `168` | 采样 CSV 保留时长（小时），7 天 |
| `logging.retention_days` | `7` | 日志保留天数，按自然日轮转 |
| `logging.max_total_mb` | `100` | 日志归档总大小上限（MB） |
| `logging.level` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `logging.console` | `true` | 是否输出到控制台（OpenRC 写 `iKuaiMonitor.out`） |
| `logging.event_log` | `true` | 是否写结构化事件日志 `events.log` |

---

## 5. 三种通知模板

### 5.1 带宽告警

每台设备单独一条。示例：

```text
⚠️ 带宽告警
🖥️alpine
🕒 2026年12月25日 8点26分19秒
⚠️ 60 秒内速率超阈值 3 次
⚠️ 带宽告警：超阈(上行>1500KB/s)
🎥当前速率:
上行速率 1848.3 KB/s (15.14 Mbps)
下行速率26.8 KB/s (0.22 Mbps)
本小时告警: 1 次
当天累计 27 次
实时上下行速率: ↑1848.3 KB/s  ↓26.8 KB/s
设备累计上下行:  ↑5.86 GB  ↓ 1.27 GB
```

- 时间行不带地区名；`超阈(...)` 只列出实际启用并超过的方向阈值（测试/空闲数据回退显示已启用方向的阈值）
- 「实时上下行速率」是**当前瞬时速率**（带 `/s`），不是累计流量
- 「设备累计上下行」是爱快 `total_up/total_down` 原值，与爱快面板一致

### 5.2 流量折线图

每台设备单独一条（图片 + 图注）；**仅在上一个整点小时发生过带宽告警时，于当前整点发送**（例如 9:00~10:00 之间告警 → 10:00 发图）。

```text
📈 流量折线图
🖥️alpine
🕒 北京:2026年12月25日 9点00分00秒
🕒 区间: 12月25日8点 ~ 12月25日9点 (721 个采样点)
上下行峰值:
上行峰值速率：419.6 KB/s (3.44 Mbps) 08:04:30
下行峰值速率：1918.3 KB/s (15.71 Mbps) 08:04:30
📹当前实时上下行速率:
上行实时速率：61.5 KB/s (0.50 Mbps)
下行实时速率：114.8 KB/s (0.94 Mbps)
```

图内（PNG）使用内置 5×7 ASCII 点阵字模，显示标题 `TRAFFIC <名称> <IP>`、时间范围、
上下行峰值及发生时刻、Y 轴 `KB/S` 刻度、阈值虚线 `THRESHOLD 1500K`、图例 `UP`/`DOWN`；
中文与 emoji 放在图注里。图像尺寸默认 1600×900，字体随尺寸等比放大。

### 5.3 流量监控报告

每天按 `times` 合并为一条消息发送（超过 4096 字符自动分片），结构为：
**设备状态区 → 分隔线 → 告警明细区 → 分隔线 → 合计区**。

```text
📊 流量监控报告
🕒 北京:2026年12月25日 8点26分26秒
🖥️alpine
IP：192.168.1.220
📹当前设备状态:
当前连接数：7
实时上行速率：0.0 KB/s (0.00 Mbps)
实时下行速率：0.0 KB/s (0.00 Mbps)
累计上行：5.86 GB
累计下行：1.27 GB
在线时长：7天23时22分
*************************************************
⚠️ 带宽告警
🖥️alpine
🕒 2026年12月25日 8点26分19秒
⚠️ 60 秒内速率超阈值 3 次
⚠️ 带宽告警：超阈(上行>1500KB/s)
🎥当前速率:
上行速率 0.0 KB/s (0.00 Mbps)
下行速率0.0 KB/s (0.00 Mbps)
本小时告警: 0 次
当天累计 0 次
实时上下行速率: ↑0.0 KB/s  ↓0.0 KB/s
设备累计上下行:  ↑5.86 GB  ↓ 1.27 GB
*************************************************
🖥️合计（全部监控设备）
累计上行：5.86 GB
累计下行：1.27 GB
本小时实时速率累计: ↑0.0 KB/s ↓0.0 KB/s
设备上下行总累计:  ↑5.86 GB  ↓ 1.27 GB
本小时告警合计: 0 次
当日设备告警累计：0 次
```

---

## 6. 多设备监控

原生支持，无需改代码。在 `config.ini` 中列出多个目标即可：

```ini
[monitor]
targets = 192.168.1.220=alpine,192.168.1.240=nas

[display]
show_ip = false
```

行为：
- **带宽告警**：每台设备独立一条消息，标题显示该设备名称
- **流量折线图**：每台设备独立一张 PNG + 图注
- **流量监控报告**：合并为一条消息，依次列出每台设备的状态区与告警明细区，末尾给出全部设备的合计（累计上下行、实时速率之和、告警次数之和）

名称不要重复（配置加载时校验）；`show_ip = false` 时每个目标必须配置名称，否则拒绝启动。
监控多个 IP **不增加任何额外请求**——一次 `monitor_lanip` 返回全部终端，程序只是筛选。

---

## 7. 目录结构与日志

```text
/etc/iKuaiMonitor/
├── iKuaiMonitor.py         # 命令行入口（薄封装）
├── config.ini              # 配置文件（600，不入库）
├── chatid.py               # 获取 Telegram chat_id
├── selftest.py             # 端到端自测（118 项断言）
├── regress.py              # 回归测试（118 项断言）
├── install.sh              # Alpine 一键部署
├── iKuaiMonitor.initd      # OpenRC 服务脚本（Alpine）
├── iKuaiMonitor.service    # systemd 服务单元（Debian/Ubuntu/CentOS 等）
├── src/                    # 脚本包（只读，按职责拆分）
│   ├── iKuaiMonitor.py     #   向后兼容别名（import iKuaiMonitor ≈ import ikmon）
│   └── ikmon/
│       ├── constants.py    #   常量与纯工具函数（格式化/数值解析）
│       ├── config.py       #   配置解析 / 目录拓扑 / 日志 / 密码写入
│       ├── http.py         #   HTTP 客户端
│       ├── ikuai.py        #   爱快路由器客户端
│       ├── telegram.py     #   Telegram Bot 客户端
│       ├── notifier.py     #   多通道通知分发器（21 类推送通道）
│       ├── storage.py      #   状态 JSON + 采样 CSV 存取
│       ├── chart.py        #   PNG 折线图渲染（纯标准库）
│       ├── monitor.py      #   监控主体（采样/告警/图表/报告）
│       └── cli.py          #   命令行入口与模拟渲染
├── data/                   # 运行期数据（自动创建，700）
│   ├── samples.csv         # 每轮采样一行（保留 7 天）
│   ├── state.json          # 累计量 / 告警计数 / 调度时间戳
│   └── charts/             # 折线图 PNG
│       └── chart_192_168_1_220.png
└── logs/                   # 日志（独立于 data，700）
    ├── runtime/            # 运行日志（启动、登录、错误）
    │   ├── iKuaiMonitor.log
    │   └── iKuaiMonitor.log.2026-12-24
    ├── events/             # 结构化事件日志（每行一个 JSON）
    │   ├── events.log
    │   └── events.log.2026-12-24
    └── messages/           # 按消息类型分目录
        ├── alert/          # alert.log
        ├── chart/          # chart.log
        └── report/         # report.log
```

> 日志目录通过 `[storage] logs_dir` 配置，默认 `/etc/iKuaiMonitor/logs`（与数据分离）；
> 留空时回退到 `<data_dir>/logs`，兼容旧部署。

**轮转规则**：当日每类日志只有 `xxx.log` 一个活动文件，跨天自动轮转为 `xxx.log.YYYY-MM-DD`，
进程时区通过 POSIX `TZ` 变量设为 `tz_offset`（无需 tzdata 包），日志切分与「当天/本小时」统计口径完全对齐。
清理只删除带日期后缀的归档，**绝不删除活动文件**（否则 handler 仍持有已删除 inode，日志会凭空消失）。
先按 `retention_days` 删过期，再按 `max_total_mb` 从旧到新删超限。

事件日志 `events.log` 的常见 `event` 值：

| event | 含义 |
|---|---|
| `alert` / `alert_failed` | 告警发送成功 / 失败 |
| `alert_test_sent` | `--alert-now` 试发成功 |
| `chart_sent` / `chart_failed` | 折线图发送成功（含 `points`、`peak_up`、`peak_down`）/ 失败 |
| `report_sent` / `report_failed` | 报告发送成功（含 `targets`、`parts`）/ 失败 |
| `device_online` / `device_offline` | 终端上线 / 离线（爱快只上报近 2 分钟内有流量的终端，空闲也可能显示为离线） |
| `ik_counter_reset` | 爱快累计计数器发生清零 |

---

## 8. 命令行工具

```bash
CFG=/etc/iKuaiMonitor/config.ini
PY=/etc/iKuaiMonitor/iKuaiMonitor.py
```

| 参数 | 作用 |
|---|---|
| （无参数） | 启动常驻监控主循环 |
| `--once` | 跑一轮采样并打印结果后退出 |
| `--probe` | 打印爱快原始响应与目标速率 |
| `--simulate` | 用假数据预览三种消息模板，不发送 Telegram |
| `--simulate-out DIR` | 配合 `--simulate`，把模拟折线图 PNG 保存到 DIR |
| `--test-telegram` | 发送一条 Telegram 连通性测试消息 |
| `--alert-now` | 用当前真实数据试发一条告警（不改计数与冷却） |
| `--chart-now` | 忽略「仅告警才发」限制，立即画图并发送 |
| `--report-now` | 立即发送报告 |
| `--logs` | 列出所有日志文件、大小与修改时间 |
| `--set-password` | 交互式写入爱快密码并收紧配置权限为 600 |
| `-v` / `--verbose` | 输出 DEBUG 日志 |

OpenRC 服务管理（Alpine）：

```bash
rc-service iKuaiMonitor start|stop|restart|status
rc-update add iKuaiMonitor default
```

systemd 服务管理（Debian / Ubuntu / CentOS 等）：

```bash
systemctl start|stop|restart|status iKuaiMonitor
systemctl enable iKuaiMonitor
journalctl -u iKuaiMonitor -f    # 跟踪运行日志
```

> 不建议改用 cron 驱动：告警的「60 秒内 3 次」依赖 5 秒采样粒度，cron 精度不足会漏报。
> 改配置参数后无需 restart——程序支持配置热加载，保存即生效。

---

## 9. 故障排查

| 现象 | 原因与处理 |
|---|---|
| 登录报「账号或密码错误」但密码没错 | 配置里还是占位符 `YOUR_PASSWORD` / `CHANGE_ME`；启动自检会明确提示 |
| 爱快登录失败 | 密码错或后台未开放 API；`--probe` 看原始响应 |
| 速率恒为 0 但流量确实在跑 | 先看爱快面板该 IP 是否有数；爱快无法归集的容器/虚拟机终端面板本身也是 0 |
| Telegram `Unauthorized` | token 填错或含空格 |
| Telegram `chat not found` | chat_id 错，重跑 `chatid.py`；确认是**接收方**的 id |
| Telegram `Connection refused` / 收不到图 | 国内需配置 HTTP/mixed 代理；标准库不支持 SOCKS5。可用 `curl -x http://代理:端口 https://api.telegram.org` 自测 |
| 收不到告警和折线图，但日报正常 | 先看设备是否真的达到阈值；折线图设为 `only_on_alert=true`，无告警的小时会正确跳过。可用 `--simulate` 核对模板、`--alert-now`/`--chart-now` 验证链路 |
| 图表 X 轴时间差 8 小时 | 检查 `[monitor] tz_offset`；程序启动时设置进程时区 |
| 日志不轮转 / 一直增长 | 检查 `logging.retention_days` 与 `max_total_mb`；`--logs` 查看文件列表 |
| 配置报错「width/height 过大」 | 单边上限 4096；普通使用 1600×900 或 1920×1080 即可 |

排障时先看运行日志与事件日志：

```bash
tail -50 /etc/iKuaiMonitor/logs/runtime/iKuaiMonitor.log
tail -20 /etc/iKuaiMonitor/logs/events/events.log
```

---

## 10. 测试与开发

```bash
cd /etc/iKuaiMonitor
python3 selftest.py    # 118/118：端到端链路（模拟爱快 + 模拟 Telegram）
python3 regress.py     # 118/118：容错、阈值组合、日志拓扑、整点调度、真实发送路径
```

两套测试均使用本地 mock HTTP 服务，**不依赖真实爱快或 Telegram 网络**。
改代码后请跑一遍，并可用 `--simulate` 人工核对三种消息文案。

设计要点：
- 无第三方依赖，PNG 由 `Canvas` + `zlib` / `struct` 手写编码
- 爱快登录 `POST /Action/login` → `sess_key` Cookie；取数 `POST /Action/call` 调用 `monitor_lanip`
- 兼容 3.x `Result/Data` 与 4.x `Code/Results` 封包；会话失效 `Result=10014/10008` 自动重登重试
- `ConfigParser(interpolation=None)`：密码含 `%` 也不会崩溃
- `HttpClient` 未配置代理时显式禁用环境代理，防止内网请求被劫持
- 新状态字段通过 `IP_STATE_DEFAULTS` 逐项补齐，兼容旧 `state.json`

---

## 11. 资源占用

| 项目 | 估算 |
|---|---|
| 常驻内存 | 约 15–20 MB（纯标准库 Python） |
| CPU | 每 5 秒一次内网 HTTP 请求，空载 < 1% |
| 采样 CSV | 每小时 720 行 / IP；默认保留 7 天，单 IP 约 11 MB |
| 日志 | 按天轮转，7 天且归档总计 ≤ 100 MB |
| 图表 PNG | 1600×900 约几十 KB / 张 / 小时（仅在告警小时生成） |

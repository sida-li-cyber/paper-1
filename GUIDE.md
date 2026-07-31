# 用户手册（GUIDE）

> 空天海网络可视化实时交互仿真演示系统 · `dayilixiang-v4`
> 最后更新：2026-07-30 · 维护：李思达
>
> 版本与迭代详情见 [VERSIONS.md](VERSIONS.md)；路线与验收对账见 [ROADMAP.md](ROADMAP.md)。

---

## 1. 项目概述

本项目在 [Hypatia](https://github.com/snkas/hypatia) LEO 卫星网络仿真框架基础上，新增**包级离散事件仿真（DES）**与**实时交互式 3D 可视化**。卫星 / 无人机（UAV）/ 船舶 / 地面站四类节点在 CesiumJS 三维地球上实时运动，链路利用率 / 时延 / 丢包 / 吞吐等指标**全部由真实数据包转发涌现**（非拟合假数据），并支持千星级 Starlink 星座、SGP4 真实轨道、RF 链路预算、船舶 AIS 接入与墙钟驱动的数字孪生模式。

### 核心组件

| 组件 | 路径 | 功能 |
|---|---|---|
| 仿真核心 | `hypatia-master/satviz/demo_sim_core.py` | 多域节点编排 + 5Hz 状态推送 + 命令处理 |
| 包级仿真引擎 | `hypatia-master/satviz/packet_sim.py` | 自研 DES（事件队列 / 路由 / 排队 / 丢包 / QoS / ARQ） |
| 星历层 | `hypatia-master/satviz/ephemeris.py` | Circular / SGP4 双提供者 + 合成 / 真实 TLE |
| 链路预算 | `hypatia-master/satviz/link_budget.py` | FSPL + ITU-R 雨衰 + 多普勒 → 容量 / 误码率 |
| 节点配置 | `hypatia-master/satviz/nodes_config.py` | YAML 加载地面站 / 航线 / UAV / ais_live |
| TLE 获取 | `hypatia-master/satviz/tle_source.py` | 本地 / Celestrak / URL + 缓存 + 离线回退 |
| 船舶 AIS | `hypatia-master/satviz/ais.py` | 回放 / 实时 / 航线三提供者 |
| 可视化前端 | `hypatia-master/satviz/js/` + `static_html/` | CesiumJS 1.141 三维地球 + 极简悬浮 UI |
| 实时后端 | `realtime_backend/` | FastAPI + WebSocket 透明转发 + 文件数据面 |

---

## 2. 架构与运行逻辑

### 2.1 三层解耦数据流

```
┌────────────────────┐  state_update(5Hz)  ┌─────────────────────┐  广播  ┌──────────────────┐
│ 仿真核心 (Core)      │ ──────────────────▶ │ 实时后端 (Backend)    │ ─────▶ │ 浏览器前端 (Client) │
│ demo_sim_core.py    │  simulation_init    │ realtime_backend/    │        │ CesiumJS 3D 地球    │
│ + packet_sim DES    │ ◀────────────────── │ FastAPI + WebSocket  │ ◀───── │ 墙钟插值 ~60fps     │
│ 可加速运行           │      command        │ 纯 JSON 透明转发       │  command│ static_html/        │
└────────────────────┘                     └─────────────────────┘        └──────────────────┘
```

仿真频率、推送频率、渲染频率三者彻底解耦：DES 可比实时快，推送按固定 5Hz 墙钟节拍，前端用插值把离散位置流平滑成连续运动。后端是**纯透明转发层**，包级仿真全部落在核心，前端负责渲染与交互。

### 2.2 两类 WebSocket 端点

| 端点 | 路径 | 连接方 | 职责 |
|---|---|---|---|
| Core | `ws://host:port/ws/core` | 仿真核心 | 发 `simulation_init` / `state_update`，收 `command` |
| Client | `ws://host:port/ws/client` | 浏览器前端 | 收状态广播，发控制命令 |

### 2.3 启动顺序

```
第1步 启动后端   → 监听 ws://0.0.0.0:8000
第2步 启动核心   → 连 /ws/core，发送 simulation_init
第3步 打开浏览器 → 连 /ws/client，接收 init 与状态更新
```

三层均具备断线自愈：核心 2s 退避自动重连（≤30 次）+ 重发 init；前端指数退避重连；后端向新客户端重放 init。

### 2.4 消息协议（v3.3）

**simulation_init** — 核心连接后首先发送一次（协议版本 3.3，向后兼容增量）：

```json
{
  "message_type": "simulation_init",
  "payload": {
    "version": "3.3",
    "mode": "sim",                 // "sim" 加速仿真 / "twin" 墙钟孪生（9.5 增量）
    "update_rate_hz": 5,
    "duration": 600.0,             // twin 模式省略（开放运行）
    "nodes": { "Sat-0-0": {"type":"satellite",...}, "Beijing": {"type":"ground_station",...}, ... },
    "sat_order": ["Sat-0-0", ...], // state 帧 sat_pos 数组的对齐顺序
    "isl_topology": [["Sat-0-0","Sat-0-1"], ...],
    "ephemeris": {"mode":"circular|sgp4","source":...,"epoch":...,"isl":"structured|geometric"},
    "link_budget": {"mode":"fspl+rain+doppler","freq_ghz":12.5,"rain_mmh":0,"applies_to":["gsl","sul","ssl"]},
    "link_types": { "isl": {...}, "gsl": {...}, "sul": {...}, "ssl": {...} },
    "packet_model": { "packet_size_bytes":..., "qos": {...}, "handover_loss": true, ... }
  }
}
```

**state_update** — 核心以 5Hz 持续发送（增量瘦身）：

```json
{
  "message_type": "state_update",
  "payload": {
    "timestamp": 123.4,
    "sat_pos": [[lat,lon], ...],        // 与 sat_order 对齐（高度为常量，取自 init）
    "positions": { "UAV-0": {...}, "Ship-0": {...} },  // 仅动态节点
    "links": { "Sat-0-0|Sat-0-1": {"t":"isl","u":0.45,"l":12.3,"d":0.0,"tx":...,"q":3,"p":...}, ... },
    "links_removed": ["..."],           // 本帧移除的链路
    "links_full": true,                 // 每 25 tick 一次全量（首帧即全量）
    "node_metrics": { ... },            // 窗口活跃节点
    "summary": { "throughput_bps":..., "e2e_latency_ms":..., "qos": {...}, ... },
    "file_transfers": { "<file_id>": {"progress":0.42,"path":[...],"eta_s":...,"retx":2,...} }
  }
}
```

链路短键 `{t,u,l,d,tx,q,p}`（RF 链路额外 `dop`/`mrg`）由前端 `app.js` 归一化为长键，下游消费层零改动。

**command** — 前端发给后端、转发给核心：

| action | 参数 | 说明 |
|---|---|---|
| `play` / `pause` | — | 播放 / 暂停 |
| `stop` / `reset` | — | 停止 / 重置时间到 0（twin 模式忽略） |
| `speed` | `{"multiplier": 2.0}` | 倍速（twin 模式忽略） |
| `timeline` | `{"timestamp": 300}` | 跳转到指定仿真时间（twin 模式忽略） |
| `file_send` | `{"file_id","src","dst","prio","rate_bps"}` | 触发已上传文件的仿真传输 |
| `file_cancel` | `{"file_id"}` | 取消传输 |

> 文件传输数据面（HTTP 上传 / 下载 / SHA-256）与遥测见 [docs/protocol-v3.2-file-transfer.md](docs/protocol-v3.2-file-transfer.md)。

---

## 3. 系统要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows / macOS / Linux |
| Python | 3.10+（本项目实测 3.14） |
| 内存 | 4 GB+（千星级建议 8 GB） |
| 浏览器 | Chrome / Edge / Firefox 90+（需 WebSocket） |
| 网络 | CesiumJS 经 CDN 加载需联网；Celestrak TLE 拉取需联网（离线自动回退样本） |

实时系统 Python 依赖：`fastapi`、`uvicorn[standard]`、`websockets`、`PyYAML`、`pydantic`、`pydantic-settings`、`python-multipart`；轨道真实性需 `sgp4`。

---

## 4. 安装

```bash
# 1. 后端依赖
pip install -r realtime_backend/requirements.txt

# 2. 仿真核心依赖
pip install websockets sgp4 PyYAML

# 3. 前端无需安装（CesiumJS 经 CDN 加载）
```

> 原始 Hypatia 离线科研仿真（ns-3 / satgenpy）为可选，见 [hypatia-master/](hypatia-master/) 下脚本，本手册不展开。

---

## 5. 运行

### 5.1 三个终端

**终端 1 — 后端**（项目根目录）：

```bash
python -m realtime_backend.run --port 8000
```

**终端 2 — 仿真核心**（`hypatia-master/satviz/`）：

```bash
python demo_sim_core.py --host 127.0.0.1 --port 8000 --scale 1584
```

**终端 3 — 前端静态服务**（`hypatia-master/satviz/`，**须从 satviz 根目录起**，因 `index.html` 用 `../js/` 相对路径）：

```bash
python -m http.server 8080 --bind 127.0.0.1
```

浏览器打开 **http://127.0.0.1:8080/static_html/index.html**。

### 5.2 核心命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--host` / `--port` | `localhost` / `8000` | 后端地址 / 端口 |
| `--scale` | — | 星座规模预设 `72`/`440`/`1584`（覆盖 `--num-orbits`/`--sats-per-orbit`） |
| `--num-orbits` / `--sats-per-orbit` | `6` / `12` | 自定义单壳层（无 `--scale` 时生效，默认 72 星） |
| `--shells` | — | 多壳层 Walker-δ 规格串（覆盖 `--scale`），如 `planes=72,sats_per_plane=22,altitude_km=550,inclination_deg=53;...` |
| `--num-uavs` / `--num-ships` | `8` / `10` | 无人机 / 船舶数量 |
| `--ephemeris` | `circular` | 传播模型 `circular`（回归基线）/ `sgp4`（合成 TLE） |
| `--tle` | — | 真实 TLE 源（隐含 SGP4 + 几何 ISL，覆盖 `--scale`/`--shells`）：本地路径 / `celestrak:<GROUP>` / `url:<URL>` |
| `--epoch` | 当前时间 | 仿真起始 UTC，如 `2026-01-01T00:00:00` |
| `--rain` | `0` | 雨强（mm/h），RF 链路预算雨衰项 |
| `--config` | — | 节点定义 YAML（地面站 / 航线 / UAV / ais_live），缺省回退内置常量 |
| `--proxy` | 环境变量 | Celestrak/URL 拉取代理 |
| `--ais-replay` | — | AIS 回放 JSON（覆盖航线船，支持加速仿真） |
| `--ais-live` | — | AISStream.io API key（仅 1× 墙钟，需 `--config` 的 ais_live.ships） |
| `--ais-bbox` | 南海 | 实时 AIS 包围盒 `lon1,lat1,lon2,lat2` |
| `--mode` | `sim` | `sim` 加速离散步进 / `twin` 墙钟数字孪生（开放运行，忽略 speed/seek） |

### 5.3 后端命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | 监听地址 |
| `--port` | `8000` | 监听端口 |
| `--log-level` | `info` | `critical/error/warning/info/debug` |
| `--reload` | 关 | 文件变更自动重载（开发用） |

### 5.4 典型运行配方

```bash
# 千星级加速仿真（默认圆轨道）
python demo_sim_core.py --scale 1584

# 真实轨道 + 降雨链路预算
python demo_sim_core.py --scale 1584 --ephemeris sgp4 --rain 25

# 真实 Starlink TLE（在线拉取，离线回退样本）+ 扩容地面站
python demo_sim_core.py --tle celestrak:starlink --config data/nodes.yaml

# AIS 回放船（加速仿真）
python demo_sim_core.py --tle data/starlink_sample.tle --ais-replay data/ais_replay_sample.json

# 数字孪生（墙钟实时：真实 TLE + 实时 AIS + 扩容地面站）
python demo_sim_core.py --mode twin --tle celestrak:starlink \
    --ais-live <AISSTREAM_KEY> --config data/nodes.yaml
```

### 5.5 健康检查与 API 文档

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","clients_connected":1,"cores_connected":1}
```

Swagger UI: http://127.0.0.1:8000/docs ｜ ReDoc: http://127.0.0.1:8000/redoc

---

## 6. 前端界面

极简悬浮面板布局：

- **顶栏**：品牌标题 + 「仿真 / 实时孪生」模式徽章 + 连接状态指示。
- **图层面板（左）**：节点类型（卫星 / 无人机 / 船舶 / 地面站）与链路类型（ISL/GSL/SUL/SSL）可见性开关、链路着色模式下拉（按类型 / 吞吐利用率 / 队列深度 / 时延 / 丢包率）、包流动动画开关。
- **统计面板（右）**：节点 / 链路计数、FPS、活跃链路 / 节点数、平均 / 最大时延、吞吐、丢包、QoS。
- **详情**：点击链路 / 节点弹实时详情（RF 链路额外显示链路余量 / 多普勒频移）；右键取消选择。
- **文件传输面板**：上传文件、选源 / 目的端（四类终端任选，卫星可按全局编号定位）、优先级 / 速率上限，并发传输追踪器（进度 / 吞吐 / ETA / 重传 / 状态 / 取消 / 下载），选中传输高亮其三维路径。
- **时序指标（左下）**：吞吐 / 端到端时延 / 丢包随仿真时间曲线。
- **底部播放条**：播放 / 暂停 / 停止 / 重置、时间轴滑块、倍速选择。

---

## 7. 文件传输（任意终端收发）

把任意文件"放进"仿真网络，从任一终端（卫星 / 无人机 / 船舶 / 地面站）传至任一终端，到达后下载还原（SHA-256 逐字节校验）。

**前端**：右侧「文件传输」面板选文件、源 / 目的端、优先级与速率上限，点「上传并发送」；追踪器实时显示进度 / 吞吐 / ETA / 重传 / 状态，选中条目高亮传输路径；完成后点「下载」。

**命令行**（无需前端）：

```bash
python tools/file_transfer_client.py <file> --src UAV-01 --dst Beijing --rate 5000000 --port 8000
```

自动完成 上传 → `file_send` → 实时进度 → 下载 → SHA-256 校验，末行打印 `[OK]` / `[FAIL]`。

> 若仿真已跑到 `duration` 上限自动暂停，`file_send` 会自动延长仿真并恢复播放；seek / stop / reset 等时间跳变会中断在途传输（标记 `CANCELLED`）。详见 [docs/protocol-v3.2-file-transfer.md](docs/protocol-v3.2-file-transfer.md)。

---

## 8. 测试

所有测试位于 `tests/`，固定种子、单命令可复现（每个测试含 sys.path 引导指向 `hypatia-master/satviz`）：

```bash
python tests/test_packet_sim.py          # DES 单元：时延对账 / 拥塞排队丢包
python tests/test_phase3.py              # 切换丢包 / QoS 严格优先
python tests/test_phase6.py              # 守恒 / 吞吐 / M-D-1 对账 + 压测（--fast 跳过两个长时）
python tests/test_phase7.py              # 千星级：生成 / 协议帧 / 440·1584 压测（--long）
python tests/test_phase8.py              # 文件传输控制面 + 守恒
python tests/test_orbit.py               # SGP4 轨道对账（O1–O8）
python tests/test_link_budget.py         # RF 链路预算（B1–B8）
python tests/test_phase94.py             # AIS 回放 / 实时 / 回退
python tests/test_phase95.py             # 数字孪生时钟 / init.mode / 守恒
python tests/test_milestone_c.py         # 全终端收发（--handover 加跑交接专项）
python tests/test_integration_offline.py # 全管线离线集成（无需后端）
python tests/test_file_e2e.py            # 文件端到端 SHA-256（自起 backend+core，端口 8769）
python tests/test_reconnect.py           # 断线重连（真实子进程，约 40s）
```

---

## 9. 配置参考

### 9.1 节点定义（`hypatia-master/satviz/data/nodes.yaml`）

地面站 / 航线 / UAV 三段独立回退（缺省字节级一致），并含注释掉的 `ais_live` 段（bbox + 固定船集，API key 走 `--ais-live` 不入库）。扩容地面站经 `--config data/nodes.yaml` 生效（内置基准仍 15 站）。

### 9.2 后端配置（`realtime_backend/config.yaml`）

```yaml
host: "0.0.0.0"
port: 8000
log_level: "info"
client_ws_path: "/ws/client"
core_ws_path: "/ws/core"
```

所有项可经 `APP_` 前缀环境变量覆盖（如 `APP_PORT=9000`）。

---

## 10. 故障排除

| 问题 | 可能原因 | 解决 |
|---|---|---|
| 前端打开但「未连接」 | 静态服务从 `static_html/` 起，`../js/` 404 | 从 `satviz/` 根目录起 `http.server`，URL 用 `/static_html/index.html` |
| 端口被占用 | 已有进程占用 8000 | 换端口 `--port 9000`（前后端一致） |
| 核心连接失败 | 后端未先启动 | 确认后端先于核心启动 |
| Windows 首次运行弹窗 | 防火墙拦截 WebSocket | 点「允许访问」 |
| 控制台乱码 / 进程崩溃 | GBK 控制台无法输出 emoji | 核心日志已全 ASCII；自定义脚本避免非 ASCII 输出 |
| Celestrak 拉取慢 / 失败 | 网络受限 | 自动回退 `data/starlink_sample.tle`；或 `--proxy` |
| 实时 AIS 无船 | 缺 key 或 config 船集 | 自动回退航线船；检查 `--ais-live` 与 `ais_live.ships` |
| twin 模式命令无效 | 墙钟驱动不可 seek / 加速 | 属预期行为（speed/timeline/stop/reset 被忽略） |

---

## 11. 许可证

satgenpy / satviz / realtime_backend：MIT；ns3-sat-sim：GNU GPLv2。详见各子目录。

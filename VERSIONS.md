# 版本与迭代详情（VERSIONS）

> 适用项目：空天海网络可视化实时交互仿真演示系统
> 维护：李思达（哈尔滨工业大学（深圳））｜指导教师：焦健教授
> 最后更新：2026-07-30
>
> 本文档集中记录**各版本（v2 / v3 / v4）的功能差异**与**各阶段 / 里程碑的迭代内容**。
> 顶层说明见 [README.md](README.md)，使用手册见 [GUIDE.md](GUIDE.md)，路线规划与验收对账见 [ROADMAP.md](ROADMAP.md)。

---

## 1. 三条版本线（工作副本）

项目以三个并存的桌面工作副本维护，各自独立 git 仓库、互不污染：

| 工作副本 | 版本 | 远程仓库 | 定位 | 包含阶段 |
|---|---|---|---|---|
| `dayilixiang` | **v2** | `https://github.com/sida-li-cyber/dayilixiang.git` | 稳定基线（保留，不再开发） | 多域扩展 + UI v3 重构 |
| `dayilixiang-v3` | **v3** | `origin`=dayilixiang.git（参考，勿推）；`new`=git@github.com:sida-li-cyber/new.git（SSH，post-commit 自动推） | 包级仿真线 | 阶段 1–6 + 里程碑 A/B/C |
| `dayilixiang-v4` | **v4** | `origin`=git@github.com:sida-li-cyber/real_tle.git（SSH，main 跟踪 origin/main） | **当前主线** | v3 全部 + 阶段 7–9 |

> v4 从 v3 的 `c015d00` 复制而来，**包含 v3 全部提交历史**。v3 的 post-commit 钩子只推 new.git，v4 无此钩子。
> 网络：HTTPS(443) 受阻、SSH(22) 可达，故 v3/v4 推送走 SSH。

### 1.1 v2（稳定基线）

- 多域节点已就位：卫星 + 无人机（UAV）+ 船舶 + 地面站。
- 指标为**正弦波叠加噪声的"假数据"**（无真实数据包流动）。
- 上行链路（SUL/SSL）从固定距离阈值改为「K 个最近可见卫星」（仰角掩码 + 迟滞 + 兜底）。
- UI v3 重构：极简悬浮面板（图层 / 统计 / 详情）+ 底部播放条；点击链路 / 节点弹实时详情；移除 v1 遗留的星座 / 场景 / 筛选列表控件。
- 性能优化：降频推送 / 材质缓存 / 批量更新 / 时间轴防抖。
- 协议：v2 多域版（见 `docs/protocol-v2-multidomain.md`）。
- 代表性测试：`test_constellation.py`（v2 遗留，v3 已清理）。

### 1.2 v3（包级仿真线）

在 v2 基础上把指标从"假数据"换成**真实数据包跑出来的结果**（自研 Python DES），并新增文件传输等演示能力。包含阶段 1–6 与功能里程碑 A/B/C（详见 §2、§3）。协议升至 **v3.2**。

新增核心代码：`packet_sim.py`（包级 DES）、`js/chart.js`（时序图表）、`js/packet-flow.js`（包流动动画）；后端增 `files.py` / `files_api.py`（文件数据面）。

### 1.3 v4（当前主线）

在 v3 基础上做**规模扩展 + 轨道真实性 + 真实数据接入**（阶段 7–9，详见 §2）。协议升至 **v3.3**。

新增核心代码：

| 文件 | 职责 |
|---|---|
| `hypatia-master/satviz/ephemeris.py` | 星历抽象层（Circular / SGP4 双提供者 + 合成 / 真实 TLE + 坐标转换） |
| `hypatia-master/satviz/link_budget.py` | RF 链路预算（FSPL + ITU-R 雨衰 + 多普勒 → MODCOD 容量 + BER） |
| `hypatia-master/satviz/nodes_config.py` | 节点定义 YAML 配置化（地面站 / 航线 / UAV / ais_live） |
| `hypatia-master/satviz/tle_source.py` | TLE 获取层（本地 / Celestrak / URL + 缓存 + 离线回退） |
| `hypatia-master/satviz/ais.py` | 船舶 AIS（回放 / 实时 / 航线三提供者 + AISStream 客户端） |
| `hypatia-master/satviz/data/` | `nodes.yaml`（60 站）、`starlink_sample.tle`、`ais_replay_sample.json`、`tle_cache/` |
| `hypatia-master/satviz/tools/gen_ais_sample.py` | 固定种子合成 AIS 样本生成器 |
| `tests/test_phase7/94/95.py`、`tests/test_orbit.py`、`tests/test_link_budget.py` | 阶段 7–9 与轨道 / 链路预算测试 |

---

## 2. 阶段迭代（工程主线）

> 阶段 1–6 在 v3 完成，阶段 7–9 在 v4 完成。每阶段的**验收对账数据**见 ROADMAP.md 对应小节与 `docs/` 下报告。

### 阶段 1 — 协议与指标地基 ✅
为包级遥测定义数据形状：每条链路 `tx_bps`/`capacity_bps`/`queue_depth`/`propagation_ms`，每节点/流 `pkts_sent`/`pkts_recv`/`drops`/`e2e_latency_ms`/`jitter_ms`。向后兼容 v2，前端详情面板预留展示位。

### 阶段 2 — 包级仿真核心（心脏）✅
新增 `packet_sim.py`（`PacketEngine`，约 500 行）：`heapq` 事件队列（GEN/TX/ARR）、每端口 FIFO + 单发送机存储转发、反向 Dijkstra 逐跳路由（周期 + 拓扑变更刷新）、Poisson 流量、队列溢出丢包、传播时延取真实几何斜距。`demo_sim_core` 每 tick 调 `sync_topology / sync_flows / advance / snapshot`。**正弦波假指标彻底移除**。验收：轻载 3 跳 e2e=21.037ms 与理论精确吻合；全管线 30s 送达 ~105 万包、零丢包、~1 Gbps、e2e 13.4ms。

### 阶段 3 — 多域包级数据流（UAV + 船舶）✅
`sync_topology` 差异化更新：存活链路保留队列/在途包/计数，移除链路排空并逐包计为**切换丢包**（`pkts_handover_dropped`）。分域 QoS：`Packet.prio`（0 高 / 1 尽力）、每端口多级优先队列 + 严格优先调度、缓冲满**低优先先丢**。UAV=高优先测控遥测，船=尽力批量数据。验收：切换瞬间丢包尖峰 201 与计数精确一致；QoS 共享瓶颈下高优先丢包 0.000 / 尽力 0.605。

### 阶段 4 — 实时解耦与渲染平滑 ✅
前端位置插值：节点 `entity.position` 绑定 `CallbackProperty`，每渲染帧按墙钟 `alpha` 在上一采样点与最新采样点间 `Cartesian3.lerp`，把 5Hz 位置流平滑成 ~60fps+ 连续运动，对网络抖动鲁棒。核心已是独立进程、定 5Hz 墙钟节拍 tick（倍速只改每 tick 的 `sim_time` 增量，推送频率不变）。验收：1x/10x 帧率均稳定 120 FPS、位置无瞬移。

### 阶段 5 — 包级数据可视化 ✅
链路按真实指标渐变着色（利用率 / 队列深度 / 时延 / 丢包率，量化 0.05 档）；零依赖 `js/chart.js` 时序图表面板（吞吐 / 时延 / 丢包，~2Hz 取数）；真实路由路径高亮；`js/packet-flow.js` 沿链路包流动动画（每活跃链路 1–4 包，流速随利用率，全局上限 250）。

### 阶段 6 — 校验与加固 ✅
`test_phase6.py`：包守恒不变量（生成=送达+丢弃+在途）四场景精确；吞吐对账误差 ≤4.2%；逐跳时延分解误差 ≤0.075ms；M/D/1 排队论对账（ρ=0.8 实测 23.60 vs 理论 24.00ms，误差 1.7%）；1 小时长时 18000 tick 无退化无泄漏；背压安全阀钳制 `max_in_flight`=100。断线重连加固：核心 2s 退避自动重连（≤30 次）+ 重发 init + 大间隔自动 flush；前端指数退避；后端 init 重放。`test_reconnect.py`（R1–R5）真实子进程验证三层自愈。详见 `docs/phase6-validation.md`。

### 阶段 7 — 千星级规模 ✅（v4）
多壳层 Walker-δ 生成器（ID `Sat-{shell}-{plane}-{idx}`，单壳层沿用 `Sat-{plane}-{idx}` 保字节级回归）；CLI `--scale 72|440|1584`。结构化 ISL 邻接（面内环 + 面间同纬度，O(N)，每星度≥4，ISL=2N）。可见性降频 1Hz + 10° 空间网格预过滤（==暴力扫描）。协议 3.1 瘦身：init 携 `sat_order`/`isl_topology`/`link_types`，state 卫星位置压成 `sat_pos:[[lat,lon]]`、链路短键增量 `{t,u,l,d,tx,q,p}` + `links_removed`、每 25 tick `links_full`。前端 `app.js` 唯一归一化层展长键，下游零改动；静态 ISL 网格装饰（≤200 星绘制）。验收：1584 星 33.9 ticks/s、稳态帧 44.5–47.2 KB、守恒精确、浏览器 48 FPS。

### 阶段 8 — 轨道真实性 ✅（v4）
星历抽象层 `ephemeris.py`：`CircularProvider`（v3 公式逐字节封装）与 `SGP4Provider`（ECI→GMST→WGS84）；`Satellite.get_position` 委托提供者。真实 TLE 模式 ID=`Sat-{TLE名}`、几何 k-NN ISL（k=4、6000km 上限、60s 重算）。RF 链路预算 `link_budget.py`：`SNR=SYS_GAIN−FSPL−ITU雨衰−多普勒残差`→DVB-S2 MODCOD 容量档 + BER，仅作用 GSL/SUL/SSL（ISL 保持 10Gbps/零误码）；`packet_sim` 增逐链路 error_rate（兼容 4/6 元组）；ECEF 有限差分径向速度 1Hz 刷新；CLI `--rain MM/H`。协议 3.3：init 增 `ephemeris`+`link_budget`，RF 链路短键增 `dop`/`mrg`，前端详情增「链路余量 / 多普勒频移」两行（仅 RF）。验收：SGP4 vs Vallado 误差 5e-9 km；降雨 25mm/h 丢包 ≈2.2× 且守恒精确；1584 SGP4 27.7 ticks/s。详见 `docs/orbital-validation.md`。

### 阶段 9 — 真实数据接入 / 数字孪生 ✅（v4）
协议不升版（仍 3.3）、后端零改动、前端仅增徽章。五个子阶段：

- **9.1 节点配置化**：`nodes_config.py`（YAML 加载 + 校验，PyYAML 懒导入），`--config`，三段（ground_stations / ship_routes / uav）独立回退，缺省字节级一致。
- **9.2 地面站扩容（15→60）**：经配置文件扩容（中国测控 / 沿海 + 南海岛礁 + 极地 + 全球盲区）；内置基准仍 15 站；1584 星下帧 +19.8KB、tick 仅降 5.6%。
- **9.3 真实 TLE 管线**：`tle_source.py` 解析 `--tle` 三类源（本地 / `celestrak:<GROUP>` / `url:`），流式下载 + `data/tle_cache/`（TTL 24h）+ 离线回退样本；`--shells` 多壳层 Walker-δ；`--proxy`。
- **9.4 船舶 AIS**：`ais.py` 三提供者共享鸭子契约（`.id`/`.route_name`/`.speed_kmh`/`.get_position(t)`）——`AisReplayShip`（分段插值 + 航位推算，确定性离线）、`AisLiveShip`（最新报文锚定 + 间隙推算 + 陈旧判定）、航线基准船；`parse_aisstream_message` 防御式解析；`AisLiveClient` 后台 WebSocket + bbox + MMSI 过滤。CLI `--ais-replay`/`--ais-live`/`--ais-bbox`，船源三选一（回放>实时>航线），实时缺 key/船集自动回退。附 `data/ais_replay_sample.json`（5 船×25 报）+ 生成器。
- **9.5 数字孪生**：`--mode {sim,twin}`。孪生时钟 `sim_time=(墙钟−会话锚点)×倍速`（每 tick 重新导出、永不漂移、断线自动对齐），sim 保持离散步进；twin `duration=inf`、固定 1× 墙钟、忽略 speed/timeline/stop/reset。init 增量 `payload.mode`（版本仍 3.3、9 个基础键全保留），前端 `#brand` 加「仿真 / 实时孪生」徽章（`app.js` 读 `payload.mode`→`ui.setModeBadge`，缺省 sim 向后兼容）。

详见 `docs/real-data-integration-plan.md`。

---

## 3. 功能里程碑（演示线，v3 完成）

### 里程碑 A — 自定义文件传输与实时追踪 ✅
控制面 / 数据面分离：DES 中文件分片仅为抽象包（`Packet` 增 `file_id`+`chunk_seq`），负责注入 / 路由 / 排队 / 丢包 / ARQ 重传，不持有真实字节；后端持原始字节、由送达事件驱动重组与下载。协议 v3.2：HTTP `POST /api/files/upload` + WS `file_send`/`file_cancel`，`state_update` 增 `file_transfers` 增量，`file_complete` + `GET /api/files/{id}/download`。前端上传面板 + 并发追踪器 + 路径高亮。分 A（控制面 `test_phase8`）/B（数据面 HTTP `test_file_e2e`）/C（前端）/D（文档）四期。验收：≥10MB 目的端 SHA-256 逐字节一致、高丢包经重传完整送达、守恒精确。详见 `docs/protocol-v3.2-file-transfer.md`、`docs/file-transfer-design.md`。

### 里程碑 B — 包级动画脉冲化 ✅
`packet-flow.js` 重写为 v4：软发光 billboard（canvas 径向渐变贴图、按链路类型色单例缓存）替代 3px 硬边圆点；缩放 + 透明度随行进相位周期搏动；颜色取 `linkTypeColors`，尺寸随利用率。新增 `setFilePath` 文件脉冲（品红 #FF4DD8 沿选中路径行进）。链路着色逻辑零改动。后续又重做为「波腹传递」（链路局部变粗 + 发光沿传输方向移动，PolylinePulseWave 自定义材质）。

### 里程碑 C — 全终端收发 ✅
前端 `populateFileNodes` 重写为四类终端（卫星 / 无人机 / 船舶 / 地面站）`optgroup` 全量填充，卫星排序 + 全局序号，新增卫星编号定位（输入 `123` 或 `5-3` 一键设源 / 目的）。核心 / 后端零改动即支持（`start_file` 已把任意 `dst` 并入 sinks）。验收（`test_milestone_c.py`）：任意终端对 5 例 SHA-256 一致 + 移动目的端交接专项字节级送达。

---

## 4. 协议演进

| 版本 | 引入 | 关键变化 |
|---|---|---|
| v2 | v2 线 | 多域节点（卫星 / UAV / 船 / 地面站）+ 假指标 |
| v3 | 阶段 1–2 | 包级遥测字段（链路 tx/capacity/queue/propagation，节点 pkts/drops/e2e/jitter） |
| v3.1 | 阶段 7 | init 携 `sat_order`/`isl_topology`/`link_types`；state 瘦身（`sat_pos` 数组 + 短键链路增量 + `links_removed` + 每 25 tick `links_full`） |
| v3.2 | 里程碑 A | 文件传输：HTTP 数据面 + WS `file_send`/`file_cancel` + `file_transfers` 遥测 + `file_event` |
| v3.3 | 阶段 8–9 | init 增 `ephemeris`+`link_budget`；RF 链路短键增 `dop`/`mrg`；阶段 9.5 增量 `payload.mode`（sim/twin） |

> 协议向后兼容：新增字段均为增量，旧前端连新后端不报错。链路短键 `{t,u,l,d,tx,q,p}`（RF 额外 `dop`/`mrg`）由前端 `app.js` 归一化为长键，下游消费层零改动。

---

## 5. 测试套件（`tests/`，固定种子可复现）

| 测试 | 覆盖 |
|---|---|
| `test_packet_sim.py` | DES 单元：轻载时延对账、拥塞排队 / 丢包 |
| `test_phase3.py` | 切换丢包尖峰对账、QoS 严格优先 |
| `test_phase6.py` | 守恒 / 吞吐 / M-D-1 对账 + 长时与背压压测（`--fast` 跳过两个长时） |
| `test_phase7.py` | 千星级：生成健全性 / 网格==暴力 / 协议帧结构 / 440·1584 压测（`--long`） |
| `test_phase8.py` | 文件传输控制面：分片注入 / ARQ 重传 / 多文件 QoS + 守恒 |
| `test_phase94.py` | AIS：回放逐点对账 / 加载校验 / 实时解析 / 锚定推算 / 回退 / 回放管线守恒 |
| `test_phase95.py` | 数字孪生：twin 时钟 / init.mode / 命令守卫 / 孪生管线守恒 |
| `test_orbit.py` | 轨道：SGP4 vs Vallado / GMST 漂移 / J2 摄动 / 圆轨残差（O1–O8） |
| `test_link_budget.py` | 链路预算：FSPL / 雨衰 / 多普勒 / MODCOD / BER（B1–B8） |
| `test_milestone_c.py` | 全终端收发：任意终端对 SHA-256 + 移动目的交接（`--handover`） |
| `test_integration_offline.py` | 全管线离线集成（真实 DemoSimCore，无需后端） |
| `test_file_e2e.py` | 文件端到端：上传→传输→下载 SHA-256 一致 + 取消（自起 backend+core，端口 8769） |
| `test_reconnect.py` | 断线重连：杀核心 / 重连 / init 重放（真实子进程，约 40s） |

运行：`python tests/test_X.py`（每个测试含 `__file__` 基 sys.path 引导指向 `hypatia-master/satviz`）。

---

## 6. 性能基线（实测，供回归对照）

| 预设 | ticks/s | 稳态帧 | 备注 |
|---|---|---|---|
| 72 星（圆轨道） | 61.1 | 12.5 KB | 默认回归基线 |
| 440 星 | 49.7 | 23.6 KB | Starlink Gen1 单壳层 |
| 1584 星（圆轨道） | 33.9 | 44.5–47.2 KB | 三壳层，浏览器 48 FPS |
| 1584 星（SGP4） | 27.7 | — | 阶段 8 真实轨道 |
| 1584 星 + 60 站 | 33.7 | 68.6 KB | 阶段 9.2 扩容后 |

包守恒不变量在所有场景**精确**成立；前端 1x/10x 帧率稳定 120 FPS。

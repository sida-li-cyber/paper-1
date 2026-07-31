# 学术化路线调研报告

> 对象：空天海网络可视化实时交互仿真演示系统（`dayilixiang-v4`）
> 日期：2026-07-30 · 维护：李思达
> 目的：评估平台走向学术论文所需的改动、升级与实验，给出选题与投稿建议。

---

## 1. 研究格局速览（2024–2026）

LEO 巨型星座（Starlink/Kuiper/国网）带动了卫星网络研究的热潮，主线集中在四类：

1. **路由与切换**：动态拓扑下的最短时延 / 负载感知 / 拓扑感知路由，切换丢包与重路由。近年大量工作引入**深度强化学习（DRL）**——双重 DQN 分布式路由（SRDP-DQL）、星间激光链路动态路由、任务优先级智能算力路由等，是中文核心期刊（《航空学报》《计算机科学》《计算机应用》《电子与信息学报》）的高频选题。
2. **仿真 / 模拟工具**：Hypatia（IMC 2020，ns-3 + satgenpy）是开源基线；**eoverse**（arXiv 2406.11366）用 Mininet 把卫星/终端建模为轻量 Linux 虚拟机，1 仿真秒 = 1 墙钟秒，单机 26 核可跑 5442 星、实测 1584 星，含 SNR 链路预算 + 天气损耗 + Shannon 容量，用真实 TLE + OpenWeatherMap 数据，并**对活 Starlink 吞吐验证（晴空误差 2%、降雨 16%）**；另有数据驱动模拟器（MDPI Future Internet）用 ML 拟合 Starlink 性能。
3. **数字孪生 / 空天地一体化**：数字孪生赋能网络仿真、NTN 与 5G/6G 融合是热点叙事，但真正"墙钟驱动 + 真实数据流"的开源平台稀少。
4. **测量与验证**：基于真实 Starlink 终端的时延/吞吐测量数据集逐渐公开，"仿真 vs 实测对账"成为可信度门槛。

**关键观察**：DRL 路由研究普遍**缺少快、开源、可复现的仿真环境**——ns-3 太慢、商业软件闭源、eoverse 是重型 Mininet 仿真器（需 26 核 64GB）且**无 DRL 接口、无可视化**。这正是本平台的切入点。

---

## 2. 平台现有学术资产（硬通货）

| 资产 | 现状 | 学术价值 |
|---|---|---|
| 包级 DES（`packet_sim.py`） | heapq 事件队列 + 每端口 FIFO + 反向 Dijkstra + Poisson + QoS + ARQ | 自主可控、可讲解、可封装为 RL 环境 |
| **理论对账** | M/D/1 误差 1.7%、逐跳时延分解 <0.1ms、包守恒精确 | 仿真器可信度的核心证据，多数同类工作缺失 |
| 千星级规模 | 1584 星 34 ticks/s、稳态帧 <70KB、浏览器 48FPS | 规模即可发表的贡献 |
| 轨道真实性 | Circular/SGP4 双提供者 + 真实 TLE（Celestrak）+ 几何 ISL | SGP4 vs Vallado 误差 5e-9 km |
| RF 链路预算 | FSPL + ITU-R 雨衰 + 多普勒 → DVB-S2 MODCOD + BER | 降雨 25mm/h 丢包 ≈2.2× 可观测 |
| 数字孪生 | `--mode twin` 墙钟驱动 + 实时 AIS + 真实 TLE | 稀缺的"实时 + 真实数据流"叙事 |
| 实时 3D 可视化 | CesiumJS 墙钟插值 ~60fps + 链路指标着色 + 时序图表 | 教学 / 展厅 / 路演差异化卖点 |
| gym 适配接口 | `sync_topology/sync_flows/advance/snapshot` | 天然 RL 环境骨架 |

---

## 3. 差距分析（对标 eoverse / ns-3 / STK / Hypatia）

| 维度 | 本平台 | eoverse | ns-3/Hypatia | STK | 差距与对策 |
|---|---|---|---|---|---|
| 仿真方式 | 轻量 Python DES（笔记本实时） | 重型 Mininet 仿真（26 核） | 离线包级（慢） | 轨道强/网络弱 | **轻量 + 实时是差异化**，须补规模上限 |
| 理论验证 | M/D/1、守恒、逐跳分解 | 对活 Starlink 吞吐 2%/16% | — | — | **缺真实测量对账**（最关键短板） |
| DRL 接口 | 有骨架未封装 | 无 | 需自接 | 无 | **封装 gym 环境即可领先** |
| 规模 | 1584 星 | 5442 星 | 千星慢 | 万星 | 扩到 4000+ 星 + profiling |
| 真实数据 | TLE + AIS + 墙钟孪生 | TLE + 天气 + Starlink 测量 | 无 | TLE | 已有特色，补天气 API 融合 |
| 可视化 | 实时 3D（独有） | 无 | 无 | 轨道可视化 | **独有优势**，工具论文卖点 |
| 可复现 | 固定种子 + 单命令测试 | 部分 | 高 | 闭源 | 已达学术标准，补 artifact 打包 |

**三大短板（按优先级）**：① 无真实测量对账 → 可信度门槛；② 无 DRL 实验 → 错失最热选题；③ 规模上限低于 eoverse → 需扩到 4000+ 星。

---

## 4. 候选研究方向与实验设计

### 方向 A — 仿真器工具论文（推荐首篇，风险最低）
**主张**：一个轻量、实时、经理论对账、带 DRL 接口与 3D 可视化的开源 LEO 网络仿真器。
**实验**：
- 性能基准：72/440/1584/4000 星的 ticks/s、内存、帧大小曲线，与 Hypatia/eoverse 对比（强调"笔记本实时"vs"服务器离线"）。
- 正确性：M/D/1 对账、逐跳时延分解、包守恒（已有，整理成图）。
- 可复现性：固定种子 + 一键测试 + Docker artifact。
**对口**：ACM TOMACS（专收仿真软件）、《系统仿真学报》、IEEE ICC/GLOBECOM workshop。

### 方向 B — DRL 路由对比（最热，需补环境封装）
**主张**：在快速可复现的 DES 环境上系统对比最短时延 / 负载感知 / DRL 路由。
**实验**：
- 封装 gym 环境（状态=拓扑+队列+利用率，动作=下一跳，奖励=−时延−丢包）。
- 基线：Dijkstra（最短时延）、负载感知、Q-learning / DQN / PPO。
- 指标：端到端时延、丢包率、吞吐、切换次数，随负载强度（ρ=0.3→0.95）与星座规模变化。
- 消融：有无切换丢包、有无 QoS。
**对口**：IEEE ICC/GLOBECOM 卫星通信 workshop、AIAA ICSSS、《航空学报》《计算机应用》。

### 方向 C — 真实数据验证（补可信度，对标 eoverse）
**主张**：仿真时延/吞吐与真实 Starlink 测量对账。
**实验**：
- 采集真实 Starlink 时延/吞吐（公开数据集或自测），与 SGP4 + RF 链路预算仿真在同时刻、同几何下对比。
- 降雨场景：用真实雨强（天气 API）驱动 ITU-R 雨衰，对账丢包/吞吐衰减。
**对口**：TMA（网络测量分析）、IEEE Network、测量类 workshop。

### 方向 D — 数字孪生运控平台（叙事价值高）
**主张**：墙钟驱动、真实 TLE + AIS 流入的实时数字孪生仿真。
**实验**：孪生时钟漂移、断线重对齐、真实船迹 + 真实星座的实时渲染保真度、DES 在真实拓扑上的守恒性。
**对口**：《系统仿真学报》、数字孪生 / 空天地一体化专刊。

### 方向 E — 教育（性价比最高的副线）
打包 2–3 个自带理论答案的实验（时延对账 / M/D/1 拥塞 / 切换丢包 / QoS 对比）→ 虚拟仿真实验教学项目、实验类期刊、挑战杯 / 互联网+。对接哈工大紫丁香学生卫星资源可显著提升分量。

---

## 5. 工程改动 / 升级清单（按优先级）

**P0（学术门槛，必做）**
1. **gym 环境封装**：`packet_sim` 的 `sync_topology/sync_flows/advance/snapshot` 包成标准 `gym.Env`（reset/step/observation/reward），附 DRL 基线脚本（Dijkstra + DQN）。约 1–2 周。
2. **真实测量对账模块**：采集/导入 Starlink 时延吞吐数据，写对账脚本与误差图表；接天气 API 驱动雨衰。约 2–3 周。
3. **实验编排框架**：批量跑（规模 × 负载 × 路由算法 × 种子）+ 结果落盘 + matplotlib 出图，固定种子可复现。约 1 周。

**P1（竞争力）**
4. **规模扩展至 4000+ 星**：路由重算与链路管理优化 + profiling，对标 eoverse 5442 星。
5. **路由算法可插拔**：把反向 Dijkstra 抽成 `RoutingPolicy` 接口（最短时延 / 负载感知 / RL），便于对比实验。
6. **天气数据融合**：OpenWeatherMap API → 地面站雨强（eoverse 已有，补齐）。

**P2（锦上添花）**
7. **artifact 打包**：Docker + 一键复现脚本 + 数据 DOI（Zenodo），满足会议 artifact 评审。
8. **英文文档与引用规范**：README/CITATION.cff，方便他人引用。

---

## 6. 发表路径与时间线

| 阶段 | 时间 | 产出 | 目标 |
|---|---|---|---|
| 近期 | 本学期 | 方向 A 工具论文 + 方向 E 实验包 | ACM TOMACS / 《系统仿真学报》投稿；挑战杯 / 互联网+ |
| 中期 | 3–6 月 | 方向 B DRL 路由对比（P0 完成后） | IEEE ICC/GLOBECOM workshop / AIAA ICSSS |
| 长期 | 6–12 月 | 方向 C 真实验证 + 方向 D 孪生 | TMA / IEEE Network / 核心期刊 |

**首篇建议**：方向 A（工具论文）风险最低、最贴合现有资产——"经理论对账的轻量实时 LEO 仿真器 + DRL 接口 + 3D 可视化"是清晰且可辩护的贡献，eoverse 重型无 DRL 无可视化、ns-3 慢、Hypatia 无实时，差异化明确。方向 B 紧随其后，复用同一环境。

---

## 7. 风险与对策

- **与 eoverse 撞车**：避免正面比规模/精度，主打"轻量实时 + DRL 接口 + 可视化 + 理论对账"组合拳；论文中明确引用并对比。
- **测量数据获取**：若无法自测 Starlink，先用公开测量数据集（文献多有）做对账，降低门槛。
- **单人开发瓶颈**：优先做 P0 中"封装 + 对账"两项高杠杆改动，规模扩展（P1）可后置。
- **可信度**：所有实验固定种子、附对账理论值、开源 artifact——这是审稿人最看重的。

---

## 参考来源

- [eoverse: A Real-time Simulation Platform for Large LEO Satellite Mega-Constellations (arXiv 2406.11366)](http://arxiv.org/html/2406.11366v1)
- [A Data-Driven Simulator for Low-Earth-Orbit Satellite Internet (MDPI)](https://www.mdpi.com/1999-5903/17/7/278)
- [Trace-driven Path Emulation of Satellite Networks (arXiv 2510.27027)](https://arxiv.org/html/2510.27027v1)
- [An eBPF-Based Trace-Driven Emulation Method (arXiv 2408.15581)](https://arxiv.org/html/2408.15581v1)
- [低轨卫星网络中基于任务优先级的智能算力路由方法（航空学报）](https://hkxb.buaa.edu.cn/CN/10.7527/S1000-6893.2026.33624)
- [SDRP-DQL：基于双重深度Q学习的卫星分布式路由协议](https://m.ebiotrade.com/newsf/2026-1/20260130185606796.htm)
- [基于缓存与深度强化学习的星间激光链路动态路由算法](http://journal.ucas.ac.cn/CN/abstract/abstract13506.shtml)
- [低轨卫星网络中基于深度强化学习的航空器任务卸载策略（计算机科学）](https://www.jsjkx.com/CN/10.11896/jsjkx.250200092)
- [Software defined satellite networks: A survey](https://m.zhangqiaokeyan.com/academic-journal-cn_digitization-user_thesis/02012146313771.html)
- [低轨卫星网络安全问题及防御技术综述（电子与信息学报）](https://jeit.ac.cn/cn/article/doi/10.11999/JEIT240957)
- [Satellite Open Source 项目汇总（GitHub）](https://github.com/jwwthu/Satellite-Open-Source/blob/main/README.md)

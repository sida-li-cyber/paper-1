# 论文定位分析：投稿 TOMACS / 系统仿真学报

> 日期：2026-07-31 · 对象：空天海网络可视化实时交互仿真演示系统
> 目标期刊：ACM TOMACS（工具/方法论文）/ 系统仿真学报（仿真系统类）

---

## 一、系统现有优势（应体现的创新点）

### 1. 实时交互性（核心差异化）

现有 LEO 仿真器（xeoverse、Hypatia、StarryNet、DSNS）要么是离线
批处理（ns-3/DES），要么是实时但无交互（xeoverse 只跑固定脚本）。
本平台是唯一同时具备：

- 实时执行（5 Hz DES tick，前端 60fps CesiumJS 插值渲染）
- 用户交互控制（暂停/加速/时间线拖拽/注入文件传输/切换路由策略）
- 三层解耦（仿真频率 ≠ 推送频率 ≠ 渲染频率）

**论文表述**：real-time interactive simulation with decoupled
frequency layers, enabling human-in-the-loop experimentation.

### 2. 包级仿真 + 理论验证

不是"拍指标"而是真正跑数据包：heapq DES + 存储转发 + FIFO 队列 +
QoS 优先级 + ARQ 文件传输。且经过 M/D/1 排队论验证（误差 3.7%）、
逐跳传播验证（误差 0.01%）、包守恒精确验证。

**论文表述**：packet-level discrete-event simulation validated against
queueing theory (M/D/1 sojourn time) with exact packet conservation.

### 3. Starlink 实测对账（实证可信度）

用 Starlink-on-the-Road（TMA 2024）15237 条 iperf + 1190 条 ping
实测数据做链路预算对账：

- 物理容量模型（BW × MODCOD_eff × UTIL_FRACTION，唯一标定常数）
- abs 中位误差 18.2%，within-20% 53%，有符号中位 +3.1%（无偏）
- 标定/验证分离（held-out 22.4%）
- 真实 TLE 几何验证（5501 星 SGP4，与合成几何偏差为零）
- DWD 降水对齐（晴/雨分组，模型正确预测零衰减）

**论文表述**：validated against 16K+ real Starlink measurements with
honest error reporting, calibration/validation separation, and real
orbital geometry confirmation.

### 4. DRL 路由接口（学术扩展性）

gym 兼容环境封装（SatNetRoutingEnv）+ 结构化动作掩码 + 可插拔策略
（Dijkstra/LoadAware/TablePolicy）+ 确定性可复现实验。虽然当前只有
表格 Q-learning 预实验，但框架已为 DQN/PPO 铺好路。

### 5. 千星级规模 + 轻量部署

1584 星 34 ticks/s（16× 实时），4032 星 78 ticks/s；纯 Python 无
C++ 依赖；单机笔记本可跑（对比 xeoverse 需 26 核 64GB）。

### 6. 可视化 + 数字孪生模式

CesiumJS 3D 地球 + 链路/包/文件传输动画 + 仿真/实时孪生双模式 +
AIS 船舶接入。学术文献中极少有仿真器自带生产级可视化。

---

## 二、系统不足（审稿人会攻击的点）

### 致命级（必须堵）

| # | 不足 | 现状 | 堵法 |
|---|------|------|------|
| 1 | DRL 实验是玩具规模 | 6 星单环、表格 Q、3 种子 | 阶段四：百星级 + DQN/PPO + 5 种子 CI |
| 2 | 无与现有仿真器的直接对比 | 只有自洽验证 | 加 Hypatia/ns-3 对比实验或引用文献数据 |
| 3 | 吞吐 p90 误差 110%（重尾） | 低吞吐事件未建模 | 论文诚实报告 + 归因分析（调度/共享） |

### 重要级（应补）

| # | 不足 | 现状 | 堵法 |
|---|------|------|------|
| 4 | 无动态拓扑（handover） | RL env 是 StaticScenario | 加 handover 场景或列为 future work |
| 5 | 无多星座对比 | 只有 Starlink shell-1 | 加 Kuiper/Telesat 参数（纯配置） |
| 6 | 降雨验证受限于小雨 | 最大 5.5 mm/h | 列为 limitation + 引文献重雨数据 |
| 7 | 前端无自动化测试 | 只有 node --check | 加 Playwright/Puppeteer 截图回归 |

### 可接受级（列为 limitation）

| # | 不足 | 说明 |
|---|------|------|
| 8 | 纯 Python 性能上限 | 对比 ns-3 C++ 是设计取舍（轻量/可扩展） |
| 9 | 无 TCP 协议栈 | 包级仿真用 UDP-like 简化；聚焦网络层 |
| 10 | 单人开发 | 代码量 ~5000 行核心，可维护但无社区 |

---

## 三、优化方向（按投稿优先级排序）

### 短期（投稿前必做，1-2 周）

1. **DRL 成熟化**（阶段四）：百星级 Walker-δ + DQN/PPO + k-shortest
   基线 + 5 种子 CI + 消融 + 泛化测试。这是 Direction B（DRL 路由论文）
   的地基，也是工具论文"扩展性演示"的关键证据。

2. **复现打包**（阶段五）：Dockerfile + requirements.txt + Zenodo DOI +
   硬件规格。TOMACS 强烈鼓励 artifact availability。

3. **Threats to Validity 章节**：系统枚举局限（合成几何已验证无偏差、
   降雨限于小雨、无 TCP 栈、单人开发边界）。

### 中期（增强竞争力，2-4 周）

4. **与 xeoverse 定量对比**：同规模（1584 星）同负载下的 ticks/s、
   内存、时延/丢包指标对比。xeoverse 论文有公开数据可引用。

5. **动态拓扑场景**：在 RL env 中加 handover（每 5 分钟切换服务卫星），
   测试 DRL 在拓扑变化下的适应性。这是审稿人最可能要求的实验。

6. **多星座配置**：Kuiper（1156 星/51.9°）、Telesat（1671 星/多壳层）
   参数化运行，证明平台通用性。

### 长期（第二篇论文）

7. **Direction B 独立成文**：DRL 路由对比实验（DQN vs PPO vs
   k-shortest vs ECMP），多规模/多负载/多拓扑，泛化测试。
   目标：IEEE/ACM Trans. on Networking 或 INFOCOM workshop。

8. **数字孪生闭环**：接入真实 Starlink 测量流（ping/iperf 实时），
   仿真预测 vs 实测的在线偏差监控。

---

## 四、投稿策略

### 方向 A：工具论文（首篇，推荐先投）

**目标**：ACM TOMACS 或 系统仿真学报

**标题建议**：
- EN: "A Real-Time Interactive Packet-Level Simulation Platform for
  LEO Mega-Constellation Networks: Design, Validation, and DRL Integration"
- CN: "面向低轨巨型星座的实时交互包级仿真平台设计与验证"

**结构**（TOMACS 25-35 页）：
1. Introduction（问题 + 贡献列表）
2. Related Work（xeoverse/Hypatia/StarryNet/DSNS 对比表）
3. Architecture（三层解耦 + DES + 协议 + 前端）
4. Orbital & RF Fidelity（SGP4 + link budget + DVB-S2 MODCOD）
5. Validation（Starlink 对账 + 几何验证 + 降雨 + 排队论）
6. DRL Integration（gym env + 预实验 + 扩展性）
7. Scalability（72→4032 星 benchmark + 资源占用）
8. Discussion / Threats to Validity
9. Conclusion

**核心贡献声明**（3-4 条）：
1. 首个同时具备实时执行、交互控制、包级仿真的 LEO 网络开源平台
2. 基于 16K+ Starlink 实测的诚实验证方法论（物理模型 + 标定/验证分离）
3. gym 兼容 DRL 接口 + 结构化动作掩码，支持在线路由学习
4. 轻量部署（纯 Python，笔记本级硬件，16× 实时）

### 方向 B：DRL 路由论文（第二篇）

**目标**：Computer Networks / IEEE TNSM / 通信学报

**前提**：阶段四完成（百星级 DQN/PPO + 强基线 + 统计严谨）

---

## 五、与竞品对比表（论文 Related Work 用）

| 特性 | 本平台 | xeoverse | Hypatia | StarryNet | DSNS |
|------|--------|----------|---------|-----------|------|
| 仿真类型 | 包级 DES | Mininet 仿真 | ns-3 DES | Mininet | 事件驱动 |
| 实时执行 | 5 Hz | 实时 | 离线 | 实时 | 离线 |
| 交互控制 | 全交互 | 无 | 无 | 无 | 无 |
| 可视化 | CesiumJS 3D | 无 | 无 | 简单 | 无 |
| DRL 接口 | gym 原生 | 无 | 无 | 无 | 无 |
| 最大规模 | 4032 星 | 5442 星 | ~100 星 | ~100 星 | 50688 节点 |
| 硬件需求 | 笔记本 | 26 核 64GB | 工作站 | 服务器 | 服务器 |
| 实测验证 | Starlink 16K | Starlink 吞吐 | 无 | 无 | 无 |
| 语言 | Python | Python/C | C++ | Python | Python |
| 开源 | GitHub | GitHub | GitHub | GitHub | GitHub |

---

## 六、风险评估

| 风险 | 影响 | 缓解 |
|------|------|------|
| torch 安装/算力不足 | 阶段四受阻 | CPU-only torch；百星级训练 ~30min 可接受 |
| TOMACS 审稿要求 ns-3 对比 | 需额外工作 | 引用 xeoverse 公开数据 + 定性对比 |
| 审稿人质疑 18% 误差偏高 | 可信度 | 诚实报告 + 对比 eoverse 16% + 归因分析 |
| 单人开发可信度 | 审稿偏见 | 完整复现 artifact + 代码质量 + 测试覆盖 |

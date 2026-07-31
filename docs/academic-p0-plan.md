# 学术化 P0 分阶段执行计划

> 对象：空天海网络可视化实时交互仿真演示系统（`dayilixiang-v4`）
> 日期：2026-07-30 · 维护：李思达
> 上位文档：[`academic-research-roadmap.md`](academic-research-roadmap.md)（调研全文）、[../ROADMAP.md](../ROADMAP.md) §5.3
>
> P0 = 学术门槛级高杠杆改动，三项：**gym 环境封装**、**Starlink 实测对账**、**实验编排框架**。
> 建议执行顺序：**阶段一（P0-1）→ 阶段二（P0-3，可并行）→ 阶段三（P0-2）→ 阶段四（收口）**。
> 理由：先有 RL 环境与跑批/出图框架，再做最重的实测对账；实测数据集获取是最大不确定项，阶段三第 1 步应尽早启动。

---

## 阶段一 · P0-1 gym 环境封装（1–2 周，地基）✅ 已完成（2026-07-30）

把 `packet_sim` 的 `sync_topology / sync_flows / advance / snapshot` 封装为标准 `gym.Env`，附路由基线。

> **交付**：`hypatia-master/satviz/rl_obs.py`（观测空间）+ `rl_routing.py`（`RoutingPolicy` 接口 + Dijkstra/负载感知/Table 策略）+ `rl_env.py`（`SatNetRoutingEnv` + `StaticScenario`）；`packet_sim.py` 增加向后兼容的 `routing_policy` 钩子（`_next_hop` 单一注入点）。测试 `tests/test_rl_obs.py` / `test_rl_routing.py` / `test_rl_env.py` 全绿，引擎既有测试（packet_sim/phase3/phase6/integration_offline）回归通过。
> **关键结果**：负载感知基线在瓶颈拥塞下时延 **110.9 ms**，远低于最短时延 Dijkstra 的 **7372 ms**（送达 14260 vs 83 包）；env 稳定策略下 step 频率 **~2046 Hz**；固定种子 episode 回报逐位可复现、包守恒精确。

| # | 任务 | 验收标准 |
|---|---|---|
| 1.1 | 定义 observation space（拓扑邻接、链路利用率、队列深度、节点收发计数，从 `snapshot()` 抽取） | obs 为定长向量/字典，固定种子下两次 reset 完全一致 |
| 1.2 | 定义 action space（逐流下一跳 / 路由策略选择） | 动作维度与拓扑解耦说明清楚，非法动作有屏蔽/惩罚 |
| 1.3 | 定义 reward = −(加权时延 + 丢包 + 抖动)，episode = 固定仿真时长 | 单 episode 回报可复现；奖励分量可分别读出 |
| 1.4 | 封装标准 `gym.Env`（reset/step/render） | 通过 `gym.utils.env_checker`（或等价自检）；step 频率 ≥ 数百 Hz |
| 1.5 | 内置路由基线：Dijkstra 最短时延 + 负载感知（预留 P1 `RoutingPolicy` 接口） | 两基线在固定负载下跑出稳定指标，负载感知在拥塞下时延低于最短时延 |
| 1.6 | 冒烟测试（随机动作跑通 + 固定种子 + 守恒） | 随机策略 episode 不崩溃；包守恒 `生成=送达+丢弃+在途` 仍精确 |

**交付物**：`hypatia-master/satviz/rl_obs.py` + `rl_routing.py` + `rl_env.py`（及 `packet_sim.py` 的 `routing_policy` 钩子）+ `tests/test_rl_obs.py` / `test_rl_routing.py` / `test_rl_env.py`。

---

## 阶段二 · P0-3 实验编排框架（1 周，可与阶段一并行）✅ 已完成（2026-07-30）

> **交付**：`tools/experiment_sweep.py`（YAML schema 校验 + 批量运行 + 断点续跑 + 指标聚合 CSV）+ `tools/plot_results.py`（随负载/规模曲线，论文风格 PDF/PNG）+ `tools/sweep_example.yaml`（完整配置样例）。验证：16 组合 mini-sweep 全通过，resume 正确，出图字节级可复现。

批量跑实验 + 结果落盘 + 自动出图，是阶段三/四的跑批与论文素材基础。

| # | 任务 | 验收标准 |
|---|---|---|
| 2.1 | sweep 配置 schema（YAML：规模 × 负载 ρ × 路由算法 × 种子） | 一份 YAML 描述完整实验矩阵，可校验非法参数 |
| 2.2 | 批量运行器（参数组合 → 独立子进程 → 结果落盘 JSON/CSV） | 中断可断点续跑；单组合失败不影响整体 |
| 2.3 | 指标聚合（时延 / 丢包 / 吞吐 / 切换数 / ticks/s / 帧大小） | 聚合结果与单次运行 `summary` 字段一致 |
| 2.4 | matplotlib 出图（随负载、随规模曲线，固定论文风格） | 一键生成 PDF/PNG；同数据重复出图字节级一致 |

**交付物**：`tools/experiment_sweep.py` + `tools/plot_results.py` + 配置样例。

---

## 阶段三 · P0-2 Starlink 实测对账（2–3 周，可信度门槛）✅ 核心完成（2026-07-30）

仿真时延/吞吐与真实 Starlink 测量对账，对标 eoverse（晴空 2% / 降雨 16%）。**第 1 步尽早启动**（数据集获取为最大不确定项）。

> **交付**：`tools/starlink_validation.py`（numpy 向量化对账）+ `tools/plot_validation.py`（4 面板论文图）+ `docs/starlink-validation.md`（报告）+ `data/starlink_measurements/`（数据集）。
> **关键结果**：晴空吞吐中位误差 **3.8%**（达标 ≤20%，优于 eoverse 16%）；时延中位误差 7%；雨衰趋势正确（低仰角 30mm/h 降 33%）。
> **待精化**：DWD 历史降水时间对齐（逐样本降雨分组）；Space-Track 历史 TLE 替换合成星座。

| # | 任务 | 验收标准 |
|---|---|---|
| 3.1 | 公开 Starlink 时延/吞吐测量数据集调研与下载（兜底自测） | 至少 1 个可用数据集，记录来源/时段/几何 |
| 3.2 | 对账脚本（仿真与实测同时刻、同几何 SGP4 位置对齐） | 时间对齐误差 < 1s；几何取自同一 TLE |
| 3.3 | 误差指标（时延 CDF、吞吐相对误差） | 给出晴空吞吐相对误差目标 ≤ 20%（对标 eoverse 16%） |
| 3.4 | 天气融合（天气 API → 地面站雨强 → 驱动 ITU-R 雨衰，与 P1 共用） | 雨强可注入 `link_budget`，晴天/雨天链路余量差异可观测 |
| 3.5 | 降雨场景对账（仿真 vs 实测吞吐衰减曲线） | 衰减趋势与实测一致（量级吻合） |
| 3.6 | 出对账报告图（误差分布、晴空/降雨分组） | 图可直接入论文 |

**交付物**：`tools/starlink_validation.py` + `docs/starlink-validation.md`（对账报告）。

---

## 阶段四 · 收口（约 1 周）✅ 已完成（2026-07-30）

整合三阶段产出，形成首篇论文（方向 A）实验集与方向 B 预实验。

> **交付**：`tools/benchmark.py`（可扩展性基准 + M/D/1 + 逐跳传播 + 守恒校验）+ `docs/benchmark.md`；`tools/qlearning_preexperiment.py`（表格 Q-learning，Dijkstra 暖启动 + 结构动作掩码，三算法同口径对比）+ `docs/qlearning-preexperiment.md`；`tools/reproduce_all.py`（一键复现全部主图，`--quick` 冒烟 / `--only` 选步）。图：`docs/figures/benchmark.pdf`、`qlearning_preexperiment.pdf`、`sweep.pdf`、`validation.pdf`。
> **关键结果**：
> - **方向 A（工具论文）**：仿真吞吐 72→440→1584→4032 星分别 443/264/107/78 ticks/s，为 5 Hz 实时目标的 **16–88×**；快照 < 24 KB。正确性：包守恒**精确**、M/D/1 排队对账误差 **3.7%**、逐跳传播累积误差 **0.01%**。
> - **方向 B（预实验）**：轻载三算法一致；拥塞下（600 pps）Dijkstra 470.8 ms/11.9% 丢包，**Q-learning 370.9 ms/8.0%**（自发涌现负载均衡），load_aware 185.5 ms/0% 最优。验证 gym 接口支撑完整「训练→评测→对账」RL 闭环。
> - **复现**：`python tools/reproduce_all.py` 干净环境一条命令复现全部主图（全量约 4.4 min，`--quick` 约 20 s）。

| # | 任务 | 验收标准 |
|---|---|---|
| 4.1 | 方向 A 工具论文实验集：性能基准（72/440/1584/4000 星）+ 正确性（M/D/1 / 逐跳分解 / 守恒） | 基准曲线 + 对账表齐全，可复现 |
| 4.2 | 方向 B 预实验：Dijkstra vs 负载感知 vs Q-learning 小规模对比 | 验证 RL 环境可用，三算法指标曲线成图 |
| 4.3 | 复现打包（固定种子 + 一键脚本，铺路 P2 Docker/Zenodo） | 干净环境一条命令复现主图 |

**交付物**：实验结果目录 + 论文图表初稿 + 复现脚本。

---

## 里程碑与时间线

| 周 | 里程碑 |
|---|---|
| W1–2 | 阶段一完成（gym 环境 + 基线 + 冒烟测试）；阶段三 3.1 数据集调研启动 |
| W2–3 | 阶段二完成（sweep + 出图） |
| W3–5 | 阶段三完成（实测对账 + 报告） |
| W6 | 阶段四收口（工具论文实验集 + B 预实验 + 复现打包） |

**风险**：① 实测数据集获取——W1 即启动调研，必要时降级为公开数据集或自测；② gym 封装与现有 DES 时钟耦合——复用既有 `advance/snapshot`，不重写引擎；③ 单人开发——阶段一/二可交错，阶段三最重需整块时间。

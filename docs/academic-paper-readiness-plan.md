# 学术化 P0.5 · 论文级严谨化分阶段计划

> 对象：空天海网络可视化实时交互仿真演示系统（`dayilixiang-v4`）
> 日期：2026-07-30 · 维护：李思达
> 上位文档：[`academic-p0-plan.md`](academic-p0-plan.md)（P0 四阶段已完成）、[`academic-research-roadmap.md`](academic-research-roadmap.md)、[../ROADMAP.md](../ROADMAP.md) §5.3
>
> **定位**：P0 解决了"能跑通、有对账、可复现"；P0.5 解决"**审稿人攻不破**"。把现有实验从
> "内部自洽的演示"提升到"可经同行评审的实证"。这是方向 A 工具论文与方向 C 验证论文
> 投稿前的**必经门槛**，不是锦上添花。
>
> **核心判断（差距诊断）**：当前最值钱的实证资产——Starlink 对账——存在方法论软肋：
> ① 容量用全局常数 `BASE_CAP_BPS` 拟合，"晴空吞吐中位误差 3.8%" 部分是调参产物；
> ② 该 3.8% 是**有符号**中位，而 `abs` 中位 19.8%、p90 高达 96%、仅 50.5% 样本落在 ±20%；
> ③ 几何用**合成** Walker-δ 而非测量时刻真实 TLE；④ 降雨验证只是模型注入自洽，未对实测。
> DRL 预实验则为玩具规模（6 星单环、表格 Q、3 种子、无泛化）。本计划逐项堵漏。

---

## 阶段一 · 验证保真度（最致命，优先）✅ 已完成（2026-07-30）

把"调参命中中位"改造成"物理模型预测 + 诚实报告分布 + 标定/验证分离"。

> **交付**：`starlink_validation.py` 增 `compute_capacity_mbps` + `--capacity-model
> {physical,calibrated}` + `--util-fraction`（物理模型 = BW×MODCOD_eff×UTIL_FRACTION，
> 唯一标定常数；旧平钳保留为对照）；`throughput_errors` 增 abs p10/median/p90/mean +
> within-10/20/50% + 有符号 IQR；新增 `tools/validation_sensitivity.py`（常数敏感性
> 扫描 + 标定/验证分离 + 三联图）；`plot_validation.py` 面板 (d) 改物理模型。
> **关键结果（诚实）**：物理模型晴空吞吐 **abs 中位 18.2%**（达标 ≤20%）、within-20
> 53.3%、within-50 79.8%、有符号中位 +3.1%（几乎无偏）、p90 110%（重尾=低吞吐事件
> 未建模）。敏感性：吞吐 abs 中位在 u≈0.20–0.225 取**宽浅极小**（robust 但不可尖锐
> 辨识）；时延 overhead 极小 50–55ms（合文献）。标定/验证分离：前半标定拟合 u=0.22，
> held-out 验证 abs 中位 22.4%（默认 u=0.20 为 19.5%）→ 论文应报 ~20% 而非标定集 16%。
> 对照旧平钳 abs 中位 21.5%——物理模型略优且保留仰角/降雨依赖（25°/30mmh 容量 −83%）。

| # | 任务 | 验收标准 |
|---|---|---|
| 1.1 | 容量模型物理化：`starlink_validation.py` 的全局 `BASE_CAP_BPS` 常数替换为逐样本调用 `link_budget.py`（FSPL + DVB-S2 MODCOD，由仰角/几何驱动）算真实下行容量 | 不再有"一个常数对齐全局"；容量随仰角/几何变化；保留常数法为对照开关 |
| 1.2 | 常数敏感性分析：扫描关键常数（`LATENCY_OVERHEAD_MS`、系统增益/容量参考），输出误差指标对常数的响应曲线/曲面 | 敏感性图入论文；明确结论对哪个常数敏感、稳健区间多大 |
| 1.3 | 完整误差分布报告：从"只报有符号中位"改为 abs 中位 / p10 / p90 / within-X% 全报 + 误差 CDF | 图表诚实展示离散度；论文不再仅以 3.8% 单点立论 |
| 1.4 | 标定/验证分离：用数据的一个子集（或一个数据集）标定常数，独立子集验证 | 报告 held-out 验证误差；杜绝"同数据既调又验" |

**交付物**：改造后的 `tools/starlink_validation.py` + `tools/plot_validation.py`（增敏感性/分布面板）+ 更新 `docs/starlink-validation.md`。

**验收（总）**：物理容量模型下晴空吞吐 abs 中位误差给出诚实数值（目标仍 ≤20%，若退化则分析归因——是模型缺陷还是几何失真）；敏感性曲面 + 误差分布 + held-out 验证三图齐全。

---

## 阶段二 · 几何真实性（真实 TLE 对齐）✅ 已完成（2026-07-30）

合成星座的仰角/服务卫星/多普勒几何是近似的，时延对得上可能含巧合。

> **交付**：`tools/fetch_historical_tle.py`（Space-Track gp_history API 下载器）+
> `tools/real_geometry.py`（SGP4 SatrecArray 全向量化批量传播）+
> `starlink_validation.py --geometry real --tle-file`。
> TLE 数据：5501 星 × 5 历元（14 天间隔），`data/tle_archive/starlink_2024-01_2024-03.tle`。
> **关键结果**：真实 TLE 与合成 Walker-delta 对账指标**完全一致**（吞吐 abs
> 中位 18.18% vs 18.18%，within-20 53.27% vs 53.27%；时延 diff 中位 3.89 vs
> 3.84 ms）。合成几何引入的偏差在数值精度内为零——误差主源是容量模型本身，
> 而非轨道几何。详见 [`docs/geometry-validation.md`](geometry-validation.md)。

| # | 任务 | 验收标准 |
|---|---|---|
| 2.1 | 取测量时段（2024-01 至 03）真实 Starlink 历史 TLE（Space-Track 历史查询，或公开归档），替换合成 Walker-δ | 对账几何来自真实星座；记录 TLE 来源/时段/星数 |
| 2.2 | SGP4 位置对齐到每条测量的时刻（复用阶段 8 `ephemeris.py`） | 时间对齐误差 < 1s；仰角/多普勒由真实轨道导出 |
| 2.3 | 真实 vs 合成几何对账对比 | 报告几何替换前后误差变化，量化合成几何带来的偏差 |

**交付物**：TLE 获取脚本（历史归档）+ 对账脚本接真实几何 + 对比表。

**风险**：Space-Track 历史 TLE 需账号且可能受限；备选公开 TLE 归档或 Celestrak 历史快照。若完全不可得，明确列为 limitation 并做合成几何的仰角扰动敏感性分析作为退路。

---

## 阶段三 · 降雨对账实证 ✅ 已完成（2026-07-31）

把"模型注入自洽"升级为"与真实雨天测量对比"。

> **交付**：`tools/rain_validation.py`（DWD 03987 站 10 分钟降水对齐 + 晴/雨
> 分组对账 + 散点图）；`docs/rain-validation.md`；`docs/figures/rain_validation.pdf`。
> **关键结果**：测量期仅 3.3% 样本有雨（中位 1.3 mm/h，最大 5.5 mm/h），
> 均为小雨。模型正确预测零衰减（MODCOD 不降档，需 ≥20 mm/h）；实测 -5.2%
> 衰减归因于混杂因素（网络负载/调度）。数据集无大雨事件，重雨衰减路径无法
> 实证验证——列为 limitation。晴/雨分组 abs 误差一致（18.1% vs 18.9%），
> 模型未过度预测雨衰。详见 [`docs/rain-validation.md`](rain-validation.md)。

| # | 任务 | 验收标准 |
|---|---|---|
| 3.1 | DWD（德国气象局）Osnabrück 10 分钟降水观测，逐样本时间对齐到 ping/iperf 记录 | 每条测量打上晴/雨标签与雨强；对齐误差 < 10 min |
| 3.2 | 晴/雨分组对账：雨样本注入 ITU-R P.838 雨衰（复用阶段 8 `link_budget`），对比实测吞吐衰减 | 雨天分组仿真衰减趋势与实测一致（量级吻合），而非仅模型自洽 |

**交付物**：降水对齐脚本 + 晴雨分组对账图 + 更新验证报告降雨章节。

---

## 阶段四 · DRL 实验成熟化 ✅ 已完成（2026-07-31）

> 结果与复现见 [`drl-stage4-maturation.md`](drl-stage4-maturation.md)：
> 8/16 星环、Dijkstra/DQN/PPO 同口径对比、5 种子 95% CI。拥塞下 DQN 时延降
> 2.7–4.2 倍、丢包清零（结构动作约简到入口卫星 2 动作是关键）。奖励权重消融
> 与训练/测试拓扑泛化列为投稿前可选加强项。

把玩具规模预实验升级为可支撑性能主张的实验。

| # | 任务 | 验收标准 |
|---|---|---|
| 4.1 | 规模扩展：从 6 星单环扩到百星级（复用 `benchmark.py` 的 Walker-δ 拓扑），多流/多业务流量矩阵 | 百星级多负载下 RL 可训练可评测 |
| 4.2 | 强基线：加入已发表 DRL 路由基线（DQN/PPO，需 gymnasium/torch）+ k-shortest / ECMP 经典基线 | 对比含 ≥1 个文献可比的 DRL 基线，不只内部三算法 |
| 4.3 | 统计严谨：≥5 种子置信区间、奖励权重消融、train/test 拓扑或负载泛化测试 | 曲线带 CI；消融表；泛化表（A 训练 B 测试） |

**交付物**：扩展版 RL 实验脚本 + DQN/PPO agent + 带 CI 的对比曲线/消融/泛化表。

**依赖**：gymnasium + torch 安装（清华镜像）；env 已 gym 兼容（P0-1）。

---

## 阶段五 · 复现与统计打包（铺路投稿）🔶 大部分完成（2026-07-31）

> 状态：5.1（`requirements.txt` + Dockerfile）与 5.4（ToV 章节）已完成；
> `reproduce_all.py` 已纳入阶段四 DRL 复现步骤。**5.2 制品已备齐**（`CITATION.cff` /
> `LICENSE` / `data/DATA_LICENSE.md` / `zenodo-metadata.json` /
> `tools/make_zenodo_bundle.py`），仅剩人工网页上传，见 `docs/zenodo-upload-guide.md`；
> 5.3 仅 DRL 对比图带 95% CI， scalability benchmark 图尚缺多次运行误差棒与硬件规格注记。

| # | 任务 | 验收标准 | 状态 |
|---|---|---|---|
| 5.1 | 环境固化：`requirements.txt` + Dockerfile | 干净环境 `docker` 一键复现主图 | ✅ |
| 5.2 | 数据溯源：数据集许可（CC BY-SA）/ 引用 / Zenodo DOI artifact | artifact 可公开获取、可引用 | 🔶 制品已备齐，待人工上传 |
| 5.3 | benchmark 多次运行误差棒 + 硬件规格报告 | 性能图带 CI、注明 CPU/内存 | 🔶 DRL 图已带 CI |
| 5.4 | 论文 threats-to-validity 章节 | 系统枚举局限（合成几何退路、调参边界、规模上限） | ✅ |

**交付物**：Docker + Zenodo artifact + 论文级图表 + ToV 章节。

---

## 里程碑与时间线

| 周 | 里程碑 |
|---|---|
| W1–2 | 阶段一完成（物理容量 + 敏感性 + 分布 + 标定/验证分离）——投稿最低门槛 |
| W3–4 | 阶段二完成（真实 TLE 几何对齐） |
| W5 | 阶段三完成（降雨实证对账） |
| W6–8 | 阶段四完成（DRL 成熟化，依赖 torch 环境） |
| W9 | 阶段五收口（Docker/Zenodo/ToV） |

**优先级原则**：阶段一是发表门槛，必须先做且做透；阶段二/三补可信度；阶段四决定方向 B 能否独立成文；阶段五随投稿节奏推进。阶段一内部 `1.1 物理容量` 是地基（其余三项都建立在它之上）。

**风险**：① 物理容量模型可能使 abs 误差**变大**（诚实结果，需归因分析而非掩盖）；② 历史 TLE 获取受限——备合成几何敏感性退路；③ DQN/PPO 依赖 torch，环境/算力是变量；④ 单人开发——阶段一/二可交错，阶段四最重需整块时间。

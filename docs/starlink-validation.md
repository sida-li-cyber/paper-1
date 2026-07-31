# Starlink 实测对账报告

> 学术化 P0-2（阶段三）· 开始日期 2026-07-30 · 维护：李思达
> 上位文档：[academic-p0-plan.md](academic-p0-plan.md) §阶段三

---

## 1. 数据集调研（任务 3.1）

### 1.1 选用数据集

**Starlink-on-the-Road**（University of Osnabrück, TMA 2024）

| 项目 | 内容 |
|---|---|
| 来源 | https://github.com/sys-uos/Starlink-on-the-Road |
| 论文 | Laniewski et al., "Starlink on the Road: A First Look at Mobile Starlink Performance in Central Europe", TMA 2024 (arXiv:2403.13497) |
| 许可 | CC BY-SA 4.0 |
| 地点 | 德国 Osnabrück 市及周边（52.28°N, 8.05°E；精确 GPS 因隐私移除） |
| 时段 | 2024-01-11 至 2024-03-07（14–15 个测量日） |
| 目标服务器 | 131.173.23.81（Osnabrück 大学，本地地面服务器） |

**ping.csv**（1190 条）：25 s 间隔 ICMP ping，字段含 timestamp_start/end、ping_avg/best/worst/stddev（ms）、packet_loss（%）、average_speed（km/h，0=静止）。
- 全局平均 RTT = **59.1 ms**；静止样本 782 条、移动样本 408 条。

**iperf.csv**（17478 条，113 条空值）：1 s 间隔 iperf3 UDP，字段含 download_mbps / upload_mbps、average_speed。
- 下行均值 **268.2 Mbps**，中位数 **285.9 Mbps**（p10=130, p90=382）；上行均值 18.1 Mbps。

**选用理由**：公开可下载、含时延+吞吐双指标、时间戳精确到秒（可对齐 SGP4 几何）、样本量充足、有同行评审论文背书、CC BY-SA 许可兼容学术发表。

### 1.2 备选 / 补充数据源

| 数据源 | 指标 | 可获取性 | 备注 |
|---|---|---|---|
| Ookla 2025 Global Satellite Broadband Report | 各国季度中位时延/速率 | 仅聚合图表，无原始 CSV | 可做宏观参照 |
| Space-Track.org 历史 GP/TLE | 轨道几何 | 免费注册 API，可查历史 | 精确对齐用 |
| RIPE Atlas（Starlink 接入探针） | RTT/traceroute | 公开 API | 无吞吐 |
| 自测（兜底） | RTT + speedtest | 需 Starlink 终端 | 最后手段 |

### 1.3 本地存放

```
data/starlink_measurements/
├── ping.csv      (117 KB, 1190 rows)
└── iperf.csv     (1.7 MB, 17478 rows)
```

---

## 2. 对账方法（任务 3.2–3.3）

### 2.1 几何对齐

- 地面终端坐标：Osnabrück (52.28°N, 8.05°E, 64 m ASL)。
- 卫星位置：用 SGP4 + Starlink Walker-δ 参数（550 km / 53° / 72 面 × 22 星）生成合成星座；
  若可获取 2024-01 历史 TLE（Space-Track），则用真实轨道替换。
- 时间对齐：每条测量取 timestamp_start（UTC+1 → UTC 转换），对齐误差 < 1 s。
- 可见性：仰角 ≥ 25°（Starlink 终端典型遮罩角）取最高仰角星作服务星。

### 2.2 仿真指标提取

- **时延**：GSL 传播时延 = 2 × d/c（终端↔卫星往返）+ 序列化时延。
  与 ping_avg 对比（实测含终端处理 + 地面路由开销，仿真值应为下界）。
- **吞吐（物理容量模型，P0.5 阶段一）**：
  `capacity = BANDWIDTH_HZ × MODCOD_eff(SNR(仰角, 雨强)) × UTIL_FRACTION`。
  原始单波束频谱容量直接取自 `link_budget` 的 DVB-S2 MODCOD 阶梯，因此
  **仰角/降雨依赖是纯物理的**（高仰角→高 SNR→高阶 MODCOD→高容量；低仰角
  或降雨→降档）。`UTIL_FRACTION`（默认 0.20）是**唯一标定参数**——单用户
  在小区共享/调度/协议开销后实际 realization 的原始波束容量比例。
  - 旧的 `BASE_CAP_BPS=280 Mbps` 全局常数（`min(base_cap, BW×eff)` 平钳）
    保留为 `--capacity-model calibrated` 对照，用于量化平钳 fudge 掩盖了多少。
    平钳模式下容量与仰角/降雨无关（物理被屏蔽），仅用于对比，不再作论文主结果。

### 2.3 误差指标

- 时延：绝对误差 CDF、中位误差、90th 误差。
- 吞吐：相对误差 = (sim − measured) / measured；**同时报告有符号（偏差）与
  绝对（精度）统计**——abs 中位 / p10 / p90 / 均值、within-10/20/50% 占比、
  有符号 IQR。目标：晴空 **abs 中位 ≤ 20%**（对标 eoverse 16%）。
  > 教训：早期仅报「有符号中位误差 3.8%」会掩盖离散度（abs 中位实为 ~19%、
  > p90 ~90%）。论文必须报绝对统计与完整分布。

---

## 3. 天气融合（任务 3.4）

- Osnabrück 2024-01 至 03 降雨数据：DWD（德国气象局）公开 10 分钟降水观测。
- 注入 `link_budget.py` 的 ITU-R P.838 雨衰模型（已有 Phase 8 实现）。
- 对比晴天 / 雨天分组的链路余量差异。

---

## 4. 结果

### 4.1 晴空对账（物理容量模型，全量 1190 ping + 15237 iperf 样本）

**时延**：

| 指标 | 实测中位 | 仿真中位 | 误差 |
|---|---|---|---|
| RTT (ms) | 57.6 | 53.7 | ratio 1.071（仿真低 7%）；diff 中位 3.8 ms，P90 15.1 ms |

**吞吐**（同时报有符号偏差与绝对精度）：

| 指标 | 数值 |
|---|---|
| 实测中位 / 仿真中位 (Mbps) | 291.0 / 300.0 |
| 有符号相对误差 中位 / p10 / p90 | +3.1% / −22.2% / +110.6% |
| 有符号 IQR | 48.8% |
| **绝对相对误差 中位 / p10 / p90 / 均值** | **18.2%** / 3.5% / 110.6% / 65.3% |
| within-10% / 20% / 50% 占比 | 29.9% / **53.3%** / 79.8% |

**结论（诚实版）**：物理容量模型下晴空吞吐 **abs 中位相对误差 18.2%**（达标 ≤20%），
53% 样本落在 ±20% 内、80% 落在 ±50% 内。有符号中位仅 +3.1%（模型整体几乎无偏），
但**离散度大**（p90 达 110%）——重尾来自实测中的低吞吐事件（小区负载、切换中断、
降雨），而晴空几何容量模型无法刻画这些。对照：旧平钳模型（`calibrated`）abs 中位
21.5%、within-20 46%——物理模型略优且保留了仰角/降雨依赖。

> **对标 eoverse**：eoverse 报晴空吞吐误差 2%、降雨 16%，但其「2%」是对**活
> Starlink 吞吐中位**的标定后偏差（同样掩盖离散度）。本平台报绝对中位 18.2%
> 是更严格的口径；若按 eoverse 同口径（有符号中位）则为 +3.1%。

### 4.2 常数敏感性分析（任务 1.2）

用 `tools/validation_sensitivity.py` 扫描两个标定常数，几何只算一次：

- **吞吐 UTIL_FRACTION 扫描**（0.05–0.50）：abs 中位误差在 **u≈0.20–0.225
  处取宽浅极小（16.6%–18.2%）**，两侧单调上升（u=0.10→53%，u=0.30→55%）。
  极小点**宽而浅**→ 结论对常数取值不敏感（robust），但也说明该常数**不能被尖锐
  辨识**（数据噪声主导）。
- **时延 LATENCY_OVERHEAD_MS 扫描**（0–100 ms）：abs 中位误差在 **50–55 ms
  处取极小（~9.5%）**，与文献报道的 40–60 ms 终端/地面开销一致，佐证 50 ms
  取值合理。

### 4.3 标定 / 验证分离（任务 1.4）

iperf 样本按时间前 50%（7634 条）标定、后 50%（7635 条）验证：

- 标定子集拟合得 `UTIL_FRACTION = 0.22`（标定 abs 中位 16.1%）；
- **held-out 验证**：拟合值 u=0.22 → 验证 abs 中位 **22.4%**；默认 u=0.20 →
  **19.5%**。两者接近且默认值略优，说明最优 u 在两个时段间漂移（网络条件变化），
  进一步印证 4.2 的「宽浅极小、不可尖锐辨识」结论。论文应报 held-out 数 ~20%
  而非标定集上的 16%。

### 4.4 降雨衰减（物理模型预测）

物理模型下容量随仰角/雨强（`UTIL_FRACTION=0.20`，晴空高仰角封顶 300 Mbps）：

| 雨强 (mm/h) | 仰角 25° | 仰角 45° | 仰角 80° |
|---|---|---|---|
| 0 | 150 Mbps | 225 | 300 |
| 5 | 100 | 225 | 300 |
| 15 | 100 | 150 | 225 |
| 30 | 25 | 100 | 225 |

容量对仰角/降雨的依赖比旧平钳模型显著得多：高仰角（80°）在 15 mm/h 内不敏感
（路径短），但低仰角（25°）在 30 mm/h 下从 150 跌到 25 Mbps（−83%），45° 在
30 mm/h 跌到 100 Mbps（−56%）。这正是物理模型相对平钳模型的价值——能复现观测
到的低仰角/大雨深度衰落。趋势与 ITU-R P.838 一致。逐样本降雨分组对账需 DWD
时间对齐雨量（阶段三待做）。

### 4.5 图表

- 四面板论文图 [`docs/figures/validation.pdf`](figures/validation.pdf)：
  (a) 时延 CDF；(b) 吞吐散点（sim vs measured）；(c) 相对误差直方图；
  (d) **物理**雨衰曲线（仰角-容量分雨强族）。
- 敏感性三联图 [`docs/figures/sensitivity.pdf`](figures/sensitivity.pdf)：
  (a) 吞吐对 UTIL_FRACTION 响应；(b) 时延对 overhead 响应；(c) 标定/验证分离曲线。

### 4.6 局限与后续

- **离散度大（p90 ~110%）**：晴空几何容量模型不刻画小区负载 / 切换中断 / 降雨
  瞬时衰减——这是 abs 中位停在 ~18% 而非更低的根本原因，需阶段三降雨实证 +
  负载模型补齐，而非靠标定常数硬压。
- 合成 Walker-δ 星座替代历史 TLE（几何统计等价，非逐星精确）；阶段二 Space-Track
  历史 GP 可精化几何对齐。
- MODCOD 阶梯在晴空高仰角全部封顶最高档（300 Mbps），仰角分辨力主要体现在
  低仰角/降雨；更细的信道模型可提升高仰角区分辨力。

---

## 5. 引用

```bibtex
@inproceedings{laniewski2024starlink,
  title={Starlink on the Road: A First Look at Mobile Starlink Performance in Central Europe},
  author={Laniewski, Dominic and Lanfer, Eric and Beginn, Simon and Dunker, Jan and D{\"u}ckers, Michael and Aschenbruck, Nils},
  booktitle={Proc. of the 8th Network Traffic Measurement and Analysis Conf. (TMA)},
  year={2024}
}
```

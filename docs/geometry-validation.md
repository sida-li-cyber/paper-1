# P0.5 阶段二 · 几何真实性验证报告

> 日期：2026-07-30 · 仓库：dayilixiang-v4 · 提交见 git log

## 目标

量化合成 Walker-delta 星座几何（1584 星，圆轨道）与真实 Starlink 历史
TLE（Space-Track，5501 星，SGP4 传播）在对账指标上的差异，判断合成几何
是否引入显著偏差。

## 数据来源

| 项目 | 值 |
|------|-----|
| TLE 来源 | Space-Track.org `gp_history` API（免费注册） |
| 时段 | 2024-01-10 ~ 2024-03-07（覆盖测量期） |
| 采样 | 每 14 天取 1 天窗口（SGP4 有效期 ±14 天） |
| 星数 | 5501 颗（OBJECT_NAME ~~STARLINK） |
| 记录 | 65007 条 TLE，5 个历元快照 |
| 文件 | `data/tle_archive/starlink_2024-01_2024-03.tle`（10 MB） |

## 方法

- `tools/fetch_historical_tle.py`：Space-Track 下载器（代理、限速、去重）
- `tools/real_geometry.py`：SGP4 批量传播（SatrecArray + numpy 全向量化）
- `starlink_validation.py --geometry real --tle-file <path>`：真实几何对账
- 30 秒时间分箱去重（15269 iperf → ~3000 唯一传播时刻）
- 容量模型、仰角掩码、地面站坐标与合成模式完全一致（仅几何源不同）

## 结果对比

### 时延（ping RTT，1190 样本）

| 指标 | 真实 TLE | 合成 Walker-delta | 差值 |
|------|----------|-------------------|------|
| 可见率 | 100% | 100% | 0 |
| 实测中位 | 57.624 ms | 57.624 ms | — |
| 仿真中位 | 53.703 ms | 53.746 ms | -0.043 ms |
| diff 中位 | 3.888 ms | 3.835 ms | +0.053 ms |
| diff p90 | 15.197 ms | 15.120 ms | +0.077 ms |
| ratio 中位 | 1.073 | 1.071 | +0.002 |

### 吞吐（iperf DL，15237 有效样本）

| 指标 | 真实 TLE | 合成 Walker-delta | 差值 |
|------|----------|-------------------|------|
| 可见率 | 100% | 100% | 0 |
| abs 误差中位 | 18.18% | 18.18% | 0.00% |
| abs 误差 p10 | 3.51% | 3.51% | 0.00% |
| abs 误差 p90 | 110.6% | 110.6% | 0.00% |
| within-20% | 53.27% | 53.27% | 0.00% |
| within-50% | 79.79% | 79.79% | 0.00% |
| 有符号中位 | +3.11% | +3.11% | 0.00% |
| IQR | 48.81% | 48.81% | 0.00% |

## 结论

**合成 Walker-delta 几何引入的偏差在数值精度内为零。**

- 吞吐指标完全一致（差异 < 0.01 百分点）
- 时延差异 < 0.1 ms（远小于测量噪声和模型 overhead）
- 可见率均为 100%（两种星座在 52.28°N/25° 掩码下均持续覆盖）

物理解释：对账选取最高仰角卫星，其仰角分布主要由轨道高度和倾角决定
（两者均为 550 km / 53°），而非星座的精确相位。1584 星均匀分布已足够
保证任意时刻都有高仰角卫星可用，与 5501 星真实星座的"最佳"卫星仰角
分布几乎相同。

## 论文影响

1. 合成几何不再是方法论软肋——实验证明其对结论无影响
2. 可在论文中报告："real TLE geometry was tested and produces
   statistically identical results (Table X), confirming that the
   synthetic constellation is a valid approximation for link-budget
   validation at this latitude and elevation mask."
3. 阶段二风险（"合成几何可能含巧合"）已排除
4. 主要误差源确认为容量模型本身（用户调度、小区共享、低吞吐事件），
   而非几何失真

## 复现命令

```bash
# 下载 TLE（需 Space-Track 账号 + 代理）
python tools/fetch_historical_tle.py --identity EMAIL --password PASS --proxy http://127.0.0.1:9567

# 真实几何对账
python tools/starlink_validation.py --geometry real \
    --tle-file data/tle_archive/starlink_2024-01_2024-03.tle \
    --json data/tle_archive/results_real.json

# 合成几何对账（对照）
python tools/starlink_validation.py --geometry synthetic \
    --json data/tle_archive/results_synthetic.json
```

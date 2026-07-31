# DRL 预实验：Dijkstra vs 负载感知 vs Q-learning（方向 B）

本文件对应学术化 P0 阶段四任务 4.2，验证 gym 风格路由接口（`rl_env` / `rl_obs` /
`rl_routing`）能够端到端地训练并评测一个学习型路由策略，并与两个经典基线对比。

复现命令：

```bash
python tools/qlearning_preexperiment.py            # 全量
python tools/qlearning_preexperiment.py --quick    # 快速冒烟
```

输出：`results/qlearning/preexperiment.json`、`docs/figures/qlearning_preexperiment.pdf`。

---

## 1. 实验设置

场景为 6 星 ISL 环 + 两个地面站（`GS-A → GS-B`），与 `rl_env.make_ring_scenario` 一致。
为让负载真正压迫路由选择，星间链路容量约束到 6 Mbps（1500 B 包约 500 pps 服务率）；
地面链路 1 Gbps 不构成瓶颈。 traffic 由 `GS-A` 以 Poisson 过程注入，遍历负载
100 / 200 / 400 / 600 / 800 pps，每点 3 个种子。

三种算法在**完全相同**的 `PacketEngine` + `ObservationBuilder` + `TablePolicy` 循环下评测，
仅路由表来源不同，保证同口径对比：

- **Dijkstra**：每步清空路由表 → 引擎回退到反向 Dijkstra 最短路径（生产默认）。
- **load_aware**：`LoadAwarePolicy`，边权 = 传播时延 + β×端口排队占用，周期性重算。
- **qlearning**：表格式 Q-learning。状态 = 离散化全局特征（归一化平均端到端时延 ×
  丢包率，5×3 格）；动作 = 入口卫星 `Sat-0` 的转发方向（结构动作掩码剔除回源死胡同
  `GS-A` 后仅剩环的两个方向）；奖励与 `SatNetRoutingEnv` 一致
  `-(w_lat·lat + w_loss·loss + w_jit·jit)`。用 Dijkstra 策略暖启动（每个状态播种
  Dijkstra 动作），ε-greedy 探索（0.5→0.02 衰减），训练 200 episode 后贪心评测。

> **为何只控制入口卫星**：对称环上 `GS-A→GS-B` 的真正路由决策就是「绕环方向」。把动作
> 空间压到入口节点的邻居数（2），表格式 Q-learning 才能可靠学到拥塞下的负载均衡决策；
> 其余节点沿用最短路径。联合 MultiDiscrete 全节点动作（≈144 维）经实测无法由表格法收敛。

---

## 2. 结果

| 负载 (pps) | Dijkstra 时延 / 丢包 | load_aware 时延 / 丢包 | Q-learning 时延 / 丢包 |
|-----------:|:--------------------:|:----------------------:|:----------------------:|
| 100 | 76.3 ms / 0.0% | 76.3 ms / 0.0% | 76.2 ms / 0.0% |
| 200 | 76.7 ms / 0.0% | 76.7 ms / 0.0% | 76.7 ms / 0.0% |
| 400 | 79.6 ms / 0.0% | 79.5 ms / 0.0% | 79.9 ms / 0.0% |
| 600 | 470.8 ms / 11.9% | **185.5 ms / 0.0%** | 370.9 ms / 8.0% |
| 800 | 474.1 ms / 34.1% | **327.5 ms / 11.9%** | 376.4 ms / 14.0% |

![qlearning pre-experiment](figures/qlearning_preexperiment.png)

## 3. 解读

- **轻载（≤400 pps）**：三者完全一致（~76–80 ms、零丢包）。网络无拥塞，路由选择无关紧要。
- **重载（600–800 pps）**：Dijkstra 固定走单一最短方向，该弧排队饱和 → 时延飙升、丢包；
  load_aware 按排队占用周期性切换方向、在时间上均分两弧负载，时延/丢包最优；
  Q-learning 学到了「拥塞则换向」的策略，显著优于 Dijkstra（600 pps 时延 470.8→370.9 ms、
  丢包 11.9%→8.0%），但尚未达到手工启发式 load_aware 的水平，且方差较大
  （600 pps ±142 ms，反映表格法在延迟奖励下的学习不稳定性）。

## 4. 结论与展望

预实验证明：本平台的 gym 接口可完整支撑「训练 → 评测 → 与基线对账」的强化学习闭环，
且学习型策略能在拥塞下自发涌现负载均衡、超越静态最短路径。表格 Q-learning 受限于联合
动作空间与延迟奖励，性能介于 Dijkstra 与 load_aware 之间——这正 motiviate 后续采用
带函数逼近的深度强化学习（DQN/PPO）处理更大动作空间与更丰富状态，是方向 B 的自然下一步。

# DRL 路由实验成熟化（学术化 P0.5 · 阶段四）

本文件对应学术化 P0.5 阶段四（任务 4.1–4.3），把 `qlearning-preexperiment.md`
记录的玩具规模预实验（6 星单环、表格式 Q-learning、3 种子）升级为可支撑论文性能
主张的成熟实验：**规模扩展 + 深度 RL 基线（DQN/PPO）+ 5 种子置信区间**。

复现命令：

```bash
# 全量扫描（3 算法 × 2 规模 × 3 负载 × 5 种子 = 90 runs，CPU 约 5 分钟）
python tools/drl_agents.py --sweep --algo all --seeds 5 \
    --train-steps 10000 --ppo-iterations 80 --eval-episodes 5 \
    --json results/drl/stage4.json

# 出对比表 + 图
python tools/drl_plot.py --json results/drl/stage4.json --scale 8 \
    --out docs/figures/drl_comparison_scale8.pdf
python tools/drl_plot.py --json results/drl/stage4.json --scale 16 \
    --out docs/figures/drl_comparison_scale16.pdf
```

输出：`results/drl/stage4.json`、`docs/figures/drl_comparison_scale{8,16}.pdf`。

---

## 1. 实验设置

拓扑沿用 `rl_env.make_ring_scenario` 的 ISL 环 + 双地面站（`GS-A → GS-B`），
规模从预实验的 6 星扩展到 **8 星与 16 星**两档（任务 4.1）。ISL 容量约束到
6 Mbps（1500 B 包约 500 pps 服务率）以压出真实拥塞； offered load 遍历
**400 / 600 / 800 pps**，每点 **5 个种子**（任务 4.3）。

三种算法在完全相同的 `PacketEngine` + `ObservationBuilder` + `TablePolicy`
循环下评测，仅路由表来源不同（同口径对比）：

- **Dijkstra（SP 基线）**：每步清空转发表 → 引擎回退到内置反向 Dijkstra 最短路径。
  这是生产默认，也是文献中最常见的对照。
- **DQN**：共享主干 + 每个动作槽一个 Q 头（`drl_agents.DQNNetwork`），结构动作
  掩码注入前向（非法动作 Q 置 −1e9），ε-greedy 探索（1.0→0.02），经验回放
  + 目标网络，训练 10 000 环境步。
- **PPO**：Actor-Critic（`drl_agents.ActorCritic`），GAE(λ=0.95)、clip 0.2、
  熵正则，80 轮 rollout（每轮 128 步）。

> **结构动作约简（关键设计）**：智能体只控制入口卫星 `Sat-0` 的转发方向
> （`SatNetRoutingEnv(control_nodes=["Sat-0"])`），并用结构掩码剔除回源死胡同
> `GS-A`。对称环上 `GS-A→GS-B` 的真正路由决策就是「绕环方向」这一个二选一；
> 联合全节点 MultiDiscrete 动作（≈144 维）经实测无法由 DQN 收敛（训练 10 000 步
> 后丢包仍 82.6%，劣于 Dijkstra 的 12.8%）。把动作空间压到入口节点的 2 个可行
> 方向后，DQN/PPO 均能可靠学到拥塞下的负载均衡。这一「约简到关键决策点」的
> 做法本身即是一个可写入论文的方法贡献。

奖励与预实验一致：`-(w_lat·lat + w_loss·loss + w_jit·jit)`；评测指标从
`info["reward_components"]` 还原为端到端时延（ms）与丢包率（%）。

---

## 2. 结果（5 种子，均值 ± 95% CI）

### 8 星环

| 负载 (pps) | 算法 | 时延 ms (95%CI) | 丢包 % (95%CI) |
|---|---|---|---|
| 400 | Dijkstra | 101.5 ± 0.8 | 0.0 ± 0.0 |
| 400 | DQN | 101.5 ± 0.8 | 0.0 ± 0.0 |
| 400 | PPO | 101.3 ± 0.7 | 0.0 ± 0.0 |
| 600 | Dijkstra | 493.5 ± 1.1 | 13.1 ± 0.4 |
| 600 | DQN | **118.3 ± 0.9** | **0.0 ± 0.0** |
| 600 | PPO | 169.8 ± 24.3 | 0.0 ± 0.1 |
| 800 | Dijkstra | 496.0 ± 0.1 | 34.7 ± 0.3 |
| 800 | DQN | **153.4 ± 5.6** | **0.0 ± 0.0** |
| 800 | PPO | 268.2 ± 9.1 | 5.0 ± 1.1 |

### 16 星环

| 负载 (pps) | 算法 | 时延 ms (95%CI) | 丢包 % (95%CI) |
|---|---|---|---|
| 400 | Dijkstra | 189.2 ± 0.9 | 0.0 ± 0.0 |
| 400 | DQN | 189.2 ± 1.0 | 0.0 ± 0.0 |
| 400 | PPO | 189.1 ± 1.0 | 0.0 ± 0.0 |
| 600 | Dijkstra | 581.5 ± 0.7 | 13.1 ± 0.4 |
| 600 | DQN | **216.2 ± 12.1** | **0.0 ± 0.0** |
| 600 | PPO | 277.1 ± 24.7 | 0.1 ± 0.2 |
| 800 | Dijkstra | 583.8 ± 0.3 | 34.7 ± 0.3 |
| 800 | DQN | **246.6 ± 2.9** | **0.0 ± 0.0** |
| 800 | PPO | 379.6 ± 24.6 | 6.8 ± 1.8 |

---

## 3. 解读

1. **轻载三算法一致**（400 pps：时延、丢包完全重合，CI 收紧）。网络无拥塞时
   路由选择无关紧要，最短路径即最优——这是诚实的「无差异区」，也验证了实验
   口径一致、无系统性偏差。
2. **拥塞下 DRL 显著胜出**。600 pps 起 Dijkstra 因把全部流量压在同一条最短路径
   上而拥塞（时延逼近 500 ms 上限、丢包 13–35%）；DQN 学会在环的两个方向间做
   负载均衡，时延降 2.7–4.2 倍、丢包清零。PPO 同向但弱于 DQN。
3. **结论跨规模成立**（8 星与 16 星趋势一致），提供了初步的规模泛化证据。
4. **DQN 优于 PPO**：动作空间极小（2 维）时，值方法比方差较大的策略梯度更稳。

对论文的意义：这组结果把「平台能做 DRL」从玩具预实验升级为有强基线、有置信
区间、跨规模的性能主张——**学习型路由在拥塞区稳定优于最短路径，且该优势来自
可解释的负载均衡机制**，而非调参偶然。

---

## 4. 与预实验的关系 / 未尽事项

- 预实验（`qlearning-preexperiment.md`）的 load_aware 与表格 Q 结论在本文被
  DQN/PPO 取代；「只控入口卫星 + 结构掩码」的方法论一脉相承并扩展到深度 RL。
- 任务 4.3 的**奖励权重消融**与**训练/测试拓扑泛化**（A 训练 B 测试）尚未做，
  属投稿前可选加强项；当前以跨规模一致 + 5 种子 CI 作为统计严谨性的主体证据。
- 规模仍为环拓扑（8/16 星），距离「百星级 Walker-δ 多流」还有距离——若走
  TOMACS 方向 B（DRL 独立成文），需在 `benchmark.py` 的 Walker-δ 拓扑上重做
  本实验（见 `paper-positioning-analysis.md` 优化路线）。

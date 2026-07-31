# 数据许可与溯源（Data License & Provenance）

本目录下随软件一并发布的**验证数据集**采用
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)（署名-相同方式共享）许可，
与代码（MIT）分开授权。引用本数据集时请同时注明其**原始来源**（见下）。

## 数据集清单

| 文件 | 内容 | 原始来源 | 原始许可 / 使用条款 |
|---|---|---|---|
| `tle_archive/starlink_2024-01_2024-03.tle` | 5501 颗 Starlink 卫星 × 5 历元历史 TLE（2024-01~03） | [Space-Track.org](https://www.space-track.org/) `gp_history` API | 须遵守 Space-Track 使用条款（免费注册、注明来源） |
| `tle_archive/produkt_zehn_min_rr_20200101_20251231_03987.txt` | DWD 站 03987（Osnabrück）10 分钟降水观测 | [DWD CDC](https://opendata.dwd.de/climate_environment/CDC/) | DWD 开放数据（© DWD，须署名） |
| `tle_archive/dwd_osnabrueck_precip.zip` | 上述 DWD 原始压缩包 | DWD CDC | 同上 |
| `starlink_measurements/iperf.csv` / `ping.csv` | 15,237 条 Starlink 实测 iperf 吞吐 + ping 时延 | 公开 Starlink 性能测量（见论文引用） | 见原始测量论文许可 |
| `starlink_measurements/results_*.json` | 模型-实测对账中间结果 | 本平台生成 | CC BY-SA 4.0 |
| `tle_archive/results_*.json` | 真实/合成几何对账、降雨对账结果 | 本平台生成 | CC BY-SA 4.0 |

## 重要说明

- **TLE 数据非本作者所有**：Space-Track / Celestrak 轨道数据版权归原作者
  （美国太空军 / T.S. Kelso）所有，本仓库仅为科研复现目的 redistribute，
  发布时须保留来源署名。若 Space-Track 条款不允许再分发，请改为在 Zenodo
  元数据中提供**下载脚本 + 获取说明**（`tools/fetch_historical_tle.py`），
  而非直接上传 TLE 原文——见 `docs/zenodo-upload-guide.md` 的合规选项。
- **DWD 数据**须署名 “© Deutscher Wetterdienst (DWD)”。
- 本平台**生成的对账结果 JSON / 图表**为原创，采用 CC BY-SA 4.0。

## 推荐引用格式

> Li, S., & Jiao, J. (2026). *LEO Constellation Real-Time Interactive Simulation
> & Digital-Twin Platform — Validation Datasets* (Version 1.0.0) [Data set].
> Zenodo. https://doi.org/10.5281/zenodo.XXXXXXX  ← 发布后回填真实 DOI

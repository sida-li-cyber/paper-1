# Zenodo 发布指南（阶段五 · 5.2 收口）

本指南把「上传 Zenodo DOI artifact」拆成可机械执行的步骤。全部为**人工网页操作**
（Zenodo 需登录，无法由脚本代办），但元数据与打包已全部备好，你只需「拖文件 + 填表 + 点发布」。

> 前置：已在 `CITATION.cff` / `zenodo-metadata.json` 里把两处 **ORCID 占位符**
> （`0000-0000-0000-0000`）换成真实 ID。ORCID 免费注册：<https://orcid.org>。
> 没有 ORCID 也能发，但学术引用强烈建议有。

---

## 路线选择

| 路线 | 适用 | 优点 | 缺点 |
|---|---|---|---|
| **A. GitHub ↔ Zenodo 关联**（推荐软件用） | 代码已在 GitHub（`academic-leo`） | 每次发 GitHub release 自动归档 + 自动 DOI；版本可追溯 | 仓库须 **public**；只归档代码快照，不含大数据 |
| **B. 手动上传 zip**（数据集必用） | 验证数据集 / 仓库暂不公开 | 完全可控，可传任意文件 | 每版需手动重传 |

**建议组合**：软件走 A（自动 DOI），数据集走 B（手动传 `data` zip）。两个 record 互为
`related_identifiers`（已在 `zenodo-metadata.json` 预留字段）。

---

## 路线 A：GitHub ↔ Zenodo 关联（软件自动 DOI）

1. 打开 <https://zenodo.org>，右上角 **Log in → Log in with GitHub**，授权 Zenodo 读你的仓库。
2. 进入 <https://zenodo.org/account/settings/github/>，在仓库列表里找到
   `sida-li-cyber/academic-leo`，把开关拨到 **On**（仓库必须先是 public）。
3. 在本地打 tag 并推 GitHub release：
   ```bash
   git tag -a v1.0.0 -m "Release v1.0.0: validation-complete platform snapshot"
   git push academic-leo v1.0.0
   ```
   然后到 GitHub 仓库 **Releases → Draft a new release**，选 `v1.0.0`，标题写
   `v1.0.0`，发布。Zenodo 会自动抓取该 tag 的源码归档，生成一个 **version DOI**。
4. 发布后在 Zenodo 个人面板（<https://zenodo.org/me/uploads>）能看到这条 record，
   记下两个 DOI：
   - **Concept DOI**（`10.5281/zenodo.XXXXXXX`）：永远指向最新版，论文正文引用用它。
   - **Version DOI**：指向 v1.0.0 这一具体快照，复现性声明用它。
5. Zenodo 会从 `CITATION.cff` 自动抽取标题/作者/关键词。检查一遍，缺的在网页补。

---

## 路线 B：手动上传数据集 zip

1. 本地打包数据集（约 27 MB，含 TLE / DWD / 实测）：
   ```bash
   python tools/make_zenodo_bundle.py            # 生成 dist/ 下两个 zip
   ```
   若担心 TLE 再分发合规（见下），改用 `--software-only` 只打软件包，数据集仅传
   原创对账结果 + 获取脚本。
2. Zenodo 右上角 **Upload → New upload**。
3. **Files**：拖入 `dist/dayilixiang-v4-data-v1.0.0.zip`（也可把软件 zip 一起拖进来做成单 record）。
4. 按 `zenodo-metadata.json` 逐项填表：
   - Upload type: **Dataset**（若软数合并则选 Software）
   - Title / Description / Version / Publication date：照抄 JSON
   - Creators：`Li, Sida`（HIT Shenzhen，+ORCID）、`Jiao, Jian`（HIT Shenzhen）
   - License: 数据选 **CC BY-SA 4.0**（代码 record 选 MIT）
   - Keywords / Related identifiers / References：照抄 JSON
5. **Publish**（发布后不可删，只能新增版本，所以先点 **Save draft** 自查再发布）。
6. 发布后把真实 DOI 回填到三处：
   - `data/DATA_LICENSE.md` 的引用示例
   - `zenodo-metadata.json` 的 `isPartOf` 占位
   - 论文 Data Availability 章节

---

## TLE 再分发合规（务必先判断）

Space-Track 历史 TLE 版权归原作者（美国太空军 / T.S. Kelso）所有，其使用条款对
**再分发**有限制。发布前二选一：

- **选项 1（稳妥，推荐）**：数据集 zip **不含** `starlink_*.tle` 原文，改为附带
  `tools/fetch_historical_tle.py` + 一段「注册 Space-Track → 运行脚本 → 得到相同 TLE」
  的获取说明。这样 artifact 100% 原创，审稿人仍能精确复现。
  操作：打包前把 `data/tle_archive/starlink_2024-01_2024-03.tle` 临时移出，或给脚本加排除项。
- **选项 2（ convenience）**：直接上传 TLE，并在 `data/DATA_LICENSE.md` 与 Zenodo
  `notes` 字段明确「redistributed for research reproducibility under Space-Track terms,
  © original authors」。风险自担，部分期刊数据政策不接受。

DWD 降水数据为开放数据，可自由再分发，仅需署名 “© DWD”。

---

## 发布后核对清单

- [ ] ORCID 占位符已全部替换为真实 ID
- [ ] 软件 record 有 Concept DOI + Version DOI
- [ ] 数据集 record 有独立 DOI（若分开发布）
- [ ] DOI 已回填 `DATA_LICENSE.md` / `zenodo-metadata.json` / 论文
- [ ] 用无痕浏览器打开 DOI 链接，确认 artifact 公开可下载
- [ ] `docker build -t dayilixiang-v4 . && docker run --rm dayilixiang-v4 python tools/reproduce_all.py --quick` 在干净机器跑通（复现性终检）

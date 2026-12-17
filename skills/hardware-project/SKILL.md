---
name: hardware-project
description: 硬件项目的目录结构、文档分工和仓库维护做法：按统一骨架组织 `docs/`（路线图、待办、决定）、`analysis/`（带日期的过程记录专题）、`hardware/`（design、kicad、procurement、reviews）、`reference/`（原厂规格书与手册，配 `tools/resources.json` 登记哈希并走 Git LFS）、`tools/`（脚本与钩子）和 `.work/`（被忽略的临时实验区）；遵守单点维护与引用校验，把零散文件收进对应位置。只要新建硬件项目、立项搭骨架、整理仓库目录、建待办或决定文件、归档规格书、收拾项目根目录的零散文件，都先读这份。
---

# 硬件项目目录与文档组织

**相关 skill。** 原理图与性能指标见 [kicad-schematic](../kicad-schematic/SKILL.md)，PCB 布局布线见 [kicad-pcb-layout](../kicad-pcb-layout/SKILL.md)，嘉立创供料与下单见 [jlc-order](../jlc-order/SKILL.md)，验收与测试计划见 [test-planning](../test-planning/SKILL.md)。各环节的技术做法只写在对应 skill，这里只规定仓库目录、文档分工、归档与维护钩子。

## 目录骨架

```text
<project-root>/
├── AGENTS.md                  # 长期有效的项目约定、分工、门禁与停下来问人的边界
├── CLAUDE.md                  # 只有一行 @AGENTS.md
├── README.md                  # 项目简介与目录入口
├── .gitignore                 # 忽略 .work/、.venv/、__pycache__/、本机私有配置
├── .gitattributes             # 文本 LF 规范 + reference/、STEP、fab、分析图的 Git LFS 规则
├── .work/                     # 临时文件、试验副本、草稿、缓存（不进 Git）
├── docs/
│   ├── README.md              # 文档入口与维护规则
│   ├── ROADMAP.md             # 阶段、目标、完成标准、当前阶段
│   ├── tasks/                 # 待办与外部等待，一条一个文件 T-XXX.md
│   └── decisions/             # 用户已定、现行有效的决定，一条一个文件 D-XXX.md
├── analysis/
│   ├── README.md              # 专题索引表（链接各专题与对应待办）
│   └── <topic>_YYYY-MM-DD/    # 过程记录：调研、选型比较、仿真、计算、评审记录、首板台前单
├── hardware/
│   ├── README.md              # 硬件总入口与工具版本
│   ├── design/                # 规格确认表、性能指标表、块图、引脚分配、电源树、取值依据
│   ├── kicad/                 # KiCad 工程正本，一块板一个子目录（生成脚本放 <board>/gen/）
│   ├── procurement/           # 采购清单、库存核查证据（smt-check-YYYY-MM-DD/）、下单与 DFM 记录
│   └── reviews/               # 原理图与布局自查表、问题清单、首板验证清单
├── reference/
│   ├── README.md              # 命名与归档规则
│   ├── datasheet/             # 器件规格书原件
│   ├── manual/                # 芯片手册、开发板与仪器用户手册
│   └── misc/                  # 应用笔记、参考原理图、合作者草图、网页快照
└── tools/
    ├── resources.json         # reference/ 下全部跟踪文件的路径、字节数、SHA-256、来源与版本
    ├── archive_datasheet.py   # 规格书归档与登记脚本
    ├── hooks/                 # Git 钩子（pre-commit 及 Git LFS 四个钩子）
    └── maintenance/           # 文档检查脚本（如 check_citations.py）
```

一键生成上述目录、起手文档、钩子和工具脚本用本 skill 自带的 `scripts/init_project.py`（幂等，不覆盖已有文件）。

## 单点维护规则

**每个事实只写在一处，其余地方放链接。** 避免同一份状态或数值在多处漂移：

| 内容 | 唯一正本 | 别处怎么写 |
|---|---|---|
| 阶段目标与当前所处阶段 | `docs/ROADMAP.md` | 链接到 `ROADMAP.md` |
| 待办进度与外部等待 | `docs/tasks/T-XXX.md` | 只链接 `T-XXX`，不抄状态 |
| 用户拍板的决定 | `docs/decisions/D-XXX.md` | 链接到 `D-XXX`（可由 `check_citations.py` 强制核对） |
| 调研、计算、仿真、评审经过 | `analysis/<topic>_YYYY-MM-DD/` | 结论写回现行文档，过程留专题目录并放链接 |
| 电路连线与器件参数 | `hardware/kicad/<board>/` | 设计文档不复述逐脚连线和完整 BOM |
| 规格、接口、指标与取值依据 | `hardware/design/` | 写明出处（规格书页码、公式、决定文件链接） |
| 供料与入库状态 | `hardware/procurement/` | 状态只写采购清单那一页，库存证据留带日期子目录 |
| 原厂资料原件 | `reference/` + `tools/resources.json` | 原件不修改；发现资料有误时在引用它的现行文档写纠正 |

### 现行文档 vs 过程记录

- **现行文档**（`AGENTS.md`、`README.md`、`docs/`、`hardware/design/` 等不含日期路径的文档）**只写现状**：状态变化直接改写正文，不追加带日期的日志段落；纠错直接改原文。
- **过程记录**放进 `analysis/<topic>_YYYY-MM-DD/`，每个专题目录至少有一个待办文件链接它，避免变成孤儿目录；阶段结论回写到现行文档。
- **临时文件与试验副本**一律放 `.work/`（已在 `.gitignore` 中忽略）。需要长期留下的脚本、图和数据移进 `analysis/` 对应专题或 `tools/`，根目录不留散落文件。

## 路线图、待办与决定

### 路线图（`docs/ROADMAP.md`）

按板子或子系统分阶段（例如 `P0` 立项与架构、`P1` 原型板、`P2` 正式板、`P3` 固件/软件）；每一块板下面按同样的五步展开：

1. **规格与器件**：规格确认表、性能指标表、架构与主料选型；
2. **原理图**：原理图绘制、ERC 与网表门禁、独立评审与用户逐页确认；
3. **布局布线**：机械与叠层、布局、布线、DRC、评审与生产文件；
4. **制板与装配**：备料、打样与贴片下单、DFM 确认、到板；
5. **调试与验收**：按 [test-planning](../test-planning/SKILL.md) 筛过的首板验证与实测记录。

### 待办（`docs/tasks/T-XXX.md`）

- 一条待办一个文件，front matter 记 `id`、`title`、`phase`、`status`（`进行中` / `等外部` / `未开始` / `暂缓`）。
- 只有被外部回复阻塞时写 `waiting`（`who`、`asked`、`due`）；回复到达后删除 `waiting`，结论写进"现状"和相关文档。
- 编号一经使用不再复用；做完直接删除文件（历史留在 Git 中），删前确认关联的 `analysis/` 专题不再悬空。

### 决定（`docs/decisions/D-XXX.md`）

- 参照 [MADR](https://adr.github.io/madr/)，记录用户已拍板的范围、指标、架构、主料、接口、采购或工作方式决定；front matter 记 `id`、`title`、`date`、`area`、`status`（`accepted` 或 `superseded-by: D-YYY`）。
- 正文写清定了什么、为什么、附用户原话与依据链接，不写执行进度。
- 决定被推翻时不删文件：把 `status` 改为 `superseded-by: D-新编号`，并在正文开头说明被什么取代。

## 原厂资料归档与 Git LFS

- 规格书和手册下载后当轮放进 `reference/datasheet/`、`reference/manual/` 或 `reference/misc/`，文件名写明厂家、型号、文档号与版本、取得日期（例如 `<Vendor>_<Part>_<DocRev>_download_YYYY-MM-DD.pdf`；分销商镜像在文件名加 `distributor_copy`）。
- 用 `tools/archive_datasheet.py`（可从本 skill 的 `scripts/archive_datasheet.py` 拷入项目 `tools/`）计算字节数与 SHA-256，并写入 `tools/resources.json`。
- `.gitattributes` 把 `reference/**`、`.step`、生产包 `fab/*.zip`、分析图与采购证据截图交给 Git LFS 跟踪，保证各台机器检出字节一致、哈希校验始终通过。

## 启动新项目与收拾旧文件的步骤

1. **建骨架并写起手文件**：运行 `python <skill>/scripts/init_project.py <项目目录> --name <项目名> [--owner <决策人>] [--summary "<一句话目标>"]`，一次性建好目录骨架、`AGENTS.md`、`CLAUDE.md`（仅 `@AGENTS.md`）、`README.md`、`.gitignore`、`.gitattributes`、各目录 `README.md`、`docs/ROADMAP.md`、空的 `tools/resources.json`，并拷入 `archive_datasheet.py`、`check_citations.py` 与 `tools/hooks/`。
2. **补充项目特有约定**：在生成的 `AGENTS.md` 里补充本项目的协作分工、目标仪器和特殊约束。
3. **归置已有零散文件**：
   - 前期调研、原理推导、仿真脚本与预览图 $\rightarrow$ `analysis/<topic>_YYYY-MM-DD/`，配简短 `README.md` 并在 `analysis/README.md` 登记；
   - 已下载的规格书/手册 $\rightarrow$ 用 `tools/archive_datasheet.py local` 归档进 `reference/` 并登记哈希；
   - 一次性临时文件与缓存 $\rightarrow$ 移入 `.work/` 或清理。
4. **启用 Git、LFS 与钩子**：
   - `git init`，有 Git LFS 时跑 `git lfs install --local`；
   - 若启用 `tools/hooks/pre-commit`（运行 `tools/maintenance/check_citations.py`），同时把 `git lfs` 所需的四个钩子（`pre-push`、`post-checkout`、`post-commit`、`post-merge`）放在 `tools/hooks/` 下，再运行 `git config core.hooksPath tools/hooks`，避免切换钩子路径后丢掉 LFS 上传。
5. **进入 P0**：建首批待办（如 `T-SPEC` 规格与性能指标），转入 [kicad-schematic](../kicad-schematic/SKILL.md) 开始写规格确认表与性能指标表。

## 附带脚本

放在本 skill 的 `scripts/`，新建项目时按需拷入项目的 `tools/`（不跨仓库引用本机路径）：

| 脚本 | 用途 |
|---|---|
| `scripts/init_project.py` | 幂等生成整套硬件项目目录、起手文档、`tools/hooks/`（含 LFS 钩子）并拷入下面两个脚本 |
| `scripts/archive_datasheet.py` | 拷入项目 `tools/archive_datasheet.py`：把本地文件或立创页面规格书归档进 `reference/`，登记路径、字节数、SHA-256、来源和版本到 `tools/resources.json` |
| `scripts/check_citations.py` | 拷入项目 `tools/maintenance/check_citations.py`：检查现行文档中引用用户决定的写法是否链接到 `docs/decisions/D-*.md`，接入 `pre-commit` 钩子 |

"""按 hardware-project 规范初始化一个硬件项目目录骨架（幂等：不覆盖已有文件）。

用法：
  python scripts/init_project.py <目标目录> --name <项目名> [--owner <决策人名>] [--summary "<一句话目标>"]
"""
import argparse
import os
from pathlib import Path
import shutil
import stat

SCRIPT_DIR = Path(__file__).resolve().parent


def write_if_missing(path: Path, content: str, executable: bool = False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        print(f"skip     {path}")
        return
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    if executable:
        try:
            mode = os.stat(path).st_mode
            os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
    print(f"created  {path}")


def copy_if_missing(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        print(f"skip     {dst}")
        return
    shutil.copyfile(src, dst)
    print(f"copied   {dst}")


def build_files(name: str, owner: str, summary: str):
    owner_label = owner if owner else "用户"
    cite_rule = (
        f'- 现行文档里写"{owner} 某月/某日"引用决定的，必须链到 `docs/decisions/` 里的决定文件；'
        f'不是引决定的换个写法。提交前钩子跑 `tools/maintenance/check_citations.py` 查这一条。\n'
        if owner
        else ""
    )
    pre_commit_args = f' --owner "{owner}"' if owner else ""

    return {
        "CLAUDE.md": "@AGENTS.md\n",
        ".gitignore": (
            "__pycache__/\n"
            "*.pyc\n"
            ".venv/\n"
            ".work/\n"
            ".claude/*.lock\n"
            ".claude/settings.local.json\n"
        ),
        ".gitattributes": (
            "* text=auto\n"
            "*.md text eol=lf\n"
            "*.py text eol=lf\n"
            "*.json text eol=lf\n"
            "*.sh text eol=lf\n"
            "*.pdf binary\n"
            "*.png binary\n"
            "\n"
            "# Reference originals travel byte-exact through LFS so tools/resources.json hashes hold on every clone.\n"
            "reference/datasheet/** filter=lfs diff=lfs merge=lfs -text\n"
            "reference/manual/** filter=lfs diff=lfs merge=lfs -text\n"
            "reference/misc/** filter=lfs diff=lfs merge=lfs -text\n"
            "\n"
            "# 3D models, production packages, analysis figures, and procurement screenshots\n"
            "hardware/kicad/**/*.step filter=lfs diff=lfs merge=lfs -text\n"
            "hardware/kicad/**/fab/*.zip filter=lfs diff=lfs merge=lfs -text\n"
            "analysis/**/*.png filter=lfs diff=lfs merge=lfs -text\n"
            "hardware/procurement/**/*.jpg filter=lfs diff=lfs merge=lfs -text\n"
            "\n"
            "# Stock-check excerpts and hooks stay LF\n"
            "hardware/procurement/smt-check-*/*.txt text eol=lf\n"
            "hardware/procurement/smt-check-*/*.json text eol=lf\n"
            "tools/hooks/* text eol=lf\n"
        ),
        "README.md": (
            f"# {name}\n\n"
            f"{summary}\n\n"
            "## 目录入口\n\n"
            "| 目录 | 用途 |\n"
            "|---|---|\n"
            "| [docs/](docs/README.md) | 路线图、待办与已定决定 |\n"
            "| [analysis/](analysis/README.md) | 过程记录：原理调研、仿真、计算与评审记录 |\n"
            "| [hardware/](hardware/README.md) | 硬件设计说明、KiCad 工程、采购与评审 |\n"
            "| [reference/](reference/README.md) | 原厂规格书、手册与参考资料原件 |\n"
            "| `tools/` | 归档脚本、文档校验与 Git 钩子 |\n"
        ),
        "AGENTS.md": (
            f"# {name} 项目接手约定\n\n"
            "## 开始任务\n\n"
            "1. 看 `git status`（配好远端后先从 origin 拉取；拉取后本文件有变化就重读一遍）。\n"
            "2. 读 [docs/ROADMAP.md](docs/ROADMAP.md) 的当前阶段，以及 [docs/tasks/](docs/tasks/README.md) 里的待办和外部等待；外部等待过了 `due` 先确认有无答复。\n\n"
            "每个事实只写在一处，别处放链接：\n"
            "- **阶段与计划**：[docs/ROADMAP.md](docs/ROADMAP.md)。\n"
            "- **待办**（含外部等待），一条一个文件：[docs/tasks/](docs/tasks/README.md)。\n"
            "- **决定**，一条一个文件：[docs/decisions/](docs/decisions/README.md)。\n"
            "- **文档写法与维护规则**：[docs/README.md](docs/README.md#维护规则)。\n"
            "- **过程记录**（比较、计算、仿真、核查、调研）：[analysis/](analysis/README.md)。\n"
            "- **规格书与厂家资料**：[reference/](reference/README.md)；来源和 SHA-256 登记在 [tools/resources.json](tools/resources.json)，PDF 和图片走 Git LFS。\n"
            "- **硬件设计**：[hardware/](hardware/README.md)，分 `design/`、`kicad/`、`procurement/`、`reviews/`。\n\n"
            "## 工作方式\n\n"
            f"- **只做交代的事。** 只做{owner_label}明确交代的事，拿不准就先问。问情况或原因时只回答，可说明下一步打算怎么做，等确认再动手。\n"
            "- **开工前写下完成条件。** 动手前写下可逐条核对的完成条件，汇报时逐条对照。\n"
            "- **缩小范围先问。** 跳过某一项核查、少做通道或用推断代替实际计算/验证前先问，不能做完再写成不足。\n"
            "- **状态只改一处。** 状态变化只改对应的待办文件；拍板的决定写入 `docs/decisions/`。\n"
            "- **数值写明出处。** 目标与验收线链到决定文件；工程取值写明规格书/公式依据；agent 算出的写\"agent 估算\"；经验值写\"agent 取的参考值，不作判据\"。\n"
            "- **规格书归档登记。** 用 `tools/archive_datasheet.py` 放进 `reference/` 并登记哈希；遇 403 或人机验证不绕过，把网址交人手动下载。\n\n"
            f"## 要停下来问{owner_label}的\n\n"
            "- 功能：加删通道或功能、加切换档或选项、上电与掉电默认状态；\n"
            "- 对外接口和看得见的件：接口类型、数量、电平、接法、位置和朝向；\n"
            "- 指标：目标性能、验收线，以及直接决定指标的关键取值；\n"
            "- 主料选型（芯片、连接器）与换料、架构、工具链；\n"
            "- 花钱、排期、对外承诺、推翻已定决定、缩小任务范围；\n"
            "- 强推、改写已推送历史、删除远端分支或标签。\n\n"
            "agent 定并在汇报里列出的：照规格书、应用笔记或公式取的常规外围件值（去耦、分压、端接、上下拉），通用无源件封装与同规格换料，板内部件摆放、走线与测试点。\n\n"
            "## 提交与交接\n\n"
            "- 完成一个可审阅阶段后按主题提交；换会话或暂停前把进度和待办写回仓库并提交。\n"
            "- 临时文件放 `.work/`（已在 `.gitignore` 中忽略）；要留下来的过程记录放 `analysis/` 对应专题。\n"
        ),
        "docs/README.md": (
            "# 文档入口\n\n"
            "现在处在哪个阶段见 [ROADMAP](ROADMAP.md)。\n\n"
            "| 要了解什么 | 入口 |\n"
            "|---|---|\n"
            "| 计划、阶段、现在在哪一步 | [ROADMAP](ROADMAP.md) |\n"
            "| 待办和外部等待 | [tasks/](tasks/README.md) |\n"
            "| 已定的决定 | [decisions/](decisions/README.md) |\n"
            "| 进行中的专题 | [analysis/](../analysis/README.md) |\n"
            "| 规格书与厂家资料 | [reference/](../reference/README.md) |\n\n"
            "## 维护规则\n\n"
            "- 文档只写现状：直接改写成当前事实，不追加带日期的段落；纠错直接改正文。\n"
            "- 同一事实只写一处，其他地方放链接。状态只写在待办文件里，决定只写在决定文件里；别处只链接编号，不抄状态。\n"
            f"- 每个数值写明出处：{owner_label}定的目标和验收线链到决定文件；有依据的工程取值写明依据（规格书、公式、给定条件）；agent 算出的数写\"agent 估算\"；凭经验取的数写\"agent 取的参考值，不作判据\"。\n"
            "- 过程记录（比较、计算、仿真、核查）放在 `analysis/<专题>_YYYY-MM-DD/`，每个专题要有待办链接它，结论写回现行文档。\n"
            "- 下载的参考资料当轮归档到 `reference/`，在 `tools/resources.json` 登记来源与哈希，见 [reference/README.md](../reference/README.md)。\n"
            "- 全部用 Markdown。\n"
            f"{cite_rule}"
            "- 每台电脑启用一次钩子：`git config core.hooksPath tools/hooks`（同目录保留 Git LFS 钩子）。\n"
        ),
        "docs/ROADMAP.md": (
            "# 路线图\n\n"
            "只写阶段：目标、完成标准、排序理由，以及现在处在哪个阶段。具体待办每条一个文件，在 [tasks/](tasks/README.md)；现行决定在 [decisions/](decisions/README.md)。\n\n"
            "## 目标\n\n"
            f"{summary}\n\n"
            "## 当前阶段\n\n"
            "**P0 立项与架构**。\n\n"
            "## 阶段\n\n"
            "每块板按同样的五步走：规格与器件、原理图、布局布线、制板与装配、调试与验收。\n\n"
            "| 阶段 | 目标 | 完成标准 | 状态 |\n"
            "|---|---|---|---|\n"
            "| **P0 立项与架构** | 定规格确认表、性能指标表、电路架构与关键器件 | 规格表与性能指标表确认；架构定稿 | **当前** |\n"
            "| **P1 首版原型板** | 做出首版原型板并验证核心指标 | 实测达到 P0 指标，或写清差距与改法 | 计划 |\n"
            "| P1.1 规格与器件 | 详细规格、接口定义、主料选型与库存核查 | 规格写定，主料选定 | 计划 |\n"
            "| P1.2 原理图 | 原理图与 BOM | 门禁全过；独立评审与逐页确认完成 | 计划 |\n"
            "| P1.3 布局布线 | 机械与叠层、布局布线、评审、生产文件 | DRC 与制造条件满足；评审完；生产文件就绪 | 计划 |\n"
            "| P1.4 制板与装配 | 核心件进私有库；打样加贴片；DFM 确认 | 到板 | 计划 |\n"
            "| P1.5 调试与验收 | 按测试计划逐级上电并实测核心指标 | 各项有实测记录，明确达标与差距 | 计划 |\n"
        ),
        "docs/tasks/README.md": (
            "# 待办\n\n"
            "每条待办一个文件 `T-XXX.md`，文件就是这条待办状态的唯一记录。阶段定义见 [ROADMAP](../ROADMAP.md)。\n\n"
            "## 写法\n\n"
            "```markdown\n"
            "---\n"
            "id: T-XXX\n"
            "title: 一句话标题\n"
            "phase: P0            # ROADMAP 的阶段：P0、P1.1~P1.5 等\n"
            "status: 进行中       # 进行中 / 等外部 / 未开始 / 暂缓\n"
            "waiting:             # 只有在等外部答复时才写\n"
            "  who: 问了谁\n"
            "  asked: YYYY-MM-DD\n"
            "  due: YYYY-MM-DD    # 约定或回头看的日子\n"
            "---\n"
            "# 一句话标题\n\n"
            "## 问题\n"
            "为什么要做、不做的后果。\n\n"
            "## 现状\n"
            "结论、原因、当前状态和下一步；经过、计算和证据写在专题页，这里只放链接。\n\n"
            "## 相关\n"
            "- [专题页](../../analysis/...)\n"
            "```\n\n"
            "- 别处提到待办只链接文件，不抄它的状态。编号一经使用不再复用。\n"
            "- 外部等待写在它挡住的那条待办里；答复到了就删掉 `waiting`，把结论写进\"现状\"和相关文档。\n"
            "- 做完就删掉文件（Git 历史可查）。删之前看它跟着的专题有没有别的待办接手。\n"
            "- 文本不写日期段落；日期只在 `asked`、`due` 这类字段里。\n"
        ),
        "docs/decisions/README.md": (
            "# 决定\n\n"
            f"{owner_label}已定、目前有效的决定，一条一个文件 `D-XXX.md`，写法参照 [MADR](https://adr.github.io/madr/)。\n\n"
            "## 写法\n\n"
            "```markdown\n"
            "---\n"
            "id: D-XXX\n"
            "title: 一句话标题\n"
            "date: MM/DD            # 拍板的日期\n"
            "area: 范围与指标       # 范围与指标 / 架构与电路 / 供电与电源 / 供料与采购 / 机械与接口 / 工作方式与文档\n"
            "status: accepted       # accepted，或 superseded-by: D-YYY\n"
            "---\n"
            "# 一句话标题\n\n"
            f"定了什么、为什么；只写结论，不写做到哪一步（进度在待办文件里）。附{owner_label}的原话。\n\n"
            "## 依据\n"
            "- [专题页或设计文档](../../...)\n"
            "```\n\n"
            "- 决定被推翻时不删文件：把 `status` 改成 `superseded-by: D-新编号`，正文开头说明被什么取代。\n"
            "- 文本字段不写日期段落；日期只写在 `date`。\n"
        ),
        "analysis/README.md": (
            "# analysis/ 进行中的专题\n\n"
            "过程记录：调研、比较、计算、仿真和核查。每个专题一个目录（`<topic>_YYYY-MM-DD/`），要有待办链接它；结论写回现行文档。\n\n"
            "| 专题 | 内容 | 跟着的待办 |\n"
            "|---|---|---|\n"
        ),
        "hardware/README.md": (
            "# hardware/ 硬件设计\n\n"
            "分四个目录：\n\n"
            "| 目录 | 放什么 |\n"
            "|---|---|\n"
            "| [design/](design/README.md) | 设计说明：规格确认表、性能指标表、块图、引脚分配、电源树、器件取值依据 |\n"
            "| [kicad/](kicad/README.md) | KiCad 工程（原理图和 PCB 的正本） |\n"
            "| [procurement/](procurement/README.md) | 采购与供料：要买的料、数量、立创编号、库存证据、到货情况 |\n"
            "| [reviews/](reviews/README.md) | 原理图和布局的评审记录、首板验证清单 |\n"
        ),
        "hardware/design/README.md": (
            "# hardware/design/ 设计说明\n\n"
            "放规格确认表、性能指标表、系统框图、接口定义、电源树和关键取值依据；不复述原理图逐脚连线。\n"
        ),
        "hardware/kicad/README.md": (
            "# hardware/kicad/ KiCad 工程\n\n"
            "原理图和 PCB 的正本放这里，一块板一个子目录。\n"
        ),
        "hardware/procurement/README.md": (
            "# hardware/procurement/ 采购与供料\n\n"
            "放采购清单、库存核查证据（`smt-check-YYYY-MM-DD/`）、下单与 DFM 记录。\n"
        ),
        "hardware/reviews/README.md": (
            "# hardware/reviews/ 评审记录\n\n"
            "放原理图和布局评审问题清单、自查单与首板验证清单。\n"
        ),
        "reference/README.md": (
            "# reference/ 原始资料\n\n"
            "这里放原厂规格书、手册和参考资料的原件，文件本身不改。每个文件的来源、版本和 SHA-256 登记在 [tools/resources.json](../tools/resources.json)，随 Git LFS 分发（规则在根目录 `.gitattributes`）。\n\n"
            "## 目录\n\n"
            "- `datasheet/`：器件规格书。\n"
            "- `manual/`：芯片手册、用户手册与仪器/开发板资料。\n"
            "- `misc/`：应用笔记、参考原理图、草图、网页快照等。\n\n"
            "## 命名与添加\n\n"
            "- 文件名写明厂家、型号、文档号与版本、取得日期，例如 `Vendor_Part_RevA_download_YYYY-MM-DD.pdf`。\n"
            "- 不是从原厂取得的副本（分销商镜像等），文件名带 `distributor_copy`，并在登记的 `source_version` 里注明。\n"
            "- 新资料当轮用 `tools/archive_datasheet.py` 放进对应子目录并登记路径、字节数、SHA-256、来源与版本。\n"
            "- 原件不改；资料有误时，纠正写在引用它的现行文档里。\n"
        ),
        "tools/resources.json": (
            "{\n"
            '  "schema": 1,\n'
            '  "description": "Every tracked file under reference/ with its source, version and sha256.",\n'
            '  "files": []\n'
            "}\n"
        ),
        "tools/hooks/pre-commit": (
            "#!/bin/sh\n"
            "# 提交前跑文档检查（tools/maintenance/），不通过就不能提交；不要用 --no-verify 跳过。\n"
            "# 每台电脑启用一次：git config core.hooksPath tools/hooks（见 docs/README.md 维护规则）。\n"
            "# 同目录保留 pre-push、post-checkout、post-commit、post-merge 四个 Git LFS 钩子。\n"
            "root=$(git rev-parse --show-toplevel)\n"
            'for py in "$root/.venv/Scripts/python.exe" "$root/.venv/bin/python" "$root/.work/venv/Scripts/python.exe" "$root/.work/venv/bin/python"; do\n'
            f'  [ -x "$py" ] && exec "$py" -X utf8 "$root/tools/maintenance/check_citations.py"{pre_commit_args}\n'
            "done\n"
            f'if command -v py >/dev/null 2>&1; then exec py -3 -X utf8 "$root/tools/maintenance/check_citations.py"{pre_commit_args}; fi\n'
            f'if command -v python3 >/dev/null 2>&1; then exec python3 -X utf8 "$root/tools/maintenance/check_citations.py"{pre_commit_args}; fi\n'
            f'exec python -X utf8 "$root/tools/maintenance/check_citations.py"{pre_commit_args}\n'
        ),
    }


def main():
    parser = argparse.ArgumentParser(description="Initialize a hardware project directory skeleton.")
    parser.add_argument("target", help="Project root directory")
    parser.add_argument("--name", required=True, help="Project name")
    parser.add_argument("--owner", default="", help="Decision owner label (optional, used in AGENTS.md and check_citations)")
    parser.add_argument("--summary", default="硬件电路板设计与验证项目。", help="One-line project goal")
    args = parser.parse_args()

    root = Path(args.target).resolve()
    root.mkdir(parents=True, exist_ok=True)

    # Create standard directories including empty leaf folders
    for rel in [
        ".work",
        "docs/tasks",
        "docs/decisions",
        "analysis",
        "hardware/design",
        "hardware/kicad",
        "hardware/procurement",
        "hardware/reviews",
        "reference/datasheet",
        "reference/manual",
        "reference/misc",
        "tools/hooks",
        "tools/maintenance",
    ]:
        (root / rel).mkdir(parents=True, exist_ok=True)

    files = build_files(args.name, args.owner, args.summary)
    for rel, content in files.items():
        write_if_missing(root / rel, content, executable=rel.startswith("tools/hooks/"))

    # Copy Git LFS passthrough hooks so core.hooksPath keeps LFS active
    for hook in ["pre-push", "post-checkout", "post-commit", "post-merge"]:
        lfs_hook = (
            "#!/bin/sh\n"
            f'command -v git-lfs >/dev/null 2>&1 || {{ printf >&2 "\\n%s\\n\\n" "This repository uses Git LFS but git-lfs was not found on PATH."; exit 2; }}\n'
            f'git lfs {hook} "$@"\n'
        )
        write_if_missing(root / "tools" / "hooks" / hook, lfs_hook, executable=True)

    copy_if_missing(SCRIPT_DIR / "archive_datasheet.py", root / "tools" / "archive_datasheet.py")
    copy_if_missing(SCRIPT_DIR / "check_citations.py", root / "tools" / "maintenance" / "check_citations.py")


if __name__ == "__main__":
    main()

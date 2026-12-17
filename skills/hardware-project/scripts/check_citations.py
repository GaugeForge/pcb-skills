"""检查现行文档中引用决策人的日期写法是否都链接到了 docs/decisions/D-*.md。

用法：
  python -X utf8 tools/maintenance/check_citations.py --owner <决策人名>
  也可以通过环境变量 CITATION_OWNER 指定，或把本文件里的 DEFAULT_OWNER 改为项目决策人名。

现行文档范围：AGENTS.md、README.md、analysis/README.md、reference/README.md，
以及 docs/ 和 hardware/ 下路径中不含 YYYY-MM-DD 日期的 Markdown 文件。
analysis/ 下带日期的专题目录属于过程记录，不在此检查范围。
"""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
EXTRAS = {"AGENTS.md", "README.md", "analysis/README.md", "reference/README.md"}
DATED = re.compile(r"\d{4}-\d{2}-\d{2}")
DECISION_LINK = re.compile(r"\[[^\]]*\]\([^)\s]*decisions/D-[A-Z0-9-]+\.md(?:#[^)\s]*)?\)")
DEFAULT_OWNER = ""


def current_documents():
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=false", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
    ).decode("utf8")
    docs = []
    for f in out.split("\0"):
        p = Path(f)
        if not f or p.suffix != ".md" or not (ROOT / f).is_file():
            continue
        if f in EXTRAS or (p.parts[0] in {"docs", "hardware"} and not any(DATED.search(x) for x in p.parts)):
            docs.append(f)
    return sorted(docs)


def main():
    parser = argparse.ArgumentParser(description="Check unlinked decision citations in current Markdown docs.")
    parser.add_argument("--owner", default=os.environ.get("CITATION_OWNER", DEFAULT_OWNER), help="Decision owner label, e.g. Alice")
    args = parser.parse_args()
    if not args.owner:
        print("check_citations: skipped (set --owner, CITATION_OWNER, or DEFAULT_OWNER)")
        return 0

    citation = re.compile(rf"{re.escape(args.owner)}\s*(?:于\s*)?\d{{1,2}}/\d{{1,2}}(?![0-9])")
    errors = []
    for f in current_documents():
        if f.startswith("docs/decisions/D-"):
            continue
        for n, line in enumerate((ROOT / f).read_text(encoding="utf8").splitlines(), 1):
            for m in citation.finditer(DECISION_LINK.sub("", line)):
                errors.append(
                    f'{f}:{n}: "{m[0]}" cites a decision without a link; write '
                    f"[{m[0]}](.../docs/decisions/D-....md), adding the decision file if missing"
                )
    for e in errors:
        print(e)
    print(f"check_citations: {len(errors)} unlinked citation(s)" if errors else "check_citations: ok")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

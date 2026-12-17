"""检查 skills/ 下各 skill 里 Markdown 的相对链接（含跨 skill 的 ../<skill>/...）指向的文件在不在，以及有没有指到 skills/ 外面。
    python check_links.py            # 在仓库根目录跑；有问题就逐条打印、退出码 1，全好退出码 0、不打印
只看相对路径，不查网址和页内锚点；链接里的 #锚点 去掉后看文件。"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SKILLS_ROOT = os.path.join(ROOT, "skills")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def main():
    bad = []
    if not os.path.isdir(SKILLS_ROOT):
        print("missing skills/ directory")
        return 1
    for d in sorted(os.listdir(SKILLS_ROOT)):
        skill = os.path.join(SKILLS_ROOT, d)
        if not os.path.isfile(os.path.join(skill, "SKILL.md")):
            continue
        for base, _dirs, files in os.walk(skill):
            for f in files:
                if not f.endswith(".md"):
                    continue
                path = os.path.join(base, f)
                text = open(path, encoding="utf-8").read()
                for m in LINK.finditer(text):
                    target = m.group(1)
                    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("#"):
                        continue          # 网址、mailto、页内锚点
                    file_part = target.split("#", 1)[0]
                    if not file_part:
                        continue
                    line = text.count("\n", 0, m.start()) + 1
                    where = f"{os.path.relpath(path, ROOT)}:{line} -> {target}"
                    resolved = os.path.normpath(os.path.join(base, file_part))
                    if os.path.relpath(resolved, SKILLS_ROOT).startswith(".."):
                        bad.append(f"outside skills/: {where}")
                    elif not os.path.exists(resolved):
                        bad.append(f"broken link: {where}")
    for b in bad:
        print(b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

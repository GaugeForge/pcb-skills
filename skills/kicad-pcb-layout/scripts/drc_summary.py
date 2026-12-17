"""汇总 kicad-cli 的 DRC 报告（JSON）。

先导出：kicad-cli pcb drc --format json --severity-all --output drc.json board.kicad_pcb
再汇总：python drc_summary.py drc.json [类别 ...]

打印：各类别的条数；没连上的条数和按网络的计数；给了类别时列出这些类别的明细（位置相对板框左上角无法从
报告里得知，打印的是 KiCad 的绝对坐标，mm）。不给类别时，列出除丝印和封装库警告以外的全部明细。
"""
import collections
import json
import re
import sys


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    vs = d.get("violations", [])
    c = collections.Counter(v["type"] for v in vs)
    print("violations:", dict(c))
    un = d.get("unconnected_items", [])
    nets = collections.Counter()
    for u in un:
        for it in u["items"][:1]:
            m = re.search(r"\[([^\]]+)\]", it["description"])
            nets[m.group(1) if m else it["description"][:40]] += 1
    print("unconnected:", len(un))
    if nets:
        print("unconnected by net:", nets.most_common(40))
    show = sys.argv[2:] or [k for k in c if k != "lib_footprint_issues" and not k.startswith("silk")]
    for v in vs:
        if v["type"] in show:
            pos = v["items"][0].get("pos", {})
            print(v["type"], "|", v["description"][:70], "|", [i["description"][:70] for i in v["items"]][:2],
                  f"@({pos.get('x', 0):.2f},{pos.get('y', 0):.2f})")


if __name__ == "__main__":
    main()

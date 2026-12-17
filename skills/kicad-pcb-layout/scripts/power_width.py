"""电源线宽核对：每个列出的网络、每一层上的走线长度和最细线宽，按 IPC-2221 算这个线宽能过的电流，
和给定的电流比，不够的标出来。用 KiCad 自带的 Python 跑：

  power_width.py board.kicad_pcb currents.json [--rise 10]

currents.json 的格式（电流单位 A，写明是谁估的、依据什么，放在项目里）：
  {"copper_mm": {"F.Cu": 0.035, "B.Cu": 0.035, "inner": 0.0152},
   "nets": {"+12V": 0.85, "+3V3": 0.4},
   "patterns": {"-SW\\)$": 0.8}}
patterns 按正则匹配网络名，没列到的网络不查。长度不到 0.5 mm 的段（焊盘边收窄的短头）不算最细线宽。

IPC-2221：I = k·ΔT^0.44·A^0.725，A 以 mil² 计，外层 k = 0.048、内层 0.024。它的内层曲线偏保守；
就算按外层算，压降也照样要看：15 µm 铜、0.3 mm 宽约 3.8 mΩ/mm。
"""
import collections
import json
import re
import sys

import pcbnew


def amps(w_mm, t_mm, outer, rise):
    a = (w_mm / 0.0254) * (t_mm / 0.0254)
    return (0.048 if outer else 0.024) * rise ** 0.44 * a ** 0.725


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        sys.exit(__doc__)
    rise = float(sys.argv[sys.argv.index("--rise") + 1]) if "--rise" in sys.argv else 10.0
    if "--rise" in sys.argv:
        args = [a for a in args if a != str(sys.argv[sys.argv.index("--rise") + 1])]
    cfg = json.load(open(args[1], encoding="utf-8"))
    cu = cfg.get("copper_mm", {"F.Cu": 0.035, "B.Cu": 0.035, "inner": 0.0152})
    nets, pats = cfg.get("nets", {}), [(re.compile(p), v) for p, v in cfg.get("patterns", {}).items()]

    def current(net):
        if net in nets:
            return nets[net]
        return next((v for p, v in pats if p.search(net)), None)

    b = pcbnew.LoadBoard(args[0])
    L, W = collections.defaultdict(float), {}
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA" or current(t.GetNetname()) is None:
            continue
        key = (t.GetNetname(), b.GetLayerName(t.GetLayer()))
        L[key] += pcbnew.ToMM(t.GetLength())
        if pcbnew.ToMM(t.GetLength()) > 0.5:
            W[key] = min(W.get(key, 99.0), pcbnew.ToMM(t.GetWidth()))
    bad = 0
    for net, lay in sorted(L):
        w = W.get((net, lay))
        if w is None:
            continue
        outer = lay in ("F.Cu", "B.Cu")
        cap = amps(w, cu.get(lay, cu.get("inner", 0.0152)), outer, rise)
        cur = current(net)
        flag = "  ← 不够" if cur > cap else ""
        bad += bool(flag)
        print(f"{net:18s} {lay:7s} 长 {L[(net, lay)]:6.1f} mm  最细 {w:.2f} mm  能过 {cap:.2f} A  估 {cur:.2f} A{flag}")
    print(f"不够的 {bad} 处（温升 {rise:g} °C）")


if __name__ == "__main__":
    main()

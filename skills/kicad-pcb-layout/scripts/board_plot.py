"""把 board_dump.py 导出的铜画成图：一层一格，焊盘标位号和网络名，走线标网络名，--hl 的网络上色。
自己查问题用；给人审的图用 KiCad 导出的矢量图（这里的线宽按比例换算，不精确）。要 matplotlib：

  python board_plot.py dump.json out.png [--layers F.Cu,In2.Cu,In3.Cu,B.Cu] [--hl 网络1,网络2] [--no-labels]
铺铜画成浅色（上色的网络用它的颜色）；--no-labels 时只给上色的网络标名字。
"""
import argparse
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Circle, Polygon  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC", "DejaVu Sans"]


def short(n):
    n = n.replace("Net-(", "").replace(")", "")
    return n if len(n) <= 14 else n[:13] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--layers", default="F.Cu,In2.Cu,In3.Cu,B.Cu")
    ap.add_argument("--hl", default="")
    ap.add_argument("--no-labels", action="store_true", help="只给上色的网络标名字（画大范围时用）")
    a = ap.parse_args()
    d = json.load(open(a.inp, encoding="utf-8"))
    layers = a.layers.split(",")
    hl = [n for n in a.hl.split(",") if n]
    pal = ["#d62728", "#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b"]
    col = {n: pal[i % len(pal)] for i, n in enumerate(hl)}
    grounds = {"GND", "GND_ISO", "GNDA", "AGND", "DGND"}
    x0, y0, x1, y1 = d["box"]
    fig, axs = plt.subplots(1, len(layers), figsize=(6.5 * len(layers), 6.5 * (y1 - y0) / (x1 - x0) + 0.6), squeeze=False)
    for ax, L in zip(axs[0], layers):
        ax.set_title(L)
        for z in d.get("zones", []):
            if z["layer"] != L:
                continue
            c = col.get(z["net"], "#c8e6c9" if z["net"] in grounds else "#ffe0b2")
            ax.add_patch(Polygon(z["poly"], closed=True, fc=c, ec="none", alpha=0.35))
            for h in z["holes"]:
                ax.add_patch(Polygon(h, closed=True, fc="white", ec="none", alpha=0.9))
            if not a.no_labels:
                xs, ys = [p[0] for p in z["poly"]], [p[1] for p in z["poly"]]
                ax.text(min(max(sum(xs) / len(xs), x0), x1), min(max(sum(ys) / len(ys), y0), y1), short(z["net"]),
                        fontsize=6, color="#8a4b00", ha="center", va="center", alpha=0.8)
        for p in d["pads"]:
            if L not in p["layers"] and not p["tht"]:
                continue
            c = col.get(p["net"], "#9fd39f" if p["net"] in grounds else "#bbbbbb")
            if p["poly"]:
                ax.add_patch(Polygon(p["poly"], closed=True, fc=c, ec="k", lw=0.3, alpha=0.8))
            if x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1 and (not a.no_labels or p["net"] in col):
                ax.text(p["x"], p["y"], f"{p['ref']}\n{short(p['net'])}", fontsize=4.5, ha="center", va="center")
        for t in d["tracks"]:
            if t["layer"] != L:
                continue
            c = col.get(t["net"], "#000000" if t["locked"] else "#555555")
            lw = t["w"] * fig.dpi * (6.5 / (x1 - x0))
            ax.plot([t["a"][0], t["c"][0]], [t["a"][1], t["c"][1]], color=c, lw=max(lw, 0.6), solid_capstyle="round", alpha=0.85)
            mx, my = (t["a"][0] + t["c"][0]) / 2, (t["a"][1] + t["c"][1]) / 2
            long_enough = (t["a"][0] - t["c"][0]) ** 2 + (t["a"][1] - t["c"][1]) ** 2 > 0.36
            if x0 <= mx <= x1 and y0 <= my <= y1 and long_enough and (not a.no_labels or t["net"] in col):
                ax.text(mx, my, short(t["net"]), fontsize=4, color="#003366", ha="center", va="center")
        for v in d["vias"]:
            c = col.get(v["net"], "#9fd39f" if v["net"] in grounds else "#e6c229")
            ax.add_patch(Circle((v["x"], v["y"]), v["d"] / 2, fc=c, ec="k", lw=0.4))
        ax.set_xlim(x0, x1)
        ax.set_ylim(y1, y0)
        ax.set_aspect("equal")
        ax.grid(True, lw=0.2)
        ax.tick_params(labelsize=6)
    fig.tight_layout()
    fig.savefig(a.out, dpi=170)
    print(a.out)


if __name__ == "__main__":
    main()

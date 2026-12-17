"""导出板上一块区域的铜（走线、过孔、焊盘外形、网络名），给 board_plot.py 画。用 KiCad 自带的 Python 跑：

  board_dump.py board.kicad_pcb x0 y0 x1 y1 out.json [--abs]

坐标单位 mm，缺省相对板框外接矩形的左上角（和审图时说的"离板角多少"一致）；加 --abs 用 KiCad 的绝对坐标。
"""
import json
import sys

import pcbnew


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 6:
        sys.exit(__doc__)
    pcb, out = args[0], args[5]
    bx0, by0, bx1, by1 = (float(v) for v in args[1:5])
    b = pcbnew.LoadBoard(pcb)
    mm = pcbnew.ToMM
    if "--abs" in sys.argv:
        ox = oy = 0.0
    else:
        e = b.GetBoardEdgesBoundingBox()
        ox, oy = mm(e.GetLeft()), mm(e.GetTop())
    names = {}
    for i in range(pcbnew.PCB_LAYER_ID_COUNT):
        if pcbnew.IsCopperLayer(i):
            names[i] = b.GetLayerName(i)

    def inside(x0, y0, x1, y1, m=0.5):
        return not (x1 < bx0 - m or x0 > bx1 + m or y1 < by0 - m or y0 > by1 + m)

    d = {"box": [bx0, by0, bx1, by1], "origin": [ox, oy], "tracks": [], "vias": [], "pads": []}
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA":
            x, y = mm(t.GetPosition().x) - ox, mm(t.GetPosition().y) - oy
            if inside(x, y, x, y):
                d["vias"].append({"x": x, "y": y, "d": mm(t.GetWidth(pcbnew.F_Cu)), "net": t.GetNetname(),
                                  "locked": t.IsLocked()})
            continue
        a, c = t.GetStart(), t.GetEnd()
        ax, ay, cx, cy = mm(a.x) - ox, mm(a.y) - oy, mm(c.x) - ox, mm(c.y) - oy
        if inside(min(ax, cx), min(ay, cy), max(ax, cx), max(ay, cy)):
            d["tracks"].append({"a": [ax, ay], "c": [cx, cy], "w": mm(t.GetWidth()), "layer": names.get(t.GetLayer(), "?"),
                                "net": t.GetNetname(), "locked": t.IsLocked()})
    for fp in b.GetFootprints():
        for p in fp.Pads():
            bb = p.GetBoundingBox()
            if not inside(mm(bb.GetLeft()) - ox, mm(bb.GetTop()) - oy, mm(bb.GetRight()) - ox, mm(bb.GetBottom()) - oy):
                continue
            layers = [n for i, n in names.items() if p.IsOnLayer(i)]
            poly = pcbnew.SHAPE_POLY_SET()
            p.TransformShapeToPolygon(poly, pcbnew.F_Cu if p.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu, 0,
                                      pcbnew.FromMM(0.005), pcbnew.ERROR_INSIDE)
            pts = []
            if poly.OutlineCount():
                ol = poly.Outline(0)
                pts = [[mm(ol.CPoint(i).x) - ox, mm(ol.CPoint(i).y) - oy] for i in range(ol.PointCount())]
            d["pads"].append({"ref": f"{fp.GetReference()}.{p.GetNumber()}", "net": p.GetNetname(), "layers": layers,
                              "poly": pts, "x": mm(p.GetPosition().x) - ox, "y": mm(p.GetPosition().y) - oy,
                              "tht": p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)})
    d["zones"] = []
    for z in b.Zones():
        if z.GetIsRuleArea() or not z.IsFilled():
            continue
        for i, name in names.items():
            if not z.IsOnLayer(i):
                continue
            ps = z.GetFilledPolysList(i)
            for k in range(ps.OutlineCount()):
                ol = ps.Outline(k)
                pts = [[mm(ol.CPoint(j).x) - ox, mm(ol.CPoint(j).y) - oy] for j in range(ol.PointCount())]
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                if not pts or not inside(min(xs), min(ys), max(xs), max(ys)):
                    continue
                holes = []
                for h in range(ps.HoleCount(k)):
                    hl = ps.Hole(k, h)
                    holes.append([[mm(hl.CPoint(j).x) - ox, mm(hl.CPoint(j).y) - oy] for j in range(hl.PointCount())])
                d["zones"].append({"net": z.GetNetname(), "layer": name, "poly": pts, "holes": holes})
    json.dump(d, open(out, "w", encoding="utf-8"))
    print(out, len(d["tracks"]), "tracks", len(d["vias"]), "vias", len(d["pads"]), "pads", len(d["zones"]), "zone pieces")


if __name__ == "__main__":
    main()

"""Dump where every footprint's pads and body are, and the board outline, for fit.py. Run with KiCad's Python:

  "<KiCad>/bin/python.exe" dump_parts.py work/kicad/<board>.kicad_pcb work/parts.json

Writes {"board_bbox": [x0, y0, x1, y1], "parts": [...]}: board_bbox is the box round Edge.Cuts. Per fitted footprint:
reference, footprint name, side, rotation, origin, the centre and size of the box round its pad centres, the
position of pad 1 (or A1), and
  pad_bbox     the box round all its copper pads (their outlines);
  smd          the outline box and copper side (F or B) of every numbered SMD pad: where the model's leads rest;
  smd_c, tht_c the centre of the SMD pads and of the through holes (pins, mounting slots, pegs); null if none;
  fab_bbox     the box round its F.Fab/B.Fab drawing (the body outline), crtyd_bbox round its courtyard; null if none.
All in board-file millimetres (X right, Y down); boxes are [x0, y0, x1, y1].
"""
import json
import sys

import pcbnew

mm = pcbnew.ToMM


def box(b, grow=0.0):
    return [mm(b.GetLeft()) - grow, mm(b.GetTop()) - grow, mm(b.GetRight()) + grow, mm(b.GetBottom()) + grow]


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None


def centre(points):
    return [sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)] if points else None


def drawing_box(fp, layers):
    """Box round a footprint's lines, rectangles, arcs and circles on the given layers (stroke not counted)."""
    out = []
    for g in fp.GraphicalItems():
        if g.Type() == pcbnew.PCB_SHAPE_T and g.GetLayer() in layers:
            out.append(box(g.GetBoundingBox(), -g.GetWidth() / 2e6))
    return union(out)


b = pcbnew.LoadBoard(sys.argv[1])
edges = [box(g.GetBoundingBox(), -g.GetWidth() / 2e6) for g in b.GetDrawings()
         if g.Type() == pcbnew.PCB_SHAPE_T and g.GetLayer() == pcbnew.Edge_Cuts]
parts = []
for fp in b.GetFootprints():
    if fp.IsDNP():
        continue
    copper = [p for p in fp.Pads() if p.IsOnCopperLayer()]
    pads = [(p.GetNumber(), mm(p.GetPosition().x), mm(p.GetPosition().y)) for p in copper if p.GetNumber()]
    if not pads:
        continue
    xs, ys = [p[1] for p in pads], [p[2] for p in pads]
    one = [p for p in pads if p[0] in ('1', 'A1', 'C1', 'C01')]
    smd = [p for p in copper if p.GetNumber() and p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
    holes = [p for p in fp.Pads() if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)]
    o = fp.GetPosition()
    parts.append(dict(
        ref=fp.GetReference(), fp=str(fp.GetFPID().GetLibItemName()), bottom=bool(fp.IsFlipped()),
        rot=fp.GetOrientationDegrees(), ox=mm(o.x), oy=mm(o.y),
        cx=(min(xs) + max(xs)) / 2, cy=(min(ys) + max(ys)) / 2, w=max(xs) - min(xs), h=max(ys) - min(ys),
        one=one[0][1:] if one else None, npads=len(pads),
        pad_bbox=union([box(p.GetBoundingBox()) for p in copper]),
        smd=[box(p.GetBoundingBox()) + ['F' if p.IsOnLayer(pcbnew.F_Cu) else 'B'] for p in smd],
        smd_c=centre([(mm(p.GetPosition().x), mm(p.GetPosition().y)) for p in smd]),
        tht_c=centre([(mm(p.GetPosition().x), mm(p.GetPosition().y)) for p in holes]),
        fab_bbox=drawing_box(fp, (pcbnew.F_Fab, pcbnew.B_Fab)),
        crtyd_bbox=drawing_box(fp, (pcbnew.F_CrtYd, pcbnew.B_CrtYd))))
board_bbox = union(edges) or box(b.GetBoardEdgesBoundingBox())
json.dump(dict(board_bbox=board_bbox, parts=parts), open(sys.argv[2], 'w'), indent=0)
print(len(parts), 'footprints ->', sys.argv[2])

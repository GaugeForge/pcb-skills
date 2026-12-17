"""PCB 布线质量硬门禁检查脚本。全部检查项通过才返回退出码 0，任意一项不通过返回 1。
用 KiCad 自带的 Python 跑：

  routing_check.py board.kicad_pcb [选项]

选项：
  --drc FILE              读已有的 DRC JSON，生成报告时需带 --schematic-parity --severity-all
  --run-drc               调 kicad-cli 做 DRC 和原理图一致性检查
  --dru-sentinel NAME     核对自定义规则的哨兵恰好产生一条 assertion_failure 警告
  --kicad-cli PATH        指定 kicad-cli 可执行文件路径（默认 PATH 里的 kicad-cli）
  --power-spec FILE       电源电流表 JSON（同 power_width.py 格式，按 IPC-2221 逐层核线宽）
  --rise FLOAT            电源温升 °C（默认 10.0）
  --diff-pairs FILE       差分对规格 JSON（核 P/N 等长差、对称过孔数、平行耦合率、换层回流地孔距离）
  --allow-arc-net GLOB    允许走圆弧的网络名或通配式，可重复
  --high-speed-net GLOB   按两倍线宽检查短倒角的网络名或通配式，可重复；差分对 P/N 自动计入
  --slot-clearance MM     同网并排线的铜边间距，默认取工程 Default 间距与板级最小间距的较大值
  --angle-tol FLOAT       允许偏离 0°/45°/90° 的最大角度（度，默认 0.5）
  --min-seg-len FLOAT     角度检查忽略小于此长度的段（mm，默认 0.01）
  --max-show INT          每项最多打印多少条违例明细（默认 30）

内置必查项（默认自动开启）：
  - [ANGLE]      直线只走横、竖、45°，圆弧须显式指定网络
  - [BEND] [WIDTH] [CLOSE_BEND] [ARC] [SLOT]  转角、变宽、短倒角、圆弧半径、同网并排线
  - [STAIRCASE]  锯齿/碎折线检查：拦截网格找路用连续碎 45°/90° 锯齿模拟斜着走的走线
  - [NETCLASS]   网络类覆盖检查（需同目录 .kicad_pro）：显式声明的高速/差分网不得留在 Default 类；疑似 RF/时钟/成对差分及串联在高速网旁的匿名短线留在 Default 类时报警

diff_pairs.json 格式示例：
  {
    "default_max_skew_mm": 0.5,
    "default_max_return_via_mm": 1.5,
    "default_min_coupled_ratio": 0.6,
    "gnd_nets": ["GND", "RF_GND"],
    "pairs": [
      {"name": "CFD_CMP", "p": "CFD_CMP_P", "n": "CFD_CMP_N",
       "max_skew_mm": 0.3, "target_pitch_mm": 0.31, "pitch_tol_mm": 0.12}
    ]
  }
"""
import argparse
import collections
from fnmatch import fnmatchcase
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import pcbnew

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import power_width  # noqa: E402


def _matches(net, patterns):
    return any(net == pat or fnmatchcase(net, pat) for pat in patterns)


def check_angles(board, angle_tol=0.5, min_seg_len=0.01, max_show=30, allow_arc_nets=()):
    """检查所有铜走线段是否严格落在 0°/45°/90°（允许 ±angle_tol 度）。"""
    mm = pcbnew.ToMM
    total = 0
    bad = []
    arcs = disallowed = 0
    by_layer = collections.Counter()
    by_net = collections.Counter()

    for t in board.GetTracks():
        kind = t.GetClass()
        if kind not in ("PCB_TRACK", "PCB_ARC"):
            continue
        a, c = t.GetStart(), t.GetEnd()
        if kind == "PCB_ARC":
            arcs += 1
            net = t.GetNetname()
            if not _matches(net, allow_arc_nets):
                disallowed += 1
                lay = board.GetLayerName(t.GetLayer())
                by_layer[lay] += 1
                by_net[net] += 1
                bad.append(f"{net:18s} {lay:7s} arc ({mm(a.x):.3f},{mm(a.y):.3f})"
                           f"->({mm(c.x):.3f},{mm(c.y):.3f})")
            continue
        total += 1
        dx = mm(c.x - a.x)
        dy = mm(c.y - a.y)
        length = math.hypot(dx, dy)
        if length < min_seg_len:
            continue
        ang = math.degrees(math.atan2(abs(dy), abs(dx)))  # [0, 90]
        dev = min(ang, abs(ang - 45.0), 90.0 - ang)
        if dev > angle_tol:
            lay = board.GetLayerName(t.GetLayer())
            net = t.GetNetname()
            by_layer[lay] += 1
            by_net[net] += 1
            bad.append(f"{net:18s} {lay:7s} len={length:.3f}mm w={mm(t.GetWidth()):.3f}mm "
                       f"ang={ang:.2f}deg (dev={dev:.2f}deg) "
                       f"({mm(a.x):.3f},{mm(a.y):.3f})->({mm(c.x):.3f},{mm(c.y):.3f})")

    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    print(f"[ANGLE] {status}: {len(bad) - disallowed} / {total} segments deviate > {angle_tol:g} deg from 0/45/90, "
          f"{disallowed} / {arcs} arcs outside allow-list")
    if bad:
        print("  by layer:", dict(by_layer))
        print("  top nets:", by_net.most_common(10))
        for detail in bad[:max_show]:
            print("  -", detail)
        if len(bad) > max_show:
            print(f"  ... ({len(bad) - max_show} more)")
    return ok


def check_staircases(board, max_show=30):
    """检查锯齿/碎折线：拦截自写网格 A* 用一串短 45°/90° 锯齿模拟斜线的走线。

    合并共线段后，若单条走线链出现以下任一特征即判违规：
      1. 连续 >= 5 次交替 ±45° 拐弯且中间步长 <= 1.2 mm（小步距 45° 锯齿模拟斜线）；
      2. 连续 >= 6 次交替 ±45° 拐弯且中间步长 <= 2.0 mm（中步距 45° 锯齿长链）；
      3. 连续 >= 5 次交替拐弯（<= 95°）且中间步长 <= 1.2 mm（碎步抖动折线）。
    """
    mm = pcbnew.ToMM
    by_nl = collections.defaultdict(list)
    for t in board.GetTracks():
        if t.GetClass() != "PCB_TRACK":
            continue
        a, c = t.GetStart(), t.GetEnd()
        ax, ay, cx, cy = mm(a.x), mm(a.y), mm(c.x), mm(c.y)
        if math.hypot(cx - ax, cy - ay) < 0.01:
            continue
        by_nl[(t.GetNetname(), board.GetLayerName(t.GetLayer()))].append((ax, ay, cx, cy))

    def _pt_key(x, y):
        return (round(x, 3), round(y, 3))

    bad = []
    by_layer = collections.Counter()
    by_net = collections.Counter()
    total_chains = 0

    for (net, lay), segs in by_nl.items():
        adj = collections.defaultdict(list)
        for idx, (ax, ay, cx, cy) in enumerate(segs):
            u, v = _pt_key(ax, ay), _pt_key(cx, cy)
            adj[u].append((v, idx, (ax, ay), (cx, cy)))
            adj[v].append((u, idx, (cx, cy), (ax, ay)))
        used = set()

        def _walk(first_edge):
            pts = [first_edge[2]]
            edge = first_edge
            while True:
                v, idx, _p0, p1 = edge
                if idx in used:
                    break
                used.add(idx)
                pts.append(p1)
                if len(adj[v]) != 2:
                    break
                nxt = [e for e in adj[v] if e[1] not in used]
                if not nxt:
                    break
                edge = nxt[0]
            merged = [pts[0]]
            for p in pts[1:]:
                if len(merged) >= 2:
                    a1 = _seg_angle_mod180(merged[-2][0], merged[-2][1], merged[-1][0], merged[-1][1])
                    a2 = _seg_angle_mod180(merged[-1][0], merged[-1][1], p[0], p[1])
                    if _angle_diff_mod180(a1, a2) < 1.0:
                        merged[-1] = p
                        continue
                merged.append(p)
            return merged

        chains = []
        for u, edges in adj.items():
            if len(edges) != 2:
                for e in edges:
                    if e[1] not in used:
                        chains.append(_walk(e))
        for idx, (ax, ay, _cx, _cy) in enumerate(segs):
            if idx not in used:
                u = _pt_key(ax, ay)
                chains.append(_walk(next(x for x in adj[u] if x[1] == idx)))

        for ch in chains:
            if len(ch) < 6:
                continue
            total_chains += 1
            lens = [math.hypot(ch[i + 1][0] - ch[i][0], ch[i + 1][1] - ch[i][1]) for i in range(len(ch) - 1)]
            angs = [math.degrees(math.atan2(ch[i + 1][1] - ch[i][1], ch[i + 1][0] - ch[i][0])) for i in range(len(ch) - 1)]
            turns = [((angs[i + 1] - angs[i] + 180.0) % 360.0) - 180.0 for i in range(len(angs) - 1)]

            def _max_run(pred):
                best = (0, 0)
                cur = 0
                start = 0
                for k in range(len(turns) - 1):
                    if pred(k):
                        if cur == 0:
                            start = k
                        cur += 1
                        if cur > best[0]:
                            best = (cur, start)
                    else:
                        cur = 0
                return best  # (pair_count, start_turn_idx); turns = pair_count + 1

            r45_tight, i45_t = _max_run(
                lambda k: (35.0 <= abs(turns[k]) <= 55.0 and 35.0 <= abs(turns[k + 1]) <= 55.0
                           and turns[k] * turns[k + 1] < 0 and lens[k + 1] <= 1.2)
            )
            r45_med, i45_m = _max_run(
                lambda k: (35.0 <= abs(turns[k]) <= 55.0 and 35.0 <= abs(turns[k + 1]) <= 55.0
                           and turns[k] * turns[k + 1] < 0 and lens[k + 1] <= 2.0)
            )
            r_any, i_any = _max_run(
                lambda k: (turns[k] * turns[k + 1] < 0
                           and abs(turns[k]) <= 95.0 and abs(turns[k + 1]) <= 95.0
                           and lens[k + 1] <= 1.2)
            )

            reason = None
            idx0 = 0
            n_turns = 0
            if r45_tight >= 4:
                reason, n_turns, idx0 = "45deg-staircase(<=1.2mm)", r45_tight + 1, i45_t
            elif r45_med >= 5:
                reason, n_turns, idx0 = "45deg-staircase(<=2.0mm)", r45_med + 1, i45_m
            elif r_any >= 4:
                reason, n_turns, idx0 = "short-zigzag(<=1.2mm)", r_any + 1, i_any

            if reason:
                by_layer[lay] += 1
                by_net[net] += 1
                span_len = sum(lens[idx0:idx0 + n_turns + 1])
                bad.append({
                    "net": net,
                    "layer": lay,
                    "reason": reason,
                    "turns": n_turns,
                    "span_len": span_len,
                    "x": ch[idx0][0],
                    "y": ch[idx0][1],
                })

    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    print(f"[STAIRCASE] {status}: {len(bad)} / {total_chains} chains have staircase/zigzag chattering")
    if bad:
        print("  by layer:", dict(by_layer))
        print("  top nets:", by_net.most_common(10))
        for b in bad[:max_show]:
            print(
                f"  - {b['net']:18s} {b['layer']:7s} {b['reason']:25s} "
                f"turns={b['turns']:2d} span={b['span_len']:.2f}mm @({b['x']:.2f},{b['y']:.2f})"
            )
        if len(bad) > max_show:
            print(f"  ... ({len(bad) - max_show} more)")
    return ok


CELL = 2_000_000        # pcbnew internal units (nm)
NECK_MAX = 1_500_000
SLOT_MIN = 200_000      # minimum parallel length outside pads
LENGTH_TOL = 1_000      # 1 µm for chamfer length and arc radius
BEND_TOL = 1.0          # degrees, allows for rounded endpoints and arc centres


def _xy(pt):
    return pt.x, pt.y


def _box_cells(left, top, right, bottom):
    for col in range(left // CELL, right // CELL + 1):
        for row in range(top // CELL, bottom // CELL + 1):
            yield col, row


def _bbox(item):
    box = item.GetBoundingBox()
    return box.GetLeft(), box.GetTop(), box.GetRight(), box.GetBottom()


def _turn(a, b):
    return math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))


class _Piece:
    """Cache geometry in integer board coordinates. Keep the KiCad item for exact copper hit tests."""

    def __init__(self, track, arc):
        if arc and not hasattr(track, "GetMid"):
            track = pcbnew.Cast_to_PCB_ARC(track)
        self.item = track
        self.start, self.end = _xy(track.GetStart()), _xy(track.GetEnd())
        self.width = track.GetWidth()
        self.length = track.GetLength()
        self.arc = arc
        if arc:
            self.center, self.mid = _xy(track.GetCenter()), _xy(track.GetMid())
            rx, ry = self.start[0] - self.center[0], self.start[1] - self.center[1]
            tx, ty = self.direction(self.start)
            self.start_angle = math.atan2(ry, rx)
            self.sweep = math.copysign(math.radians(track.GetAngle().AsDegrees()), rx * ty - ry * tx)
            self.radius = track.GetRadius()
        else:
            self.heading = _seg_angle_mod180(*self.start, *self.end)

    def other_end(self, at):
        return self.end if at == self.start else self.start

    def direction(self, at):
        """Outgoing direction, oriented into the piece at either endpoint."""
        if self.arc:
            tx, ty = self.center[1] - at[1], at[0] - self.center[0]
            if tx or ty:
                if tx * (self.mid[0] - at[0]) + ty * (self.mid[1] - at[1]) < 0:
                    return -tx, -ty
                return tx, ty
        far = self.other_end(at)
        return far[0] - at[0], far[1] - at[1]

    def cells(self, clearance=0):
        if self.arc:
            left, top, right, bottom = _bbox(self.item)
            yield from _box_cells(left - clearance, top - clearance, right + clearance, bottom + clearance)
            return
        # Intersect the swept line with each grid column. A long diagonal occupies
        # a strip of cells, even if its end-to-end bounding box covers the board.
        (x1, y1), (x2, y2) = sorted((self.start, self.end))
        pad = (self.width + 1) // 2 + clearance
        if x1 == x2 or y1 == y2:
            yield from _box_cells(x1 - pad, min(y1, y2) - pad, x2 + pad, max(y1, y2) + pad)
            return
        slope = (y2 - y1) / (x2 - x1)
        for col in range((x1 - pad) // CELL, (x2 + pad) // CELL + 1):
            lo = max(x1, col * CELL - pad)
            hi = min(x2, (col + 1) * CELL + pad)
            a, b = sorted((y1 + (lo - x1) * slope, y1 + (hi - x1) * slope))
            for row in range(math.floor((a - pad) / CELL), math.floor((b + pad) / CELL) + 1):
                yield col, row


def _add_copper(index, item):
    net = item.GetNetCode()
    for cell in _box_cells(*_bbox(item)):
        index[net, cell].append(item)


def _in_copper(index, net, layer, point):
    items = index.get((net, (point[0] // CELL, point[1] // CELL)))
    if not items:
        return False
    pt = pcbnew.VECTOR2I(*point)
    return any(item.IsOnLayer(layer) and item.HitTest(pt) for item in items)


def _neighbour(piece, at, ends):
    here = ends[at]
    if len(here) == 2:
        return here[1] if here[0] is piece else here[0]
    return None


def _straight_run(piece, at, ends, limit):
    """Follow same-width collinear splits. Yield each far end within the length budget."""
    length = 0
    while True:
        length += piece.length
        if length > limit:
            return
        far = piece.other_end(at)
        after = _neighbour(piece, far, ends)
        yield piece, far, after, length
        if after is None or piece.arc or after.arc or piece.width != after.width:
            return
        dx, dy = piece.direction(at)
        ex, ey = after.direction(far)
        if dx * ey != dy * ex or dx * ex + dy * ey <= 0:
            return
        at, piece = far, after


def _chamfer_has_junction(parts, left, right, grid, on_copper):
    path = set(parts) | {left, right}
    for part in parts:
        a, b = part.start, part.end
        mid = ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2)
        if any(on_copper(pt) for pt in (a, mid, b)):
            return True
        pa, pb = pcbnew.VECTOR2I(*a), pcbnew.VECTOR2I(*b)
        nearby = {p for cell in part.cells() for p in grid[cell]}
        for p in nearby - path:
            if p.item.HitTest(pa, 0) or p.item.HitTest(pb, 0):
                return True
            if any(part.item.HitTest(pcbnew.VECTOR2I(*q), 0) for q in (p.start, p.end)):
                return True
    return False


def _short_chamfer(middle, ends, grid, factor, on_copper):
    limit = factor * middle.width - LENGTH_TOL
    if middle.length >= limit:
        return None
    # Follow only increasing endpoint order, so a split chamfer is reported once.
    start = min(middle.start, middle.end)
    left = _neighbour(middle, start, ends)
    if left is None or left.arc:
        return None
    dx, dy = middle.direction(start)
    t1 = _turn(left.direction(start), (-dx, -dy))
    if abs(abs(t1) - 45) >= BEND_TOL:
        return None
    parts = []
    for part, end, right, length in _straight_run(middle, start, ends, limit):
        if right is None or right.arc or length >= limit:
            return None
        parts.append(part)
        t2 = _turn((dx, dy), right.direction(end))
        if t1 * t2 > 0 and abs(abs(t2) - 45) < BEND_TOL:
            if not _chamfer_has_junction(parts, left, right, grid, on_copper):
                return start, length
    return None


def _slot(s, t, clearance, in_pad):
    """Signed edge gap and parallel span in nm, if enough of the slot lies outside pads."""
    if t.arc or t.length < SLOT_MIN or s.start in (t.start, t.end) or s.end in (t.start, t.end):
        return None
    dx, dy = s.direction(s.start)
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    vx, vy = t.direction(t.start)
    if abs(ux * vy - uy * vx) > 1e-3 * math.hypot(vx, vy):
        return None
    x, y = s.start
    p, q = sorted((px - x) * ux + (py - y) * uy for px, py in (t.start, t.end))
    lo, hi = max(0, p), min(length, q)
    span = hi - lo
    if span < SLOT_MIN - 1e-6:
        return None
    offset = -(t.start[0] - x) * uy + (t.start[1] - y) * ux
    gap = abs(offset) - (s.width + t.width) / 2
    if gap >= clearance - 1e-6:
        return None
    # Sample the actual gap for unequal widths. For overlapping runs use the midline.
    center = math.copysign((s.width + gap) / 2, offset) if gap > 0 else offset / 2
    n = max(2, int(span / 20_000))
    outside = 0
    for j in range(n + 1):
        u = lo + span * j / n
        point = (round(x + u * ux - center * uy), round(y + u * uy + center * ux))
        if not in_pad(point):
            outside += 1
            if span * outside / (n + 1) >= SLOT_MIN - 1e-6:
                return gap, span
    return None


def _group_geometry(pieces, factor, clearance, in_pad, in_via, report):
    ends = collections.defaultdict(list)
    grid = collections.defaultdict(list)
    for p in pieces:
        if p.start != p.end:
            ends[p.start].append(p)
            ends[p.end].append(p)
        for cell in p.cells():
            grid[cell].append(p)

    def on_copper(pt):
        return in_pad(pt) or in_via(pt)

    for at, here in ends.items():
        if len(here) != 2:
            continue
        p, q = here
        angle = abs(_turn(p.direction(at), q.direction(at)))
        sharp = angle < 135 - BEND_TOL
        step = p.width != q.width
        if not (sharp or step) or on_copper(at):
            continue
        pt = pcbnew.VECTOR2I(*at)
        if any(other is not p and other is not q and other.item.HitTest(pt, 0)
               for other in grid[at[0] // CELL, at[1] // CELL]):
            continue  # Unsplit through track at a branch.
        if sharp:
            report("BEND", at, f"interior={angle:.1f}deg")
        if step:
            narrow, wide = sorted(here, key=lambda piece: piece.width)
            if any(in_pad(far) for _part, far, _next, _length in _straight_run(narrow, at, ends, NECK_MAX)):
                continue
            report("WIDTH", at, f"widths={narrow.width / 1e6:g}/{wide.width / 1e6:g}mm")

    seen = set()
    for p in pieces:
        if p.arc:
            sweep = abs(math.degrees(p.sweep))
            radius = p.radius
            if sweep >= 45 - 1e-6 and radius < 2 * p.width - LENGTH_TOL:
                report("ARC", p.start, f"sweep={sweep:.2f}deg radius={radius / 1e6:.4f}mm "
                       f"width={p.width / 1e6:g}mm")
            continue
        chamfer = _short_chamfer(p, ends, grid, factor, on_copper)
        if chamfer:
            start, length = chamfer
            report("CLOSE_BEND", start, f"piece={length / 1e6:.4f}mm "
                   f"limit={factor}x{p.width / 1e6:g}mm")
        if p.length >= SLOT_MIN:
            nearby = {q for cell in p.cells(clearance) for q in grid.get(cell, ()) if q in seen}
            for q in nearby:
                slot = _slot(p, q, clearance, in_pad)
                if slot:
                    gap, span = slot
                    report("SLOT", p.start, f"gap={gap / 1e6:.4f}mm parallel={span / 1e6:.4f}mm "
                           f"other=({q.start[0] / 1e6:.3f},{q.start[1] / 1e6:.3f})")
            seen.add(p)


def check_geometry(board, clearance, high_speed_nets, pair_nets, max_show):
    groups = collections.defaultdict(list)
    pads, vias = collections.defaultdict(list), collections.defaultdict(list)
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            _add_copper(pads, pad)
    for track in board.GetTracks():
        kind = track.GetClass()
        if kind == "PCB_VIA":
            _add_copper(vias, track)
        elif kind == "PCB_ARC" or (kind == "PCB_TRACK" and track.GetStart() != track.GetEnd()):
            groups[track.GetNetCode(), track.GetLayer()].append(_Piece(track, kind == "PCB_ARC"))

    failures = {tag: [] for tag in ("BEND", "WIDTH", "CLOSE_BEND", "ARC", "SLOT")}
    for (net, layer), pieces in groups.items():
        name = pieces[0].item.GetNetname()
        layer_name = board.GetLayerName(layer)
        factor = 2 if name in pair_nets or _matches(name, high_speed_nets) else 1

        def report(tag, at, detail):
            failures[tag].append(f"{name:18s} {layer_name:7s} @({at[0] / 1e6:.4f},{at[1] / 1e6:.4f}) {detail}")

        _group_geometry(pieces, factor, clearance,
                        lambda pt: _in_copper(pads, net, layer, pt),
                        lambda pt: _in_copper(vias, net, layer, pt), report)

    for tag, rows in failures.items():
        limit = f" (clearance={clearance / 1e6:g}mm)" if tag == "SLOT" else ""
        print(f"[{tag}] {'FAIL' if rows else 'PASS'}: {len(rows)} violations{limit}")
        for row in sorted(rows)[:max_show]:
            print("  -", row)
        if len(rows) > max_show:
            print(f"  ... ({len(rows) - max_show} more)")
    return not any(failures.values())


def _slot_clearance(board_path):
    # A standalone board has no project rules. Use this KiCad version's factory Default.
    path = Path(board_path).with_suffix(".kicad_pro")
    project = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    classes = project.get("net_settings", {}).get("classes", [])
    default = next((c.get("clearance") for c in classes if c.get("name") == "Default"), None)
    if default is None:
        default = pcbnew.ToMM(pcbnew.NETCLASS("Default").GetClearance())
    minimum = project.get("board", {}).get("design_settings", {}).get("rules", {}).get("min_clearance", 0)
    return max(minimum, default)


def check_drc(drc_json_path, max_show=30, sentinel=None):
    """Gate nonempty parity findings at every severity, including warnings."""
    with open(drc_json_path, encoding="utf-8-sig") as f:
        d = json.load(f)

    for field in ("violations", "unconnected_items", "schematic_parity"):
        if not isinstance(d, dict) or not isinstance(d.get(field), list):
            print(f"[DRC]   FAIL: report lacks {field} list")
            return False
    violations = d["violations"]
    unconnected = d["unconnected_items"]
    parity = d["schematic_parity"]
    sentinel_status = ""
    sentinel_ok = True
    if sentinel:
        markers = [v for v in violations if v.get("type") == "assertion_failure"
                   and f"'{sentinel}'" in v.get("description", "")]
        sentinel_ok = len(markers) == 1 and markers[0].get("severity") == "warning"
        sentinel_status = f", sentinel={len(markers)} (expected one warning)"
        if sentinel_ok:
            violations = [v for v in violations if v is not markers[0]]

    errors = [v for v in violations if v.get("severity") == "error"]
    dangling = [
        v for v in violations
        if "dangling" in v.get("type", "").lower()
    ]
    colocated_types = {"holes_co_located", "hole_near_hole", "hole_clearance", "drill_clearance"}
    colocated = [
        v for v in violations
        if v.get("type", "").lower() in colocated_types
    ]

    warnings_by_type = collections.Counter(
        v.get("type", "?") for v in violations if v.get("severity") != "error"
    )

    ok = not (errors or unconnected or dangling or colocated or parity) and sentinel_ok
    status = "PASS" if ok else "FAIL"
    print(
        f"[DRC]   {status}: errors={len(errors)}, unconnected={len(unconnected)}, "
        f"dangling={len(dangling)}, colocated_holes={len(colocated)}, schematic_parity={len(parity)}{sentinel_status}"
    )
    if warnings_by_type:
        print("  warnings summary:", dict(warnings_by_type))

    def _dump(label, items):
        if not items:
            return
        print(f"  {label} ({len(items)}):")
        for v in items[:max_show]:
            it0 = (v.get("items") or [{}])[0]
            pos = it0.get("pos", {})
            desc = v.get("description", "")[:90]
            print(f"  - [{v.get('type', '?')}] {desc} @({pos.get('x', 0):.2f},{pos.get('y', 0):.2f})")
        if len(items) > max_show:
            print(f"  ... ({len(items) - max_show} more)")

    _dump("errors", errors)
    _dump("schematic parity", parity)
    _dump("dangling", dangling)
    _dump("colocated_holes", colocated)
    if unconnected:
        nets = collections.Counter()
        for u in unconnected:
            it0 = (u.get("items") or [{}])[0]
            m = re.search(r"\[([^\]]+)\]", it0.get("description", ""))
            nets[m.group(1) if m else it0.get("description", "?")[:40]] += 1
        print("  unconnected by net:", nets.most_common(20))
    return ok


def check_power(board, spec_path, rise=10.0):
    """按 IPC-2221 逐网络逐层核对电源走线宽度（与 power_width.py 同口径）。"""
    with open(spec_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cu = cfg.get("copper_mm", {"F.Cu": 0.035, "B.Cu": 0.035, "inner": 0.0152})
    nets = cfg.get("nets", {})
    pats = [(re.compile(p), v) for p, v in cfg.get("patterns", {}).items()]
    min_seg_len = float(cfg.get("min_seg_len_mm", 0.5))

    def current(net):
        if net in nets:
            return nets[net]
        return next((v for p, v in pats if p.search(net)), None)

    L = collections.defaultdict(float)
    W = {}
    for t in board.GetTracks():
        if t.GetClass() == "PCB_VIA" or current(t.GetNetname()) is None:
            continue
        key = (t.GetNetname(), board.GetLayerName(t.GetLayer()))
        seg_len = pcbnew.ToMM(t.GetLength())
        L[key] += seg_len
        if seg_len > min_seg_len:
            W[key] = min(W.get(key, 99.0), pcbnew.ToMM(t.GetWidth()))

    bad = []
    rows = []
    for net, lay in sorted(L):
        w = W.get((net, lay))
        if w is None:
            continue
        outer = lay in ("F.Cu", "B.Cu")
        t_mm = cu.get(lay, cu.get("inner", 0.0152))
        cap = power_width.amps(w, t_mm, outer, rise)
        cur = current(net)
        fail = cur > cap
        if fail:
            bad.append((net, lay, w, cap, cur))
        rows.append((net, lay, L[(net, lay)], w, cap, cur, fail))

    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    print(f"[POWER] {status}: {len(bad)} / {len(rows)} (net, layer) entries below IPC-2221 ampacity (dT={rise:g} C)")
    for net, lay, length, w, cap, cur, fail in rows:
        flag = "  <-- FAIL" if fail else ""
        print(f"  {net:18s} {lay:7s} len={length:6.1f}mm  min_w={w:.3f}mm  cap={cap:.2f}A  req={cur:.2f}A{flag}")
    return ok


def _point_to_seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - ax, py - ay), 0.0
    t = ((px - ax) * dx + (py - ay) * dy) / l2
    tc = min(1.0, max(0.0, t))
    return math.hypot(px - (ax + tc * dx), py - (ay + tc * dy)), t


def _seg_angle_mod180(ax, ay, bx, by):
    return math.degrees(math.atan2(by - ay, bx - ax)) % 180.0


def _angle_diff_mod180(a1, a2):
    d = abs(a1 - a2) % 180.0
    return min(d, 180.0 - d)


def _read_diff_pairs(spec_path):
    with open(spec_path, encoding="utf-8") as f:
        raw = json.load(f)
    return {"pairs": raw} if isinstance(raw, list) else raw


def _sample_piece(piece, fraction):
    """Centre-line point in nm and tangent angle modulo 180 degrees."""
    if piece.arc:
        angle = piece.start_angle + fraction * piece.sweep
        x, y = piece.center
        return (x + piece.radius * math.cos(angle), y + piece.radius * math.sin(angle),
                (math.degrees(angle) + 90) % 180)
    x, y = piece.start
    return x + fraction * (piece.end[0] - x), y + fraction * (piece.end[1] - y), piece.heading


def _parallel_distance(piece, x, y, heading):
    if piece.arc and piece.sweep:
        angle = math.atan2(y - piece.center[1], x - piece.center[0])
        # Unwrap about the middle to handle either direction and arcs crossing zero.
        delta = math.remainder(angle - piece.start_angle - piece.sweep / 2, math.tau)
        projection = 0.5 + delta / piece.sweep
        nx, ny, tangent = _sample_piece(piece, min(1, max(0, projection)))
        distance = math.hypot(x - nx, y - ny)
    else:
        distance, projection = _point_to_seg_dist(x, y, *piece.start, *piece.end)
        tangent = _seg_angle_mod180(*piece.start, *piece.end)
    if -0.05 <= projection <= 1.05 and _angle_diff_mod180(heading, tangent) <= 1.5:
        return distance
    return None


def check_diff_pairs(board, spec_path):
    """检查差分对：P/N 长度差、过孔数对称、平行耦合率、换层回流地孔距离。"""
    cfg = spec_path if isinstance(spec_path, dict) else _read_diff_pairs(spec_path)

    def_skew = float(cfg.get("default_max_skew_mm", 0.5))
    def_ret = float(cfg.get("default_max_return_via_mm", 1.5))
    def_coupled = float(cfg.get("default_min_coupled_ratio", 0.6))
    def_pitch = cfg.get("default_target_pitch_mm", None)
    def_pitch_tol = float(cfg.get("default_pitch_tol_mm", 0.15))
    gnd_nets = set(cfg.get("gnd_nets", ["GND", "RF_GND", "AGND", "DGND", "PGND", "GND_ISO"]))
    pairs = cfg.get("pairs", [])
    signals = {p[side] for p in pairs for side in ("p", "n")}

    mm = pcbnew.ToMM
    tracks_by_net = collections.defaultdict(list)
    vias_by_net = collections.defaultdict(list)
    gnd_vias = []

    for t in board.GetTracks():
        net = t.GetNetname()
        kind = t.GetClass()
        if kind == "PCB_VIA" and (net in signals or net in gnd_nets):
            pos = t.GetPosition()
            vx, vy = mm(pos.x), mm(pos.y)
            vias_by_net[net].append((vx, vy))
            if net in gnd_nets:
                gnd_vias.append((vx, vy))
        elif net in signals and kind in ("PCB_TRACK", "PCB_ARC") and t.GetLength() >= 100:
            tracks_by_net[net].append(_Piece(t, kind == "PCB_ARC"))

    failures = []
    rows = []

    for pair in pairs:
        name = pair.get("name", f"{pair['p']}/{pair['n']}")
        np_name, nn_name = pair["p"], pair["n"]
        max_skew = float(pair.get("max_skew_mm", def_skew))
        max_ret = float(pair.get("max_return_via_mm", def_ret))
        min_coupled = float(pair.get("min_coupled_ratio", def_coupled))
        target_pitch = pair.get("target_pitch_mm", def_pitch)
        pitch_tol = float(pair.get("pitch_tol_mm", def_pitch_tol))

        segs_p = tracks_by_net.get(np_name, [])
        segs_n = tracks_by_net.get(nn_name, [])
        vias_p = vias_by_net.get(np_name, [])
        vias_n = vias_by_net.get(nn_name, [])

        len_p = sum(s.length for s in segs_p) / 1e6
        len_n = sum(s.length for s in segs_n) / 1e6
        skew = abs(len_p - len_n)

        # Coupled ratio: sample every <= 0.5 mm along P tracks and check parallel N track on same layer.
        reach = (float(target_pitch) + pitch_tol) * 1e6 if target_pitch is not None else max(
            650_000, max((s.width for s in segs_p), default=0) * 4.5)
        neighbours = collections.defaultdict(list)
        for sn in segs_n:
            layer = sn.item.GetLayer()
            for cell in sn.cells(math.ceil(reach)):
                neighbours[layer, cell].append(sn)
        coupled_len = 0.0
        for sp in segs_p:
            layer = sp.item.GetLayer()
            n_steps = max(1, math.ceil(sp.length / 500_000))
            step_len = sp.length / 1e6 / n_steps
            for i in range(n_steps):
                px, py, heading = _sample_piece(sp, (i + 0.5) / n_steps)
                best_d = None
                cell = math.floor(px / CELL), math.floor(py / CELL)
                for sn in neighbours.get((layer, cell), ()):
                    dist = _parallel_distance(sn, px, py, heading)
                    if dist is not None and (best_d is None or dist < best_d):
                        best_d = dist
                if best_d is not None:
                    best_d /= 1e6
                    if target_pitch is not None:
                        if abs(best_d - float(target_pitch)) <= pitch_tol:
                            coupled_len += step_len
                    else:
                        if 0.08 <= best_d <= max(0.65, sp.width / 1e6 * 4.5):
                            coupled_len += step_len

        coupled_ratio = (coupled_len / len_p) if len_p > 0 else 0.0

        # Nearest GND return via for every signal via in the pair.
        worst_ret = 0.0
        all_sig_vias = vias_p + vias_n
        if all_sig_vias:
            if not gnd_vias:
                worst_ret = float("inf")
            else:
                for vx, vy in all_sig_vias:
                    d_min = min(math.hypot(vx - gx, vy - gy) for gx, gy in gnd_vias)
                    if d_min > worst_ret:
                        worst_ret = d_min

        reasons = []
        if len_p <= 0 or len_n <= 0:
            reasons.append("unrouted")
        if skew > max_skew:
            reasons.append(f"skew={skew:.3f}>{max_skew:.3f}mm")
        if len(vias_p) != len(vias_n):
            reasons.append(f"vias={len(vias_p)}/{len(vias_n)}")
        if coupled_ratio < min_coupled:
            reasons.append(f"coupled={coupled_ratio*100:.1f}%<{min_coupled*100:.0f}%")
        if all_sig_vias and worst_ret > max_ret:
            reasons.append(f"ret_via={worst_ret:.2f}>{max_ret:.2f}mm")

        if reasons:
            failures.append((name, reasons))
        rows.append((name, len_p, len_n, skew, len(vias_p), len(vias_n), coupled_ratio, worst_ret, reasons))

    ok = len(failures) == 0
    status = "PASS" if ok else "FAIL"
    print(f"[DIFF]  {status}: {len(pairs) - len(failures)} / {len(pairs)} differential pairs passed")
    for name, lp, ln, sk, vp, vn, cr, wr, reasons in rows:
        ret_str = f"{wr:.2f}mm" if (vp + vn) > 0 else "n/a"
        flag = "  <-- FAIL: " + ", ".join(reasons) if reasons else ""
        print(
            f"  {name:16s} P={lp:6.2f}mm N={ln:6.2f}mm skew={sk:.3f}mm "
            f"vias={vp}/{vn} coupled={cr*100:5.1f}% ret_via={ret_str:6s}{flag}"
        )
    return ok


_NC_CTRL_RE = re.compile(
    r"(^|[/_-])(EN|OE|PG|SEL|OK|BAD|STOP|RST|RESET|FAULT|STAT|STATUS|DET|LOCK|LD|VDD|VCC|GND|PWR|BIAS|CTL|CTRL|SW_CTRL)($|[/_-])",
    re.I,
)
_NC_HS_NAME_RE = re.compile(
    r"(^|[/_-])(RF\d*|RFOUT\w*|RFIN\w*|RFSW\w*|CLK\w*|CLOCK\w*|XO_\w*|LO_\w*|DIFF\w*|USB_D[PN]|MDI\d*_[PN])($|[/_-])",
    re.I,
)
_NC_HS_CLASS_RE = re.compile(r"(RF|SE\d+|DIFF|CLK|HS|IMP|CPW|50|90|100)", re.I)
_NC_PWR_NET_RE = re.compile(
    r"(^|[/_-])(GND|AGND|DGND|PGND|RF_GND|VCC|VDD|VBUS|VEE|VSS|3V3|5V|12V|2V5|1V8|N5V)",
    re.I,
)


def _load_netclass_resolver(board_path):
    pro = Path(board_path).with_suffix(".kicad_pro")
    if not pro.is_file():
        return None
    data = json.loads(pro.read_text(encoding="utf-8"))
    ns = data.get("net_settings") or {}
    assigns = ns.get("netclass_assignments") or {}
    patterns = ns.get("netclass_patterns") or []

    def classes_of(net):
        raw = assigns.get(net)
        out = list(raw) if isinstance(raw, list) else ([raw] if isinstance(raw, str) else [])
        for item in patterns:
            pat = item.get("pattern", "")
            nc = item.get("netclass", "")
            if pat and nc and fnmatchcase(net, pat):
                out.append(nc)
        return [c for c in out if c and c != "Default"]

    return classes_of


def check_netclass_coverage(board, board_path, high_speed_nets=(), pair_nets=(), max_show=30):
    """检查高速/差分网络是否归入非 Default 网络类，并提示疑似漏分类的 RF/时钟/串联匿名短线。"""
    classes_of = _load_netclass_resolver(board_path)
    if classes_of is None:
        print("[NETCLASS] SKIP: no .kicad_pro alongside board")
        return True

    routed = {t.GetNetname() for t in board.GetTracks() if t.GetNetname()}
    missing_declared = []
    for net in sorted(routed):
        if (net in pair_nets or _matches(net, high_speed_nets)) and not classes_of(net):
            missing_declared.append(net)

    name_warns = set()
    for net in routed:
        if classes_of(net) or _NC_PWR_NET_RE.search(net) or _NC_CTRL_RE.search(net):
            continue
        if _NC_HS_NAME_RE.search(net):
            name_warns.add(net)
        elif net.endswith("_P") and (net[:-2] + "_N") in routed:
            name_warns.add(net)
            if not classes_of(net[:-2] + "_N"):
                name_warns.add(net[:-2] + "_N")

    adj_warns = set()
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if not re.match(r"^(R|C|L|FB)\d+", ref):
            continue
        nets = {p.GetNetname() for p in fp.Pads() if p.GetNetname()}
        if len(nets) != 2:
            continue
        n1, n2 = list(nets)
        if _NC_PWR_NET_RE.search(n1) or _NC_PWR_NET_RE.search(n2):
            continue
        for a, bnet in ((n1, n2), (n2, n1)):
            if (
                any(_NC_HS_CLASS_RE.search(c) for c in classes_of(a))
                and not classes_of(bnet)
                and bnet in routed
                and bnet.startswith("Net-(")
            ):
                adj_warns.add((bnet, f"via {ref} from {a}"))

    ok = len(missing_declared) == 0
    status = "PASS" if ok else "FAIL"
    print(
        f"[NETCLASS] {status}: {len(missing_declared)} declared HS/diff nets in Default; "
        f"{len(name_warns)} name-hint and {len(adj_warns)} series-adjacent anonymous nets in Default (warnings)"
    )
    for net in missing_declared[:max_show]:
        print(f"  - FAIL (Default): {net}")
    if len(missing_declared) > max_show:
        print(f"  ... ({len(missing_declared) - max_show} more)")
    for net in sorted(name_warns)[:max_show]:
        print(f"  - WARN (name): {net}")
    for net, why in sorted(adj_warns)[:max_show]:
        print(f"  - WARN (adjacent): {net} ({why})")
    return ok


def run_drc(board_path, cli, max_show, sentinel):
    if not any(Path(board_path).with_suffix(ext).is_file() for ext in (".kicad_sch", ".sch")):
        print("[DRC]   FAIL: no matching schematic for --schematic-parity")
        return False
    with tempfile.TemporaryDirectory(prefix="routing_check_drc_") as directory:
        out = Path(directory, "drc.json")
        cmd = [cli, "pcb", "drc", "--schematic-parity", "--format", "json", "--severity-all",
               "--output", str(out), board_path]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        # KiCad can write an empty parity array and return 0 after reporting a netlist error on stderr.
        if res.returncode or res.stderr.strip() or not out.is_file():
            detail = res.stderr.strip() or res.stdout.strip() or "no DRC JSON report"
            print(f"[DRC]   FAIL: kicad-cli (rc={res.returncode}): {detail}")
            return False
        return check_drc(out, max_show, sentinel)


def main():
    ap = argparse.ArgumentParser(description="Hard PCB routing quality gate for KiCad boards.")
    ap.add_argument("board", help="Path to .kicad_pcb file")
    ap.add_argument("--drc", help="Path to existing kicad-cli DRC JSON report")
    ap.add_argument("--run-drc", action="store_true", help="Run kicad-cli DRC including schematic parity")
    ap.add_argument("--dru-sentinel", metavar="NAME", help="Expect one assertion warning from this named rule")
    ap.add_argument("--kicad-cli", default="kicad-cli", help="Path to kicad-cli executable")
    ap.add_argument("--power-spec", help="Path to power currents JSON (power_width.py format)")
    ap.add_argument("--rise", type=float, default=10.0, help="IPC-2221 temperature rise in degC (default 10)")
    ap.add_argument("--diff-pairs", help="Path to differential pairs spec JSON")
    ap.add_argument("--allow-arc-net", action="append", default=[], metavar="GLOB",
                    help="Allow track arcs on this net name or glob (repeatable)")
    ap.add_argument("--high-speed-net", action="append", default=[], metavar="GLOB",
                    help="Require two track widths between like 45-degree turns on this net or glob (repeatable)")
    ap.add_argument("--slot-clearance", type=float, metavar="MM", help="Override parallel same-net edge clearance")
    ap.add_argument("--angle-tol", type=float, default=0.5, help="Max angle deviation from 0/45/90 deg (default 0.5)")
    ap.add_argument("--min-seg-len", type=float, default=0.01, help="Ignore segments shorter than this (mm)")
    ap.add_argument("--max-show", type=int, default=30, help="Max violations printed per category")
    args = ap.parse_args()
    if args.dru_sentinel and not (args.drc or args.run_drc):
        ap.error("--dru-sentinel requires --drc or --run-drc")
    if args.slot_clearance is not None and not (math.isfinite(args.slot_clearance) and args.slot_clearance > 0):
        ap.error("--slot-clearance must be a positive finite distance in mm")

    if not os.path.isfile(args.board):
        print(f"ERROR: board not found: {args.board}", file=sys.stderr)
        return 2

    board = pcbnew.LoadBoard(args.board)
    clearance = _slot_clearance(args.board) if args.slot_clearance is None else args.slot_clearance
    pairs = _read_diff_pairs(args.diff_pairs) if args.diff_pairs else {}
    pair_nets = {p[side] for p in pairs.get("pairs", []) for side in ("p", "n")}
    all_ok = True

    all_ok &= check_angles(board, args.angle_tol, args.min_seg_len, args.max_show, args.allow_arc_net)
    all_ok &= check_geometry(board, pcbnew.FromMM(clearance), args.high_speed_net, pair_nets, args.max_show)
    all_ok &= check_staircases(board, max_show=args.max_show)
    all_ok &= check_netclass_coverage(board, args.board, args.high_speed_net, pair_nets, args.max_show)

    try:
        if args.drc:
            all_ok &= check_drc(args.drc, args.max_show, args.dru_sentinel)
        elif args.run_drc:
            all_ok &= run_drc(args.board, args.kicad_cli, args.max_show, args.dru_sentinel)
    except (OSError, ValueError) as exc:
        print(f"[DRC]   FAIL: {exc}")
        all_ok = False

    if args.power_spec:
        all_ok &= check_power(board, args.power_spec, rise=args.rise)

    if args.diff_pairs:
        all_ok &= check_diff_pairs(board, pairs)

    print("OVERALL:", "PASS (exit 0)" if all_ok else "FAIL (exit 1)")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())

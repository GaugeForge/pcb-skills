"""Check where the 3D models sit against the pads, say how to move the ones that are off, and stop on edge
connectors that are on backwards.

  blender -b --factory-startup --python-exit-code 1 -P bbox.py -- ALL > work/bbox_all.txt  (after prepare.py)
  "<KiCad>/bin/python.exe" dump_parts.py work/kicad/<board>.kicad_pcb work/parts.json
  python -X utf8 fit.py [--config render.json] [--tol 0.12] [--strict] [REF ...]

For every part with a model: the model's box centre against the centre of the box round the pad centres, and the
height of the model's underside over the board (bottom-side parts: its top against the board's bottom face).
Parts that are off by more than --tol are listed, one per footprint, with the change to make to the model offset:
the board-frame shift turned into the footprint's own frame (KiCad model offsets: X right, Y up, before the
footprint's rotation). Named parts are always listed.

Seating heights come from the board layers in the GLB, independently of the positions of the models.

Centring on the pads is right for bodies that are symmetric about their pads (chips, most connectors). For a part
whose body is meant to sit off the pad centre (a jack that overhangs the board edge, a connector with pegs), take
the target from the drawing or from pegs.py instead.

Edge connectors. A connector, jack or switch (refs.py: J, P, CN, SW, ... including J_USB1) whose body outline
(F.Fab, else courtyard) reaches the board outline is checked against where its model rests on the board (the
cells of bbox.py's SEAT line whose lowest point is at the seating height: leads and seating face):
  - leads outside the edge and none on the footprint's SMD pads indicate a reversed or shifted model;
  - asymmetric leads or through-hole pins on the opposite side of the body centre indicate a reversal;
  - low SMD pad coverage is a warning, or a failure under --strict.
This check uses the four sides of the outline's bounding box. Inspect the mating face and leads visually,
including connectors mounted along cutouts or sloping edges.
Any failure is printed as FAIL with the reason, and fit.py exits with 1. So do parts that have pads but no model
in the GLB (footprints under "no_body" in the config excepted). --strict also exits with 1 when any part is off
by more than --tol or not seated; without it those are listed only, for the parts that are off by design. A
centred, seated model that is not on an edge can still be turned the wrong way: check pin 1 in a close-up render.
"""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refs import is_electromech, is_ref  # noqa: E402

EDGE = 0.5            # mm: a body outline this close to the board outline puts the part on the edge
REST = (-0.25, 0.40)  # mm round a board face: a lead's underside (top side; its top for the bottom side) is here
THIN = 1.0            # mm: a lead has no more than this of the model over it (a body or shell has more)
PAD_GROW = 0.25       # mm: a lead this close to an SMD pad lands on it
COVER = 0.5           # share of an edge part's SMD pads its model should have leads on (below: WARN, --strict FAIL)
STICK = 0.2           # mm: leads further than this past the facing board edge stick out of the board
LEAN = 0.5            # mm the footprint's pads must sit off the body centre (along the edge normal) to give a side


def edge_sides(body, board):
    """(outward unit vector, overhang past the board edge) for each board edge the body outline reaches."""
    (x0, y0, x1, y1), (bx0, by0, bx1, by1) = body, board
    sides = [((-1, 0), bx0 - x0), ((1, 0), x1 - bx1), ((0, -1), by0 - y0), ((0, 1), y1 - by1)]
    return [(o, ov) for o, ov in sides if ov > -EDGE]


def dot(a, b, o):
    return (a[0] - b[0]) * o[0] + (a[1] - b[1]) * o[1]


def mean(points):
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def leads(seat, face, top, bottom):
    """Grid points where the model has a lead on a board face ('F' top, 'B' bottom): surface resting on that face,
    with no more than THIN of the model over it (under it, for the bottom face) and none inside the board's
    thickness (which a body hanging past the board edge, or a pin through a hole, has)."""
    cell, cells = seat
    out = []
    for (i, j), (up, dn) in cells.items():
        if face == 'F' and up and top + REST[0] <= up[0] <= top + REST[1] and up[1] <= top + THIN \
                and (dn is None or dn[1] <= bottom - REST[0]):
            out.append((i * cell, j * cell))
        elif face == 'B' and dn and bottom - REST[1] <= dn[1] <= bottom - REST[0] and dn[0] >= bottom - THIN \
                and (up is None or up[0] >= top + REST[0]):
            out.append((i * cell, j * cell))
    return out


def edge_check(p, box, seat, board, top, bottom):
    """(failures, warnings) for an edge connector's model: on backwards, leads past the board edge or off the pads."""
    body = p['fab_bbox'] or p['crtyd_bbox'] or p['pad_bbox']
    sides = edge_sides(body, board)
    if not sides:
        return [], []
    if seat is None:
        return ['no SEAT line in bbox_all.txt: run bbox.py with ALL'], []
    cell, cells = seat
    bx0, by0, bx1, by1 = board
    inside = lambda x, y: bx0 <= x <= bx1 and by0 <= y <= by1
    by_face = {f: leads(seat, f, top, bottom) for f in 'FB'}
    on = {f: [c for c in by_face[f] if inside(*c)] for f in 'FB'}
    face = 'B' if p['bottom'] else 'F'
    through = [(i * cell, j * cell) for (i, j), (up, dn) in cells.items() if up and dn and inside(i * cell, j * cell)]
    o = max(sides, key=lambda s: s[1])[0]                                  # the edge the part faces
    centre = ((body[0] + body[2]) / 2, (body[1] + body[3]) / 2)
    mcentre = ((box[0] + box[1]) / 2, -(box[2] + box[3]) / 2)
    edge = (bx1 if o[0] > 0 else -bx0) if o[0] else (by1 if o[1] > 0 else -by0)   # facing edge, along o
    lat = 1 if o[0] else 0                                                  # the axis along that edge
    stick = max((c[0] * o[0] + c[1] * o[1] - edge for c in by_face[face]
                 if body[lat] <= c[lat] <= body[lat + 2]),
                default=0.0)
    fails, warns = [], []
    side = lambda d: 'outboard' if d > 0 else 'inboard'
    pads = [q for q in p['smd'] if q[4] == face]
    grow = PAD_GROW + cell / 2
    covered = [f for x0, y0, x1, y1, f in p['smd']
               if any(x0 - grow <= x <= x1 + grow and y0 - grow <= y <= y1 + grow for x, y in on[f])]
    hit = len(covered)
    hit_own = covered.count(face)
    if len(pads) >= 2 and hit_own == 0 and stick > STICK:
        d_fp = dot(p['smd_c'], centre, o)
        what = 'REVERSED' if d_fp <= -LEAN else 'SHIFTED OR TURNED'
        fails.append(f'{what}: none of the model\'s leads rest on its {len(pads)} SMD pads ({abs(d_fp):.2f} mm '
                     f'{side(d_fp)} of the body centre); they stick out {stick:.2f} mm past the board edge instead. '
                     'Check "rotate" Z and "offset", then export and fit again')
    elif len(p['smd']) >= 2 and hit < COVER * len(p['smd']):
        warns.append(f'model has leads on {hit} of its {len(p["smd"])} SMD pads (a stand-in with other lead positions, '
                     'shifted, or floating)')
    for kind, fp_at, model_at in (('SMD pads', p['smd_c'], on[face]), ('through holes', p['tht_c'], through)):
        if fp_at is None:
            continue
        d_fp = dot(fp_at, centre, o)
        if abs(d_fp) < LEAN or not model_at:
            continue
        d_m = dot(mean(model_at), mcentre, o)
        if d_m * d_fp < 0 and abs(d_m) >= LEAN / 2 and (kind != 'SMD pads' or hit_own < COVER * len(pads)):
            fails.append(f'REVERSED: the footprint\'s {kind} sit {abs(d_fp):.2f} mm {side(d_fp)} of the body centre, '
                         f'the model\'s {"leads" if kind == "SMD pads" else "pins"} {abs(d_m):.2f} mm {side(d_m)}; '
                         'turn the model 180 degrees ("rotate" Z) and fit again')
        break
    return fails, warns


def main():
    argv = sys.argv[1:]
    config = Path(argv[argv.index('--config') + 1] if '--config' in argv else 'render.json').resolve()
    tol = float(argv[argv.index('--tol') + 1]) if '--tol' in argv else 0.12
    strict = '--strict' in argv
    named = [a for a in argv if is_ref(a)]
    cfg = json.loads(config.read_text(encoding='utf-8'))
    work = config.parent / 'work'
    dump = json.loads((work / 'parts.json').read_text(encoding='utf-8'))
    if not isinstance(dump, dict) or 'board_bbox' not in dump:
        raise SystemExit('work/parts.json is from an older dump_parts.py: run dump_parts.py again')
    board = dump['board_bbox']
    parts = {p['ref']: p for p in dump['parts']}
    boxes, seats = {}, {}
    surfaces = None
    for line in (work / 'bbox_all.txt').read_text(encoding='utf-8-sig', errors='replace').splitlines():
        m = re.match(r'BBOX (\S+)\s+x ([-\d.]+)\.\.([-\d.]+)\s+y ([-\d.]+)\.\.([-\d.]+)\s+z ([-\d.]+)\.\.([-\d.]+)', line)
        if m and m.group(1) in parts:
            boxes[m.group(1)] = tuple(map(float, m.groups()[1:]))
        elif line.startswith('BOARD_Z '):
            surfaces = tuple(map(float, line.split()[1:]))
        elif line.startswith('SEAT '):
            ref, cell, *cs = line.split()[1:]
            half = lambda lo, hi: (float(lo), float(hi)) if lo else None
            seats[ref] = (float(cell), {(int(c[0]), int(c[1])): (half(c[2], c[3]), half(c[4], c[5]))
                                        for c in (s.split(',') for s in cs)})
    if surfaces is None:
        raise SystemExit('No BOARD_Z line in work/bbox_all.txt: run bbox.py with ALL')
    bottom, top = surfaces
    seen, off_refs, fails, warns = set(), [], [], []
    for ref, (x0, x1, y0, y1, z0, z1) in sorted(boxes.items()):
        p = parts[ref]
        if is_electromech(ref):
            f, w = edge_check(p, (x0, x1, y0, y1), seats.get(ref), board, top, bottom)
            fails += [(ref, p['fp'], why) for why in f]
            warns += [(ref, p['fp'], why) for why in w]
        dx, dy = p['cx'] - (x0 + x1) / 2, p['cy'] - (-(y0 + y1) / 2)       # shift the model needs, board frame, Y down
        seat = (z1 - bottom) if p['bottom'] else (z0 - top)                # > 0: a bottom part pokes into the board
        if p['bottom']:
            through = p['tht_c'] is not None and z1 > bottom + 0.5 and z0 < bottom - 1.0
        else:
            through = p['tht_c'] is not None and z0 < top - 0.5 and z1 > top + 1.0
        off = max(abs(dx), abs(dy)) > tol or (abs(seat) > 0.15 and not through)
        if off:
            off_refs.append(ref)
        if ref not in named and (not off or p['fp'] in seen):
            continue
        seen.add(p['fp'])
        th = math.radians(p['rot'])
        c, s = math.cos(th), math.sin(th)
        fx, fy = dx * c - dy * s, dx * s + dy * c                          # into the footprint frame (Y down)
        if p['bottom']:
            fy = -fy                                                       # a flipped footprint is mirrored in Y
        print(f"{ref:7s} {p['fp'][:40]:40s} {'bottom' if p['bottom'] else 'top':6s} rot {p['rot']:6.1f}  "
              f"model {x1 - x0:.2f} x {y1 - y0:.2f} x {z1 - z0:.2f}  shift needed on the board ({dx:+.2f}, {dy:+.2f})  "
              f"underside {seat:+.2f}  ->  add to offset ({fx:+.3f}, {-fy:+.3f}, {(-seat if not p['bottom'] else seat):+.3f})")
    print(f'{len(boxes)} parts with a model and pads checked; tolerance {tol}; '
          f'top-side parts sit at z {top:.2f}, bottom-side at z {bottom:.2f}; '
          f'board outline x {board[0]:.2f}..{board[2]:.2f} y {board[1]:.2f}..{board[3]:.2f}')
    no_body = cfg.get('no_body', {})
    no_box = sorted(r for r in set(parts) - set(boxes) if parts[r]['fp'] not in no_body)
    if no_box:
        print(f'FAIL {len(no_box)} parts with pads but no model in the GLB:', ' '.join(no_box[:40]))
    for ref, fp, why in warns:
        print(f'{"FAIL --strict" if strict else "WARN"} {ref} ({fp}): {why}')
    for ref, fp, why in fails:
        print(f'FAIL {ref} ({fp}): {why}')
    if strict and off_refs:
        print(f'FAIL --strict: {len(off_refs)} parts off by more than {tol} mm or not seated:', ' '.join(off_refs[:40]))
    bad = bool(no_box or fails or (strict and (off_refs or warns)))
    print('fit: FAILED' if bad else 'fit: passed')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

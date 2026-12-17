"""Read-only Reference/Value geometry gate for the calibrated generator symbols.

Uses the emitted/disk S-expression, including explicit property overrides.
No net semantics, KiCad invocation, schematic writes, or per-reference waivers.
Exit 1 means geometry findings; exit 2 means unsupported/unreadable geometry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

# 1.27 mm text: the second line of a normal two-line block is
# 3.45 mm from the drawn body. Two grid pitches allow a local block;
# anything further needs structural layout work, not a distant fallback.
MAX_GAP = 5.08
OWNERSHIP_MARGIN = 1.27


def children(node, tag):
    return [x for x in node if isinstance(x, list) and x and x[0] == tag]


def child(node, tag):
    return next(iter(children(node, tag)), [])


def parse(text):
    stack, roots = [], []
    for token in re.findall(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+', text):
        if token == '(':
            node = []
            (stack[-1] if stack else roots).append(node)
            stack.append(node)
        elif token == ')':
            if not stack:
                raise ValueError('unbalanced S-expression')
            stack.pop()
        else:
            if not stack:
                raise ValueError('token outside S-expression')
            stack[-1].append(json.loads(token) if token.startswith('"') else token)
    if stack or len(roots) != 1:
        raise ValueError('incomplete S-expression')
    return roots[0]


def transform(x, y, rot):
    return {0: (x, -y), 90: (-y, -x), 180: (-x, y), 270: (y, x)}[rot]


def gap(a, b):
    return math.hypot(max(a[0]-b[2], b[0]-a[2], 0),
                      max(a[1]-b[3], b[1]-a[3], 0))


def overlap(a, b):
    # Positive-area overlap; edge contact of conservative boxes is not ink overlap.
    return min(a[2], b[2])-max(a[0], b[0]) > 0.1 and min(a[3], b[3])-max(a[1], b[1]) > 0.1


def body_points(symbol, unit):
    pts = []
    for section in children(symbol, 'symbol'):
        suffix = re.search(r'_(\d+)_(\d+)$', section[1])
        if not suffix or int(suffix[1]) not in (0, unit):
            continue
        if int(suffix[2]) not in (0, 1):
            raise ValueError('alternate symbol styles are not calibrated')
        for elem in section[2:]:
            if not isinstance(elem, list):
                continue
            if elem[0] == 'rectangle':
                pts += [tuple(map(float, child(elem, tag)[1:3])) for tag in ('start','end')]
            elif elem[0] == 'polyline':
                pts += [tuple(map(float, p[1:3])) for p in children(child(elem,'pts'),'xy')]
            elif elem[0] != 'pin':
                raise ValueError(f'uncalibrated body primitive: {elem[0]}')
    if not pts:
        raise ValueError('missing drawn body; pin envelope is not a substitute')
    return pts


def flagged(node, name, bare=True):
    """A yes/no flag of a list in any file layout: a child (name yes) or (name), as KiCad 10 writes
    (hide yes), or, with bare, a bare token as older files write hide."""
    flag = child(node, name)
    if flag and (len(flag) == 1 or flag[1] == 'yes'):
        return True
    return bare and name in node[1:]


def hidden(prop):
    """A property is hidden by (hide yes) at property level (KiCad 10) or in its effects (generator and
    older files); no bare token at property level, where the value itself could read "hide"."""
    return flagged(prop, 'hide', bare=False) or flagged(child(prop, 'effects'), 'hide')


def property_box(prop, rotation):
    effects = child(prop,'effects')
    if hidden(prop):
        return None
    at = child(prop,'at'); size = child(child(effects,'font'),'size')
    x,y,angle = map(float,at[1:4]); h,w = map(float,size[1:3])
    if abs(h-1.27)>0.001 or abs(w-1.27)>0.001 or (angle-rotation)%180 != 0:
        raise ValueError('only calibrated horizontal 1.27 mm fields are supported')
    if '\n' in prop[2]:
        raise ValueError('multiline properties are not calibrated')
    width = sum(1.9 if ord(c)>127 else 1.08 for c in prop[2]) + 0.6
    height = 1.7
    just = child(effects,'justify')[1:]
    # The generator emits centered fields. Fail visibly on a new font/anchor convention.
    if just:
        raise ValueError('non-centered property justification is not calibrated')
    return [x-width/2,y-height/2,x+width/2,y+height/2]


def pin_number_boxes(symbol, unit, x, y, rotation):
    """KiCad 10.0.4: visible 1.27 mm pin numbers above/left of the pin midpoint."""
    if flagged(child(symbol, 'pin_numbers'), 'hide'):
        return []
    boxes = []
    for section in children(symbol, 'symbol'):
        suffix = re.search(r'_(\d+)_(\d+)$', section[1])
        if not suffix or int(suffix[1]) not in (0, unit):
            continue
        for pin in children(section, 'pin'):
            if flagged(pin, 'hide'):
                continue
            at = child(pin, 'at'); px, py, angle = map(float, at[1:4])
            length = float(child(pin, 'length')[1])
            number = child(pin, 'number')
            size = child(child(child(number, 'effects'), 'font'), 'size')
            if any(abs(float(v)-1.27)>0.001 for v in size[1:3]) or angle % 90:
                raise ValueError('uncalibrated pin-number size/angle')
            dx, dy = transform(px + length/2 * round(math.cos(math.radians(angle))),
                               py + length/2 * round(math.sin(math.radians(angle))), rotation)
            width = len(number[1])*1.08 + 0.6
            if (angle + rotation) % 180 == 0:
                cx, cy, hw, hh = x+dx, y+dy-1.1, width/2, 0.85
            else:
                cx, cy, hw, hh = x+dx-1.1, y+dy, 0.85, width/2
            boxes.append(dict(pin=number[1], box=[cx-hw,cy-hh,cx+hw,cy+hh]))
    return boxes


def geometry(text):
    tree = parse(text)
    if tree[0] != 'kicad_sch':
        raise ValueError('expected kicad_sch')
    defs = {n[1]:n for n in children(child(tree,'lib_symbols'),'symbol')}
    parts, fields = [], []
    for inst in children(tree,'symbol'):
        props = {p[1]:p for p in children(inst,'property')}
        ref = props['Reference'][2]
        lib = defs[child(inst,'lib_id')[1]]
        if child(inst,'mirror') or child(lib,'extends'):
            raise ValueError(f'{ref}: mirror/inheritance not calibrated')
        at = child(inst,'at'); x,y = map(float,at[1:3]); rot = int(at[3])
        points = [transform(*p,rot) for p in body_points(lib,int(child(inst,'unit')[1]))]
        box = [x+min(p[0] for p in points), y+min(p[1] for p in points),
               x+max(p[0] for p in points), y+max(p[1] for p in points)]
        power = bool(child(lib,'power')) or ref.startswith('#')
        parts.append(dict(ref=ref,box=box,power=power,at=[x,y],rotation=rot,
                          pin_numbers=pin_number_boxes(lib,int(child(inst,'unit')[1]),x,y,rot)))
        for name in ('Reference','Value'):
            prop=props.get(name)
            if not prop or not prop[2]:
                continue
            box2=property_box(prop,rot)
            if box2 is not None:
                fields.append(dict(ref=ref,field=name,text=prop[2],box=box2,power=power))
    return parts,fields


def check(parts, fields):
    by_ref = {p['ref']:p for p in parts}
    findings=[]
    for f in fields:
        if f['power']:
            continue  # Existing power-axis gate owns this; retain its box as an obstacle.
        own=by_ref[f['ref']]; distance=gap(f['box'],own['box'])
        if distance > MAX_GAP+0.01:
            findings.append(dict(rule='field_too_far',ref=f['ref'],field=f['field'],
                                 own_gap_mm=round(distance,3),limit_mm=MAX_GAP))
        # A resistor field next to its own GND terminal is conventional. Power
        # marks keep their own axis rule and still participate in collision checks.
        others=[(gap(f['box'],p['box']),p['ref']) for p in parts
                if p['ref']!=f['ref'] and not p['power']]
        if others:
            nearest,other=min(others)
            if nearest+OWNERSHIP_MARGIN < distance:
                findings.append(dict(rule='field_nearer_other',ref=f['ref'],field=f['field'],
                                     other=other,own_gap_mm=round(distance,3),other_gap_mm=round(nearest,3)))
        for p in parts:
            if overlap(f['box'],p['box']):
                findings.append(dict(rule='field_over_body',ref=f['ref'],field=f['field'],other=p['ref']))
            for mark in p.get('pin_numbers', []):
                if overlap(f['box'], mark['box']):
                    findings.append(dict(rule='field_over_pin_number', ref=f['ref'], field=f['field'],
                                         other=p['ref'], pin=mark['pin']))
    for i,a in enumerate(fields):
        for b in fields[i+1:]:
            if a['power'] and b['power']:
                continue
            if overlap(a['box'],b['box']):
                findings.append(dict(rule='field_overlap',ref=a['ref'],field=a['field'],
                                     other=b['ref'],other_field=b['field']))
    return findings


def audit_text(text):
    parts,fields=geometry(text)
    findings=check(parts,fields)
    for nc in children(parse(text), 'no_connect'):
        x,y=map(float,child(nc,'at')[1:3]); box=[x-1,y-1,x+1,y+1]
        for f in fields:
            if not f['power'] and overlap(f['box'],box):
                findings.append(dict(rule='field_over_no_connect',ref=f['ref'],field=f['field'],at=[x,y]))
    return dict(parts=len(parts),visible_fields=len(fields),findings=findings)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path,help='one schematic or directory of sheet files')
    ap.add_argument('--json',type=Path,required=True,help='report output (never a source file)')
    args=ap.parse_args()
    paths=sorted(args.source.glob('*.kicad_sch')) if args.source.is_dir() else [args.source]
    if args.json.suffix.lower()!='.json' or any(p.resolve()==args.json.resolve() for p in paths):
        ap.error('output must be a separate .json report')
    sheets=[]; unsupported=[]
    if not paths:
        unsupported.append(dict(file=str(args.source),reason='no schematics found'))
    for p in paths:
        raw=p.read_bytes()
        try:
            sheets.append(dict(file=p.name,sha256=hashlib.sha256(raw).hexdigest(),**audit_text(raw.decode('utf-8-sig'))))
        except (ValueError,KeyError,IndexError) as exc:
            unsupported.append(dict(file=p.name,reason=str(exc)))
    count=sum(len(s['findings']) for s in sheets)
    report=dict(scope='geometry only; no electrical review',max_gap_mm=MAX_GAP,
                ownership_margin_mm=OWNERSHIP_MARGIN,sheets=sheets,unsupported=unsupported,
                finding_count=count,result='unsupported' if unsupported else 'fail' if count else 'pass')
    args.json.parent.mkdir(parents=True,exist_ok=True)
    args.json.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f"Field geometry: {len(sheets)} sheets, {count} findings, {len(unsupported)} unsupported")
    return 2 if unsupported else 1 if count else 0


if __name__=='__main__':
    raise SystemExit(main())

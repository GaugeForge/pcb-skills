"""Audit actual electrical anchors on the project's 1.27 mm connection grid.

Checks embedded symbol pins after rotation, wire endpoints, junctions, labels
and NC markers. Attribute/body positions are intentionally not connection nodes.
Unsupported symbol transforms fail closed. No ref-based exceptions.
"""
import argparse, json, sys
from pathlib import Path

from field_ownership import parse, child, children, transform

GRID=1.27
def on_grid(x):
    return abs(x/GRID-round(x/GRID)) < 1e-6
def audit_text(text):
    t=parse(text); findings=[]
    def point(kind, name, xy, uuid=''):
        xy=list(map(float,xy[:2]))
        if not all(on_grid(v) for v in xy):
            findings.append(dict(kind=kind,item=name,xy_mm=xy,uuid=uuid))
    defs={s[1]:s for s in children(child(t,'lib_symbols'),'symbol')}
    for s in children(t,'symbol'):
        props={p[1]:p[2] for p in children(s,'property')}
        ref=props['Reference']; lib=defs[child(s,'lib_id')[1]]
        if child(s,'mirror') or child(lib,'extends'): raise ValueError('Unsupported transform: '+ref)
        x,y,rot=map(float,child(s,'at')[1:]); unit=int(child(s,'unit')[1])
        for part in children(lib,'symbol'):
            u,style=map(int,part[1].rsplit('_',2)[1:])
            if u not in (0,unit) or style not in (0,1): continue
            for p in children(part,'pin'):
                px,py=map(float,child(p,'at')[1:3]); dx,dy=transform(px,py,int(rot))
                point('pin',ref+'.'+child(p,'number')[1],(x+dx,y+dy),child(s,'uuid')[1])
    for kind in ('wire','junction','label','global_label','hierarchical_label','no_connect'):
        for n in children(t,kind):
            pts=children(child(n,'pts'),'xy') if kind=='wire' else [child(n,'at')]
            for p in pts:
                point(kind,n[1] if 'label' in kind else kind,p[1:],child(n,'uuid')[1])
    return findings
def audit(path):
    result=[]
    for p in sorted(Path(path).glob('*.kicad_sch')):
        for f in audit_text(p.read_text(encoding='utf-8')): result.append(dict(sheet=p.name,**f))
    return result
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('path');ap.add_argument('--json',type=Path);a=ap.parse_args()
    findings=audit(a.path);report=dict(grid_mm=GRID,findings=findings,count=len(findings),result='fail' if findings else 'pass')
    if a.json:a.json.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Connection grid: {len(findings)} off-grid anchors')
    for f in findings[:6]:print(f)
    sys.exit(bool(findings))

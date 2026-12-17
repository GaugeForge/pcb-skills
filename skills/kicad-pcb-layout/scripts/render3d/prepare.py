"""Make a render copy of a KiCad project, give it the 3D models named in the config, check that every part
has a model, and export the board to GLB for Blender.

  python -X utf8 prepare.py [--config render.json] [--allow-missing] [--allow-synthetic] [--anonymize] [--clean-silk]
                            [--suffix TEXT]

The project is only read. It is copied to work/kicad next to the config; in the copy, every footprint named
under "models" gets that model (replacing the one it had, or added). Then every fitted footprint is checked:
a part without a model, or whose model file does not exist, is listed and the script stops (--allow-missing
goes on, for a first look). kicad-cli then writes work/<name><suffix>.glb with copper, solder mask and silkscreen,
without the DNP parts. work/models_used.json records which model each changed part got.

External-preview silkscreen options (applied only to the render copy; the source KiCad project is never touched):
  --anonymize   remove board-level title/author/revision/date silkscreen texts matching "anonymize_patterns" in
                render.json (plus built-in Rev/version/date/author patterns), keeping port labels intact.
  --clean-silk  implies --anonymize, and also hides all footprint reference designators (U/R/C/TP...) and silkscreen
                values on the render copy, leaving only board-level port/panel legends.
  --suffix      append TEXT to the output GLB filename (e.g. --suffix -anon -> work/<name>-anon.glb).

The config (JSON; paths are relative to the config file):

  {
    "name": "myboard",                           output file prefix
    "project": "../myrepo/hardware/kicad/myboard",   the KiCad project directory
    "pcb": "myboard.kicad_pcb",                  optional if the directory holds one board
    "hdri": "downloads/polyhaven/studio_small_09_4k.hdr",      for render.py
    "models": {
      "<footprint name without library>": {
        "model": "downloads/lceda-<date>/C12345_QFN-40.step",
        "offset": [0, 0, 0],                     mm, in the footprint's own frame, X right, Y UP (KiCad's model frame)
        "scale": [1, 1, 1],
        "rotate": [0, 0, 0],                     degrees; a positive Z angle turns the model clockwise seen from above
        "why": "LCEDA model of this part (C12345); LCEDA turns it 270 in its footprint",
        "logo": true,                            an LCEDA model: render.py removes its logo lettering
        "stand_in": "LCEDA has no model for C12345; KiCad library model of the same package",
        "lceda_checked": "C12345: fetch_lceda.py found no 3D model; maker STEP needs a login"
      }
    },
    "no_body": {"TestPoint_Pad_D1.0mm": "a bare pad"}          footprints that have no body by nature
    "ignore": ["fab", "gen"]                     optional: names in the project directory not to copy
  }

"model" may start with {K3D} (KiCad's own 3dmodels directory) or {PROJECT} (the project directory).
"stand_in" marks a model that is not the part's own: such parts are listed at the end, and the list goes to the
user with the pictures. The models' proper home is the project's footprint library; use "models" for what the
project cannot take yet, and note it in the project's task list.

Connectors, jacks, switches and the like (refs.py: references J, P, CN, SW, BT, F, K, X, Y, also J_PWR1, SW_BOOT1)
have no standard package, so their model must be the part's own: the maker's STEP, or LCEDA's (fetch_lceda.py).
For these parts the script stops (exit 1), even with --allow-missing, when
  - a "stand_in" has no "lceda_checked": a non-empty note of the check that found no model of the part itself
    (part number and what the maker's site and fetch_lceda.py returned);
  - a "stand_in" uses a VRML (.wrl) file. Use a real STEP of the same outline. --allow-synthetic overrides this
    file-format check, but still requires "lceda_checked".

Optional: "kicad_cli" and "kicad_3dmodels" when KiCad is not found by itself.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from refs import is_electromech  # noqa: E402


def kicad(cfg):
    """kicad-cli and KiCad's 3dmodels directory."""
    cli, k3d = cfg.get('kicad_cli'), cfg.get('kicad_3dmodels')
    roots = []
    if os.name == 'nt':
        for base in (os.environ.get('LOCALAPPDATA', '') + '/Programs/KiCad', os.environ.get('ProgramFiles', '') + '/KiCad'):
            roots += sorted(glob.glob(base + '/*'), reverse=True)
        for r in roots:
            if (Path(r) / 'bin' / 'kicad-cli.exe').is_file():
                cli = cli or str(Path(r) / 'bin' / 'kicad-cli.exe')
                k3d = k3d or str(Path(r) / 'share' / 'kicad' / '3dmodels')
                break
    elif sys.platform == 'darwin':
        app = Path('/Applications/KiCad/KiCad.app/Contents')
        cli = cli or str(app / 'MacOS' / 'kicad-cli')
        k3d = k3d or str(app / 'SharedSupport' / '3dmodels')
    else:
        cli = cli or shutil.which('kicad-cli')
        k3d = k3d or '/usr/share/kicad/3dmodels'
    if not cli or not Path(cli).is_file():
        raise SystemExit('kicad-cli not found; set "kicad_cli" and "kicad_3dmodels" in the config')
    return Path(cli), Path(k3d)


def block_end(text, start):
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '(':
            depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    raise ValueError('unbalanced S-expression')


def footprints(text):
    """(start, end, library item name) of every footprint block, last first."""
    out, i = [], 0
    while (i := text.find('\n\t(footprint "', i)) >= 0:
        j = i + 2
        k = block_end(text, j)
        name = text[j + len('(footprint "'):text.index('"', j + len('(footprint "'))]
        out.append((j, k, name.split(':')[-1]))
        i = k
    return out[::-1]


def model_entries(fp):
    spans, i = [], 0
    while (i := fp.find('(model ', i)) >= 0:
        e = block_end(fp, i)
        spans.append((i, e))
        i = e
    return spans


def entry(path, offset, scale, rotate):
    xyz = lambda v: ' '.join(f'{x:g}' for x in v)
    return (f'(model "{path}"\n\t\t\t(offset\n\t\t\t\t(xyz {xyz(offset)})\n\t\t\t)\n'
            f'\t\t\t(scale\n\t\t\t\t(xyz {xyz(scale)})\n\t\t\t)\n'
            f'\t\t\t(rotate\n\t\t\t\t(xyz {xyz(rotate)})\n\t\t\t)\n\t\t)')


def reference(fp):
    m = re.search(r'\(property "Reference" "([^"]*)"|\(fp_text reference (?:"([^"]*)"|([^\s()]+))', fp)
    return next(ref for ref in m.groups() if ref is not None) if m else '?'


def resolve(path, copy, k3d):
    """A model path as KiCad would resolve it; None if it uses a variable this script does not know."""
    path = path.replace('${KIPRJMOD}', str(copy))
    path = re.sub(r'\$\{(KICAD\d*_3DMODEL_DIR|KISYS3DMOD)\}', lambda _m: str(k3d), path)
    path = re.sub(r'\$\{(\w+)\}', lambda m: os.environ.get(m.group(1), m.group(0)), path)
    return None if '${' in path else Path(path)


def has_model_file(path):
    # kicad-cli --subst-models takes the STEP file next to a missing VRML one
    return path.is_file() or any(path.with_suffix(s).is_file() for s in ('.step', '.stp', '.STEP', '.stpZ', '.step.gz'))


DEFAULT_ANON_PATTERNS = [
    r'\bRev\.?\s*[A-Z0-9]+\b',
    r'\bv\d+\.\d+(?:\.\d+)?\b',
    r'\b20\d\d[-/.]\d\d(?:[-/.]\d\d)?\b',
    r'\|',
]


def strip_board_texts(text, patterns):
    """Remove top-level (gr_text ...) / (gr_text_box ...) blocks whose string matches any regex in patterns."""
    rx = [re.compile(p, re.I) for p in patterns]
    spans = []
    for kw in ('\n\t(gr_text "', '\n\t(gr_text_box "'):
        i = 0
        while (i := text.find(kw, i)) >= 0:
            j = i + 2
            k = block_end(text, j)
            s0 = j + len(kw) - 3
            # extract quoted string handling escaped quotes
            m = re.match(r'"((?:[^"\\]|\\.)*)"', text[s0:k])
            label = m.group(1) if m else ''
            if any(r.search(label) for r in rx):
                spans.append((i, k, label))
            i = k
    removed = []
    for i, k, label in sorted(spans, key=lambda x: x[0], reverse=True):
        text = text[:i] + text[k:]
        removed.append(label)
    return text, removed[::-1]


def hide_footprint_silk(fp):
    """Hide footprint Reference (and SilkS Value) text in KiCad 6-10 footprint S-expressions."""
    changed = 0
    # KiCad 8-10: (property "Reference" ... ) / (property "Value" ... )
    for prop in ('Reference', 'Value'):
        needle = f'(property "{prop}" '
        i = 0
        while (i := fp.find(needle, i)) >= 0:
            k = block_end(fp, i)
            blk = fp[i:k]
            on_silk = ('"F.SilkS"' in blk or '"B.SilkS"' in blk)
            if (prop == 'Reference' or on_silk) and '(hide yes)' not in blk and '(hide)' not in blk:
                m = re.search(r'(\(layer "[^"]+"\))', blk)
                if m:
                    blk = blk[:m.end()] + '\n\t\t\t(hide yes)' + blk[m.end():]
                    fp = fp[:i] + blk + fp[k:]
                    k = i + len(blk)
                    changed += 1
            i = k
    # KiCad 6-7: (fp_text reference ... ) / (fp_text value ... )
    for kind in ('reference', 'value'):
        needle = f'(fp_text {kind} '
        i = 0
        while (i := fp.find(needle, i)) >= 0:
            k = block_end(fp, i)
            blk = fp[i:k]
            on_silk = ('"F.SilkS"' in blk or '"B.SilkS"' in blk or 'F.SilkS' in blk or 'B.SilkS' in blk)
            if (kind == 'reference' or on_silk) and ' hide' not in blk and '(hide' not in blk:
                m = re.search(r'(\(layer [^\)]+\))', blk)
                if m:
                    blk = blk[:m.end()] + ' hide' + blk[m.end():]
                    fp = fp[:i] + blk + fp[k:]
                    k = i + len(blk)
                    changed += 1
            i = k
    return fp, changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default='render.json')
    ap.add_argument('--allow-missing', action='store_true', help='export even if parts have no model')
    ap.add_argument('--allow-synthetic', action='store_true', help='allow VRML stand-ins with a lceda_checked note')
    ap.add_argument('--anonymize', action='store_true',
                    help='strip board-level title/version/date/author silkscreen text on the render copy')
    ap.add_argument('--clean-silk', action='store_true',
                    help='implies --anonymize and also hides footprint reference designators on the render copy')
    ap.add_argument('--suffix', default='', help='suffix for the exported GLB filename (e.g. -anon)')
    a = ap.parse_args()
    if a.clean_silk:
        a.anonymize = True
    cfg_path = Path(a.config).resolve()
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    here = cfg_path.parent
    project = (here / cfg['project']).resolve()
    if not project.is_dir():
        raise SystemExit(f'not found: {project}')
    cli, k3d = kicad(cfg)
    boards = [cfg['pcb']] if cfg.get('pcb') else [p.name for p in project.glob('*.kicad_pcb') if not p.name.startswith('_')]
    if len(boards) != 1:
        raise SystemExit(f'{project}: {len(boards)} boards; name one as "pcb" in the config')
    work = here / 'work'
    copy = work / 'kicad'
    suffix = a.suffix
    if suffix and not suffix.startswith(('-', '_')):
        suffix = '-' + suffix
    glb = work / f"{cfg['name']}{suffix}.glb"
    work.mkdir(exist_ok=True)
    if copy.exists():
        def writable(func, path, _exc):          # files copied from a read-only library keep that flag
            os.chmod(path, 0o666)
            func(path)
        shutil.rmtree(copy, onexc=writable)
    shutil.copytree(project, copy, ignore=shutil.ignore_patterns(
        '*.lck', '~*', '__pycache__', '*.pdf', '*-backups', '*.zip', '*.glb', *cfg.get('ignore', [])))
    models = copy / 'render_models'
    models.mkdir()
    pcb = copy / boards[0]
    text = pcb.read_text(encoding='utf-8')

    table = {}
    for name, m in cfg.get('models', {}).items():
        src = m['model'].replace('{K3D}', str(k3d)).replace('{PROJECT}', str(project))
        src = Path(src) if Path(src).is_absolute() else here / src
        if not src.is_file():
            raise SystemExit(f'{name}: model file missing: {src}')
        table[name] = (src, m.get('offset', (0, 0, 0)), m.get('scale', (1, 1, 1)), m.get('rotate', (0, 0, 0)), m)

    done, used, missing, stand_ins = {}, {}, {}, {}
    unchecked, vrml_stand_ins = {}, {}
    hidden_silk = 0
    no_body = cfg.get('no_body', {})
    for j, k, name in footprints(text):
        fp = text[j:k]
        ref = reference(fp)
        modified = False
        if name in table:
            src, offset, scale, rotate, m = table[name]
            if not (models / src.name).exists():        # library files are read-only; copy each once
                shutil.copyfile(src, models / src.name)
            new = entry('${KIPRJMOD}/render_models/' + src.name, offset, scale, rotate)
            spans = model_entries(fp)
            if len(spans) > 1:
                raise SystemExit(f'{name}: {len(spans)} models, expected at most one')
            if spans:
                s, e = spans[0]
                fp = fp[:s] + new + fp[e:]
            else:
                close = fp.rindex('\n\t)')
                fp = fp[:close] + '\n\t\t' + new + fp[close:]
            modified = True
            done[name] = done.get(name, 0) + 1
            used[ref] = dict(footprint=name, model=src.name, logo=bool(m.get('logo')), stand_in=m.get('stand_in', ''),
                             lceda_checked=m.get('lceda_checked', ''))
            if m.get('stand_in'):
                stand_ins.setdefault(name, []).append(ref)
        if a.clean_silk:
            fp, n_hid = hide_footprint_silk(fp)
            if n_hid:
                hidden_silk += n_hid
                modified = True
        if modified:
            text = text[:j] + fp + text[k:]
        if re.search(r'\(attr[^)]*\bdnp\b', fp):
            continue
        if name in table and m.get('stand_in') and is_electromech(ref):
            checked = m.get('lceda_checked')
            if not isinstance(checked, str) or not checked.strip():
                unchecked.setdefault(name, []).append(ref)
            if src.suffix.lower() == '.wrl' and not a.allow_synthetic:
                vrml_stand_ins.setdefault((name, src.name), []).append(ref)
        if name in no_body:
            continue
        files = [resolve(re.match(r'\(model "([^"]*)"', fp[s:e]).group(1), copy, k3d) for s, e in model_entries(fp)]
        if not files:
            missing.setdefault((name, 'no model'), []).append(ref)
        for f in files:
            if f is not None and not has_model_file(f):
                missing.setdefault((name, f'file not found: {f.name}'), []).append(ref)
    if a.anonymize:
        pats = list(DEFAULT_ANON_PATTERNS) + list(cfg.get('anonymize_patterns', []))
        if len(cfg.get('name', '')) >= 3:
            pats.append(re.escape(cfg['name']).replace('_', r'[-_ ]?'))
        text, removed = strip_board_texts(text, pats)
        print(f'  anonymize: removed {len(removed)} board text(s): {removed}')
    if a.clean_silk:
        print(f'  clean-silk: hid {hidden_silk} footprint silkscreen label(s)')
    gone = set(table) - set(done)
    if gone:
        raise SystemExit(f'not on the board: {sorted(gone)}; check "models" in the config')
    pcb.write_text(text, encoding='utf-8', newline='\n')
    (work / 'models_used.json').write_text(json.dumps(used, indent=1), encoding='utf-8')
    for name, n in sorted(done.items()):
        print(f'  {n:3d} x {name}  <-  {table[name][0].name}')
    for (name, what), refs in sorted(missing.items()):
        print(f'  MISSING  {name}: {what}  ({len(refs)}: {" ".join(sorted(refs)[:8])}{" ..." if len(refs) > 8 else ""})')
    for name, refs in sorted(stand_ins.items()):
        m = table[name][4]
        print(f'  STAND-IN {name} ({len(refs)}: {" ".join(sorted(refs)[:8])}): {m["stand_in"]}'
              + (f'  [lceda_checked: {m["lceda_checked"]}]' if m.get('lceda_checked') else ''))
    for name, refs in sorted(unchecked.items()):
        print(f'  ERROR    {name} ({" ".join(sorted(refs))}): "stand_in" requires a non-empty "lceda_checked" string. '
              'Get the maker\'s STEP or run fetch_lceda.py <C code> first. If neither has the model, keep the '
              'stand-in and record the check and its result in "lceda_checked"')
    for (name, file), refs in sorted(vrml_stand_ins.items()):
        print(f'  ERROR    {name} ({" ".join(sorted(refs))}): {file} is a VRML stand-in. Use the maker\'s STEP, '
              'fetch_lceda.py <C code>, or a KiCad library STEP of the same outline with "lceda_checked" '
              '(--allow-synthetic permits VRML)')
    if unchecked or vrml_stand_ins:
        raise SystemExit(f'{len(unchecked) + len(vrml_stand_ins)} connector/switch model errors above: no export')
    if missing and not a.allow_missing:
        raise SystemExit(f'{len(missing)} footprints without a usable model: get the real models first '
                         '(or --allow-missing for a first look)')

    cmd = [str(cli), 'pcb', 'export', 'glb', '--include-tracks', '--include-pads', '--include-zones',
           '--include-silkscreen', '--include-soldermask', '--no-dnp', '--subst-models', '--force',
           '-o', str(glb), str(pcb)]
    print('kicad-cli: exporting', glb.name, flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode != 0 or not glb.is_file():
        sys.stdout.write(r.stdout[-3000:] + r.stderr[-3000:])
        raise SystemExit(f'kicad-cli failed ({r.returncode})')
    warn = [l for l in (r.stdout + r.stderr).splitlines() if 'model' in l.lower() and ('not' in l.lower() or 'fail' in l.lower())]
    for l in warn[:20]:
        print('  kicad-cli:', l.strip()[:200])
    print(f'wrote {glb} ({glb.stat().st_size / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()

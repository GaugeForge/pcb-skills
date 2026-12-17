"""Fetch the 3D model (STEP) that LCEDA (lceda.cn, the mainland site) holds for a JLC part number.

  python -X utf8 fetch_lceda.py C12345 [C... ...] [--gap 45] [--out downloads/lceda-<date>] [--show]

For each part number: one request to lceda.cn for the part's component record (which names the footprint the
assembler uses and its 3D model), then one request to the LCEDA model server for the STEP file. Files go to
--out as <part number>_<model name>.step, the component record next to it as .json; a part LCEDA has no model
for leaves <part number>.nomodel with the reason. Parts already fetched are skipped. --show only prints what the
records already in --out say.

Requests are spaced by --gap seconds (keep it at 30 or more). On HTTP 403 or 429, or a verification page, the
script stops at once: do not retry in a loop, do not change headers or address; tell the user. Two requests in a
row without an answer (timeouts) also stop it; run it again later, it picks up where it stopped.

Per model the script prints how LCEDA places it in its footprint:
  centre (dx, dy) mm   the model centre from the footprint origin, X right, Y down (LCEDA's frame). Some records
                       give nonsense here (tens of mm): then centre the model on the pads instead (fit.py);
  z mm                 how far the model is pushed down (pegs and leads below the board);
  turned N             LCEDA turns the model N degrees about Z in its footprint.
In a KiCad footprint drawn the same way round as LCEDA's, the model's "rotate" Z is (360 - N) % 360. If the KiCad
footprint has pin 1 at another corner than LCEDA's footprint (compare the two footprints, not their names), add
the difference; then check pin 1 in a close-up render, and pegs with pegs.py.
"""
import datetime
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = 'https://lceda.cn/api/products/{code}/components?version=6.5.47'
STEP = 'https://modules.lceda.cn/qAxj6KHrDKw4blvCG8QJPs7Y/{uuid}'
UA = {'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json, text/plain, */*'}
UNIT = 0.254        # LCEDA footprint units (10 mil) in mm


def get(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300]
    except (TimeoutError, urllib.error.URLError, OSError) as e:      # no answer: reported, not retried here
        return 0, str(e).encode()


def model_of(record):
    """(uuid, title, attributes) of the 3D model named in a component record, or None."""
    for line in record['result']['packageDetail']['dataStr']['shape']:
        if line.startswith('SVGNODE~'):
            a = json.loads(line.split('~', 1)[1]).get('attrs', {})
            if a.get('uuid'):
                return a['uuid'], a.get('title', ''), a
    return None


def placement(record, attrs):
    head = record['result']['packageDetail']['dataStr']['head']
    try:
        ox, oy = [float(v) for v in attrs['c_origin'].split(',')]
        dx, dy = (ox - float(head['x'])) * UNIT, (oy - float(head['y'])) * UNIT
        z = float(attrs.get('z', 0)) * UNIT
        turn = float(attrs.get('c_rotation', '0,0,0').split(',')[2])
    except (KeyError, ValueError):
        return 'placement not readable'
    return f'centre ({dx:+.3f}, {dy:+.3f}) mm; z {z:+.3f} mm; turned {turn:g}'


def show(out):
    for f in sorted(out.glob('C*.json')):
        record = json.loads(f.read_text(encoding='utf-8'))
        pkg = record['result'].get('packageDetail', {}).get('title', '')
        m = model_of(record)
        print(f'{f.stem}: footprint {pkg}; ' + (f'model {m[1]}; {placement(record, m[2])}' if m else 'no 3D model'))
    for f in sorted(out.glob('C*.nomodel')):
        if not (out / f'{f.stem}.json').exists():
            print(f'{f.stem}: {f.read_text(encoding="utf-8").strip()}')


def main():
    argv = sys.argv[1:]
    gap = float(argv[argv.index('--gap') + 1]) if '--gap' in argv else 45.0
    out = Path(argv[argv.index('--out') + 1] if '--out' in argv
               else f'downloads/lceda-{datetime.date.today().isoformat()}').resolve()
    codes = [a for a in argv if re.fullmatch(r'C\d+', a)]
    if '--show' in argv:
        show(out)
        return 0
    out.mkdir(parents=True, exist_ok=True)
    first = True
    failures = 0
    for code in codes:
        if list(out.glob(f'{code}_*.step')) or (out / f'{code}.nomodel').exists():
            print(code, 'already fetched')
            continue
        if not first:
            time.sleep(gap)
        first = False
        status, body = get(API.format(code=code))
        if status in (403, 429) or b'<html' in body[:200].lower():
            print(f'{code}: HTTP {status} from lceda.cn, stopping. Do not retry in a loop; tell the user.')
            return 2
        if status == 200:
            record = json.loads(body)
            if not record.get('success') or not record.get('result'):
                print(f'{code}: LCEDA has no component record ({str(record)[:100]})', flush=True)
                (out / f'{code}.nomodel').write_text('LCEDA has no component record\n', encoding='utf-8')
                failures = 0
                continue
        else:
            print(f'{code}: HTTP {status}: {body[:120]!r}', flush=True)
            failures += 1
            if failures >= 2:
                print('two requests in a row failed, stopping; run again later')
                return 2
            continue
        failures = 0
        (out / f'{code}.json').write_bytes(body)
        pkg = record['result'].get('packageDetail', {}).get('title', '')
        m = model_of(record)
        if not m:
            print(f'{code}: footprint {pkg}: no 3D model in the record', flush=True)
            (out / f'{code}.nomodel').write_text(f'footprint {pkg}: no 3D model\n', encoding='utf-8')
            continue
        uuid, title, attrs = m
        time.sleep(5)
        status, step = get(STEP.format(uuid=uuid))
        if status in (403, 429):
            print(f'{code}: HTTP {status} from the model server, stopping. Do not retry in a loop; tell the user.')
            return 2
        if status != 200 or not step.startswith(b'ISO-10303'):
            print(f'{code}: model {title}: HTTP {status}, not a STEP file ({step[:60]!r})', flush=True)
            failures += 1
            if failures >= 2:
                print('two requests in a row failed, stopping; run again later')
                return 2
            continue
        name = re.sub(r'[^A-Za-z0-9._-]+', '_', title) or uuid
        (out / f'{code}_{name}.step').write_bytes(step)
        print(f'{code}: footprint {pkg}; model {title}; {len(step):,} bytes; sha256 {hashlib.sha256(step).hexdigest()}; '
              f'{placement(record, attrs)}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())

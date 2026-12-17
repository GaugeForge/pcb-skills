"""把 panelize.py 出的嘉立创 Gerber 和钻孔逐块和原板比对，用的是独立于 KiCad 出图的渲染（pygerber）。

用法（先跑 panelize.py）：
    python -I verify_panel.py path/to/panel.json

原板 Gerber：配置里给了 gerbers（设计者下单用的那套，压缩包或目录）就用它；没给就用 kicad-cli 从原板
.kicad_pcb 导出到 <output_dir>/orig/<板>/ 再比。前者更好：查的是"拼板和设计者自己出的生产文件一样"。

做法：原板 Gerber 在文本上平移到拼板位置，和拼板加同样两个定位点，在同一个画框里按 40 像素/mm 渲染，
逐像素比每块板的窗口（板框外扩 1 mm）。预计有两类差异，单独归类：
- 阻焊层：邮票孔是无铜孔，KiKit 给它开了和孔一样大的阻焊窗；
- 丝印层：KiKit 的嘉立创出图设置扣掉阻焊开窗里的丝印，原板出图时可能没扣。
板窗口以外只许有邮票孔的阻焊窗、外框上的定位孔和 Mark 点。其余任何像素差异都算问题。
钻孔逐个对：原板的金属化孔、无铜孔全部要在拼板上找到；拼板的无铜孔只能是原板的、定位孔或邮票孔。
邮票孔不许落在 no_tab_edges 上；孔边到铜不小于 min_mousebite_copper_mm（按像素算，比实际小约 0.03 mm，
判定时已留出；精确的检查是 panelize.py 跑的 KiCad DRC，原板的 hole_clearance 规则会报离孔太近的铜）。

结果写到 <output_dir>/verify.json，有差异的层存图到 <output_dir>/verify/。最后打印结论，有问题时退出码为 1。
只比两层板的外层；多层板的内层不比，会打印提示。
"""
import json
import math
import pathlib
import subprocess
import sys

import numpy as np
from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gerber_check as V   # noqa: E402
from panel_config import Config, find_kicad_cli   # noqa: E402

DPMM = V.DPMM = 40
# (原板文件名后缀的几种写法, KiKit 嘉立创出图的文件名后缀)
LAYERS = {
    'F_Cu': (['-F_Cu.gtl', '-F_Cu.gbr'], 'CuTop.gtl'),
    'B_Cu': (['-B_Cu.gbl', '-B_Cu.gbr'], 'CuBottom.gbl'),
    'F_Mask': (['-F_Mask.gts', '-F_Mask.gbr'], 'MaskTop.gts'),
    'B_Mask': (['-B_Mask.gbs', '-B_Mask.gbr'], 'MaskBottom.gbs'),
    'F_Paste': (['-F_Paste.gtp', '-F_Paste.gbr'], 'PasteTop.gtp'),
    'B_Paste': (['-B_Paste.gbp', '-B_Paste.gbr'], 'PasteBottom.gbp'),
    'F_Silk': (['-F_Silkscreen.gto', '-F_Silkscreen.gbr', '-F_SilkS.gto', '-F_SilkS.gbr'], 'SilkTop.gto'),
    'B_Silk': (['-B_Silkscreen.gbo', '-B_Silkscreen.gbr', '-B_SilkS.gbo', '-B_SilkS.gbr'], 'SilkBottom.gbo'),
}
EDGE = ['-Edge_Cuts.gm1', '-Edge_Cuts.gbr']
PTH, NPTH = ['-PTH.drl'], ['-NPTH.drl']
MASK_OF = {'F_Silk': 'F_Mask', 'B_Silk': 'B_Mask'}


def export_originals(cfg, k):
    """没给原板 Gerber 时，用 kicad-cli 从 .kicad_pcb 导出一套（4.6 格式、公制、PTH 和 NPTH 分开）。"""
    d = cfg.out / 'orig' / k
    d.mkdir(parents=True, exist_ok=True)
    cli, pcb = str(find_kicad_cli()), str(cfg.boards[k]['pcb'])
    layers = 'F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts'
    subprocess.run([cli, 'pcb', 'export', 'gerbers', '--output', str(d), '--layers', layers, pcb],
                   check=True, capture_output=True)
    subprocess.run([cli, 'pcb', 'export', 'drill', '--output', str(d) + '/', '--format', 'excellon',
                    '--excellon-units', 'mm', '--excellon-zeros-format', 'decimal', '--excellon-separate-th', pcb],
                   check=True, capture_output=True)
    return d


def main(cfg_path):
    cfg = Config(cfg_path)
    km = cfg.manifest()
    P = km['panel']
    B = km['boards']
    GD, NAME = cfg.gerber_dir, cfg.name
    MB_D = P['params']['mousebite_drill_mm']
    TOOL_D = P['params']['tooling_drill_mm']
    TOOL_POS = [tuple(q) for q in P['tooling_positions']]
    FID_POS = [tuple(q) for q in P['fiducial_positions']]
    FID_CU, FID_OPEN = P['params']['fiducial_copper_mm'], P['params']['fiducial_opening_mm']
    outdir = cfg.out / 'verify'
    outdir.mkdir(exist_ok=True)

    src = {}
    for k in B:
        g = cfg.boards[k]['gerbers']
        src[k] = g if g else export_originals(cfg, k)
    orig = lambda k, sufs: V.find_member_text(src[k], sufs)

    def transform(k):
        edge = orig(k, EDGE)
        assert edge, f'{k} 的原板 Gerber 里没有板框文件'
        x0, y0, _, _ = V.outline_bbox_text(edge)
        px0, py0 = B[k]['rect_on_panel'][:2]
        return px0 - x0, py0 - y0

    shift = {k: transform(k) for k in B}

    def moved(text, k):
        assert '%FSLAX46Y46*%' in text and '%MOMM*%' in text, f'{k}：只处理 4.6 格式、公制的 Gerber'
        ox, oy = (round(v * 1e6) for v in shift[k])
        sub = lambda m: f'{m.group(1)}{int(m.group(2)) + (ox if m.group(1) == "X" else oy if m.group(1) == "Y" else 0)}'
        return '\n'.join(l if l.startswith(('%', 'G04')) else V.COORD.sub(sub, l) for l in text.splitlines()) + '\n'

    def drills(k, sufs):
        t = orig(k, sufs)
        dx, dy = shift[k]
        return {(round(x + dx, 3), round(y + dy, 3), d) for x, y, d in (V.parse_excellon_text(t) if t else [])}

    W, H = P['size_mm']
    bl, tr = (-3.0, -3.0), (W + 3.0, H + 3.0)
    res = {'layers': {}, 'drills': {}, 'mousebites': {}, 'outline': {}}
    problems = []

    # 无铜孔分三类：原板自己的、外框上的定位孔、邮票孔
    rnd = lambda s: {(round(x, 3), round(y, 3), d) for x, y, d in s}
    npth = V.parse_excellon(GD / f'{NAME}-NPTH.drl')
    orig_npth = set().union(*(drills(k, NPTH) for k in B))
    tool_set = {(round(x, 3), round(y, 3)) for x, y in TOOL_POS}
    rest = [(x, y, d) for x, y, d in npth if (round(x, 3), round(y, 3), d) not in orig_npth]
    tools = [(x, y) for x, y, d in rest if (round(x, 3), round(y, 3)) in tool_set and abs(d - TOOL_D) < 1e-6]
    mb = [(x, y) for x, y, d in rest if (round(x, 3), round(y, 3)) not in tool_set and abs(d - MB_D) < 1e-6]
    if len(tools) != len(TOOL_POS):
        problems.append(f'定位孔对不上：找到 {len(tools)} 个，应有 {len(TOOL_POS)} 个')
    unclassified = len(npth) - len(orig_npth & rnd(npth)) - len(tools) - len(mb)
    if unclassified:
        problems.append(f'{unclassified} 个无铜孔归不了类')

    renders = {}
    for key, (osufs, psuf) in LAYERS.items():
        ptext = (GD / f'{NAME}-{psuf}').read_text(encoding='utf-8')
        pm = V.render_registered(ptext, bl, tr) if V.has_objects(ptext) else None
        renders[psuf] = pm
        for k in B:
            otext = orig(k, osufs)
            name = f'{k} {key}'
            if not otext or not V.has_objects(otext):
                res['layers'][name] = dict(orig_px=0, panel_layer_empty=pm is None, note='原板这一层是空的')
                continue
            am, aa, ab = V.render_registered(moved(otext, k), bl, tr)
            if pm is None:
                problems.append(f'{name}：原板有图形，拼板这一层是空的')
                continue
            m, pa, pb = pm
            assert am.shape == m.shape and abs(aa - pa) < 1e-6 and abs(ab - pb) < 1e-6
            x0, y0, x1, y1 = B[k]['rect_on_panel']
            c0, c1 = int(math.floor(pa + DPMM * (x0 - 1))), int(math.ceil(pa + DPMM * (x1 + 1)))
            r0, r1 = int(math.floor(pb - DPMM * (y1 + 1))), int(math.ceil(pb - DPMM * (y0 - 1)))
            A, Bm = am[r0:r1, c0:c1], m[r0:r1, c0:c1]
            diff = A ^ Bm
            explained = np.zeros_like(diff)
            note = []
            if 'Mask' in key:
                holes = disk_mask(m.shape, pa, pb, mb, MB_D / 2 + 0.1)[r0:r1, c0:c1]
                explained |= diff & holes & Bm & ~A
                note.append('邮票孔的阻焊开窗')
            if key in MASK_OF:
                mt = orig(k, LAYERS[MASK_OF[key]][0])
                if mt and V.has_objects(mt):
                    mm_, *_ = V.render_registered(moved(mt, k), bl, tr)
                    explained |= diff & A & ~Bm & dilate(mm_[r0:r1, c0:c1], 2)
                    note.append('阻焊开窗里的丝印被扣掉')
            unexplained = diff & ~explained
            res['layers'][name] = dict(orig_px=int(A.sum()), panel_px=int(Bm.sum()), diff_px=int(diff.sum()),
                                       explained_px=int(explained.sum()), unexplained_px=int(unexplained.sum()),
                                       explained_as=note)
            if unexplained.any():
                problems.append(f'{name}：{int(unexplained.sum())} 个像素的差异解释不了（图在 verify/）')
            if diff.any():
                img = np.zeros(A.shape + (3,), np.uint8)
                img[A & Bm] = (200, 200, 200); img[explained] = (0, 170, 0); img[unexplained] = (255, 0, 0)
                Image.fromarray(img).save(outdir / f'diff_{k}_{key}.png')
        if pm is not None:   # 板窗口以外：只许有邮票孔的阻焊窗、定位孔的阻焊窗、Mark 点的铜和开窗
            m, pa, pb = pm
            inside = np.zeros_like(m)
            for k in B:
                x0, y0, x1, y1 = B[k]['rect_on_panel']
                c0, c1 = int(math.floor(pa + DPMM * (x0 - 0.05))), int(math.ceil(pa + DPMM * (x1 + 0.05)))
                r0, r1 = int(math.floor(pb - DPMM * (y1 + 0.05))), int(math.ceil(pb - DPMM * (y0 - 0.05)))
                inside[r0:r1, c0:c1] = True
            outside = m & ~inside
            if 'Mask' in key:
                outside &= ~disk_mask(m.shape, pa, pb, mb, MB_D / 2 + 0.1)
                outside &= ~(disk_mask(m.shape, pa, pb, TOOL_POS, TOOL_D / 2 + 0.1) |
                             disk_mask(m.shape, pa, pb, FID_POS, FID_OPEN / 2 + 0.1))
            if 'Cu' in key:
                outside &= ~disk_mask(m.shape, pa, pb, FID_POS, FID_CU / 2 + 0.1)
            res['layers'][f'panel {key} outside boards'] = dict(px=int(outside.sum()))
            if outside.any():
                problems.append(f'拼板 {key} 层在板窗口以外多出 {int(outside.sum())} 个像素')

    # 钻孔
    pan_pth = rnd(V.parse_excellon(GD / f'{NAME}-PTH.drl'))
    expect = set()
    for k in B:
        mp = drills(k, PTH)
        miss = len(mp - pan_pth)
        res['drills'][f'{k} PTH'] = dict(orig=len(mp), missing_on_panel=miss)
        expect |= mp
        mn = drills(k, NPTH)
        miss_n = len(mn - rnd(npth))
        res['drills'][f'{k} NPTH'] = dict(orig=len(mn), missing_on_panel=miss_n)
        if miss or miss_n:
            problems.append(f'{k}：拼板上少了 {miss} 个金属化孔、{miss_n} 个无铜孔')
    extra = len(pan_pth - expect)
    res['drills']['panel PTH'] = dict(total=len(pan_pth), extra=extra)
    res['drills']['panel NPTH'] = dict(total=len(npth), from_boards=len(orig_npth & rnd(npth)),
                                       mousebites=len(mb), tooling=len(tools))
    if extra:
        problems.append(f'拼板多出 {extra} 个金属化孔')

    # 邮票孔：在哪块板的哪条边上，有没有落在 no_tab_edges 上，孔边离铜多远
    def nearest_edge(x, y):
        best = None
        for k, v in B.items():
            x0, y0, x1, y1 = v['rect_on_panel']
            for e, d in (('left', x - x0), ('right', x1 - x), ('bottom', y - y0), ('top', y1 - y)):
                span = (y0 - 0.5 <= y <= y1 + 0.5) if e in ('left', 'right') else (x0 - 0.5 <= x <= x1 + 0.5)
                if span and (best is None or abs(d) < abs(best[2])):
                    best = (k, e, d)
        return best
    offs, on_edge, per_board = [], 0, {}
    for x, y in mb:
        k, e, d = nearest_edge(x, y)
        offs.append(d)
        on_edge += e in B[k]['no_tab_edges']
        per_board[k] = per_board.get(k, 0) + 1
    clear = []
    for psuf in ('CuTop.gtl', 'CuBottom.gbl'):
        if renders[psuf] is None:
            continue
        m, pa, pb = renders[psuf]
        rr, cc = np.nonzero(m)
        X, Y = (cc + 0.5 - pa) / DPMM, (pb - (rr + 0.5)) / DPMM
        for hx, hy in mb:
            sel = (np.abs(X - hx) < 2) & (np.abs(Y - hy) < 2)
            if sel.any():
                clear.append(float(np.hypot(X[sel] - hx, Y[sel] - hy).min()) - MB_D / 2 - 0.5 / DPMM)
    min_clear = round(min(clear), 3) if clear else None
    res['mousebites'] = dict(holes=len(mb), per_board=per_board, on_no_tab_edges=on_edge,
                             signed_distance_from_board_edge_mm=[round(min(offs), 3), round(max(offs), 3)] if offs else None,
                             min_hole_edge_to_copper_mm_raster=min_clear,
                             note='距离为正指孔心在板内，负指在缝里；离铜的距离按像素算，比实际小约 0.03 mm'
                                  '（实际 0.25 报 0.22，实际 0.20 报 0.17）；精确的检查是 KiCad DRC 的 hole_clearance')
    if on_edge:
        problems.append(f'{on_edge} 个邮票孔落在 no_tab_edges 上')
    lim = P['params']['min_mousebite_copper_mm']
    if min_clear is not None and min_clear < lim - 0.04:   # 留出按像素算偏小的 0.03 mm
        problems.append(f'邮票孔边到铜最近约 {min_clear + 0.03:.2f} mm（按像素算报 {min_clear}），小于 {lim} mm')

    # 板框：每块板的四条边有多少落在拼板板框上（要铣出来）
    em, ea, eb = V.render_registered((GD / f'{NAME}-EdgeCuts.gm1').read_text(encoding='utf-8'), bl, tr)
    em = dilate(em, 1)
    for k, v in B.items():
        x0, y0, x1, y1 = v['rect_on_panel']
        edges = {'left': [(x0, y) for y in np.arange(y0 + 0.05, y1, 0.05)],
                 'right': [(x1, y) for y in np.arange(y0 + 0.05, y1, 0.05)],
                 'bottom': [(x, y0) for x in np.arange(x0 + 0.05, x1, 0.05)],
                 'top': [(x, y1) for x in np.arange(x0 + 0.05, x1, 0.05)]}
        o = {}
        for e, pts in edges.items():
            hit = sum(em[int(eb - DPMM * y), int(ea + DPMM * x)] for x, y in pts)
            o[e] = dict(length_mm=round(len(pts) * 0.05, 2), on_outline_mm=round(hit * 0.05, 2))
            if e in v['no_tab_edges'] and hit < len(pts) - 2:
                problems.append(f'{k} 的 {e} 边是 no_tab_edges，但没有全长铣出来')
        res['outline'][k] = o

    if any(B[k]['copper_layers'] > 2 for k in B):
        print('提示：有多层板，内层没有比对')
    res['problems'] = problems
    (cfg.out / 'verify.json').write_bytes(json.dumps(res, indent=1, ensure_ascii=False).encode('utf-8'))
    unexplained_total = sum(v.get('unexplained_px', 0) for v in res['layers'].values())
    d = res['drills']
    print(f"解释不了的像素 {unexplained_total}；金属化孔 {d['panel PTH']['total']} 个，多出 {d['panel PTH']['extra']}；"
          f"无铜孔 {d['panel NPTH']['total']} 个 = 原板 {d['panel NPTH']['from_boards']} + 邮票孔 {len(mb)} + 定位孔 {len(tools)}；"
          f"邮票孔落在 no_tab_edges 上 {on_edge} 个，孔边离铜最近 {min_clear} mm")
    if problems:
        print('有问题：')
        for q in problems:
            print('  -', q)
        sys.exit(1)
    print('通过：拼板上每块板的各层、钻孔和原板一致，多出来的只有邮票孔、定位孔和 Mark 点。')


def disk_mask(shape, a, b, pts, r):
    m = np.zeros(shape, bool)
    rr, cc = np.ogrid[:shape[0], :shape[1]]
    for (x, y) in pts:
        c, r0 = a + DPMM * x, b - DPMM * y
        rad = r * DPMM
        sl_r = slice(max(0, int(r0 - rad - 2)), int(r0 + rad + 3))
        sl_c = slice(max(0, int(c - rad - 2)), int(c + rad + 3))
        m[sl_r, sl_c] |= (rr[sl_r] + 0.5 - r0) ** 2 + (cc[:, sl_c] + 0.5 - c) ** 2 <= rad ** 2
    return m


def dilate(m, n=1):
    for _ in range(n):
        d = m.copy()
        d[1:, :] |= m[:-1, :]; d[:-1, :] |= m[1:, :]
        d[:, 1:] |= m[:, :-1]; d[:, :-1] |= m[:, 1:]
        m = d
    return m


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])

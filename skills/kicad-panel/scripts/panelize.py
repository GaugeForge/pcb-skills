"""按拼板配置（panel.json）用 KiKit 把几块 .kicad_pcb 拼成一块带闭环外框的拼板，出嘉立创生产文件。

用法（Python 环境见同目录 requirements.txt）：
    python -I panelize.py path/to/panel.json

做这几件事，结果都写到配置里的 output_dir：
1. 读每块板的层数、板厚和设计规则，列表打印；不一样的标出来（KiKit 只能从一块板继承设计规则）。
2. 按网格排板：格子宽取这一列最宽的板，高取这一行最高的板，每块板在格子里居中，全部正放。
3. 加连接筋和邮票孔：竖向筋在同一列里对齐，no_tab_edges 列出的边（装边缘接头的边）不放筋；
   铣刀圆角、闭环外框、外框四角定位孔、外框上的 Mark 点。
4. 存拼板工程 <name>.kicad_pcb，照抄 design_rules_from 那块板的 .kicad_dru。
5. 跑 KiCad DRC：拼板一份（drc.json），每块原板各一份（drc_sources/），按类别对比打印。
6. 按 KiKit 的嘉立创设置出 Gerber 和钻孔（jlcpcb/gerber/），打包成 jlcpcb/<name>-gerbers.zip。
   去掉 CmtUser 层：KiKit 在这层画 V 割线，这里不用 V 割，原板在这层上只有封装说明文字。
7. 写 manifest.json：拼板尺寸、每块板在拼板上的位置、连接筋、定位孔和 Mark 点位置、输入输出文件的 SHA-256。

只读原板文件，不改它们。拼板坐标：mm，零点在外框左下角，Y 向上（和 Gerber 一致）。
"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import zipfile
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from panel_config import Config, find_kicad_cli   # noqa: E402

import pcbnew   # noqa: E402
from shapely.ops import unary_union   # noqa: E402
from kikit.common import fromDegrees, fromMm, toMm   # noqa: E402
from kikit.export import exportSettingsJlcpcb, fullGerberPlotPlan, gerberImpl   # noqa: E402
from kikit.panelize import Origin, Panel   # noqa: E402


def sha256(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


def board_info(pcb):
    """板框外形（多边形，不含线宽）的宽高，以及层数、板厚、几条主要设计规则（mm）。"""
    b = pcbnew.LoadBoard(str(pcb))
    ps = pcbnew.SHAPE_POLY_SET()
    assert b.GetBoardPolygonOutlines(ps, False), f'{pcb} 的板框不闭合'
    bb = ps.BBox()
    ds = b.GetDesignSettings()
    rules = {}
    for k in ('m_MinClearance', 'm_TrackMinWidth', 'm_ViasMinSize', 'm_MinThroughDrill', 'm_HoleClearance',
              'm_HoleToHoleMin', 'm_CopperEdgeClearance'):
        v = getattr(ds, k, None)
        rules[k[2:]] = round(toMm(v), 4) if isinstance(v, int) else None
    dru = pathlib.Path(pcb).with_suffix('.kicad_dru')
    return dict(size=(toMm(bb.GetWidth()), toMm(bb.GetHeight())),
                copper_layers=b.GetCopperLayerCount(), thickness=round(toMm(ds.GetBoardThickness()), 4),
                rules=rules, dru_sha256=sha256(dru) if dru.exists() else None)


def tab_offsets(L):
    """一段长 L 的边上连接筋相对中心的位置：不到 20 mm 放 1 根，20–60 mm 放 2 根（各在 L/4 处），再长放 3 根。"""
    if L < 20:
        return [0.0]
    if L < 60:
        return [-L / 4, L / 4]
    return [-L / 3, 0.0, L / 3]


def layout(cfg, sizes):
    """每块板在拼板上的矩形 (x0, y0, x1, y1)，格子中心，列宽、行高，外框内边、外边。"""
    G, gap, fw = cfg.grid, cfg.p['gap_mm'], cfg.p['frame_width_mm']
    nrow, ncol = len(G), len(G[0])
    colw = [max((sizes[G[r][c]][0] for r in range(nrow) if G[r][c]), default=0) for c in range(ncol)]
    rowh = [max((sizes[k][1] for k in row if k), default=0) for row in G]
    m = fw + gap
    xs = [m + sum(colw[:c]) + gap * c for c in range(ncol)]
    inner_h = sum(rowh) + gap * (nrow - 1)
    ys_top = [m + inner_h - sum(rowh[:r]) - gap * r for r in range(nrow)]   # 行从上往下排，Y 向上
    rects, cells = {}, {}
    for r, row in enumerate(G):
        for c, k in enumerate(row):
            if not k:
                continue
            w, h = sizes[k]
            cx, cy = xs[c] + colw[c] / 2, ys_top[r] - rowh[r] / 2
            rects[k] = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
            cells[k] = (r, c, cx, cy)
    inner_w = sum(colw) + gap * (ncol - 1)
    frame_in = (fw, fw, fw + 2 * gap + inner_w, fw + 2 * gap + inner_h)
    frame_out = (0.0, 0.0, frame_in[2] + fw, frame_in[3] + fw)
    return rects, cells, colw, rowh, frame_in, frame_out


def plan_tabs(cfg, rects, cells, frame_in):
    """列出所有连接筋：dict(board, other, edge, pos, target)。other 是 'frame' 或另一块板；
    target 是筋伸到的那条线（外框内边或邻板的边）的坐标。"""
    G, p = cfg.grid, cfg.p
    free = lambda k, e: e not in cfg.boards[k]['no_tab_edges']
    tabs = []
    nrow, ncol = len(G), len(G[0])
    for c in range(ncol):
        col = [G[r][c] for r in range(nrow) if G[r][c]]
        if not col:
            continue
        overlap = min(rects[k][2] - rects[k][0] for k in col)
        cx = cells[col[0]][2]
        xs = [round(cx + o, 3) for o in tab_offsets(overlap)]
        for r in range(nrow):
            k = G[r][c]
            if not k:
                continue
            up = G[r - 1][c] if r > 0 else 'frame'
            down = G[r + 1][c] if r < nrow - 1 else 'frame'
            if up == 'frame' and free(k, 'top') and frame_in[3] - rects[k][3] <= p['max_frame_tab_mm']:
                tabs += [dict(board=k, other='frame', edge='top', pos=x, target=frame_in[3]) for x in xs]
            if down == 'frame' and free(k, 'bottom') and rects[k][1] - frame_in[1] <= p['max_frame_tab_mm']:
                tabs += [dict(board=k, other='frame', edge='bottom', pos=x, target=frame_in[1]) for x in xs]
            if down not in (None, 'frame') and free(k, 'bottom') and free(down, 'top'):
                tabs += [dict(board=k, other=down, edge='bottom', pos=x, target=rects[down][3]) for x in xs]
    names = list(rects)
    for k in names:
        x0, y0, x1, y1 = rects[k]
        ys = [round((y0 + y1) / 2 + o, 3) for o in tab_offsets(y1 - y0)]
        between_left = any(rects[o][2] <= x0 and rects[o][1] < y1 and rects[o][3] > y0 for o in names if o != k)
        between_right = any(rects[o][0] >= x1 and rects[o][1] < y1 and rects[o][3] > y0 for o in names if o != k)
        if free(k, 'left') and not between_left and x0 - frame_in[0] <= p['max_frame_tab_mm']:
            tabs += [dict(board=k, other='frame', edge='left', pos=y, target=frame_in[0]) for y in ys]
        if free(k, 'right') and not between_right and frame_in[2] - x1 <= p['max_frame_tab_mm']:
            tabs += [dict(board=k, other='frame', edge='right', pos=y, target=frame_in[2]) for y in ys]
    if p['tabs_between_columns']:
        for r in range(nrow):
            for c in range(ncol - 1):
                a, b = G[r][c], G[r][c + 1]
                if not (a and b) or not (free(a, 'right') and free(b, 'left')):
                    continue
                if rects[b][0] - rects[a][2] > p['max_board_tab_mm']:
                    continue
                lo, hi = max(rects[a][1], rects[b][1]), min(rects[a][3], rects[b][3])
                ys = [round((lo + hi) / 2 + o, 3) for o in tab_offsets(hi - lo)]
                tabs += [dict(board=a, other=b, edge='right', pos=y, target=rects[b][0]) for y in ys]
    return tabs


def kp_factory(cfg):
    X0, Y0 = cfg.p['origin_kicad_mm']
    return lambda x, y: (fromMm(X0 + x), fromMm(Y0 - y))   # 拼板坐标 → KiCad 内部单位（Y 向下）


def build_tab(panel, kp, idx, t, tab_w):
    """从目标线（外框内边或邻板边）往板里建一根筋，返回 (筋多边形, 板边上的切线)。目标线往外再伸 0.01 mm。"""
    eps, e = 0.01, t['edge']
    if e == 'top':
        origin, direction = (t['pos'], t['target'] + eps), (0, 1)       # KiCad Y 向下：往下伸进板
    elif e == 'bottom':
        origin, direction = (t['pos'], t['target'] - eps), (0, -1)
    elif e == 'left':
        origin, direction = (t['target'] - eps, t['pos']), (1, 0)
    else:
        origin, direction = (t['target'] + eps, t['pos']), (-1, 0)
    return panel.substrates[idx].tab(kp(*origin), direction, fromMm(tab_w), None)


def back_tab(t, rects):
    """板到板的筋，从另一块板那一侧再建一次，取那一侧的切线。"""
    o, k = t['other'], t['board']
    if t['edge'] == 'bottom':
        return dict(board=o, edge='top', pos=t['pos'], target=rects[k][1])
    assert t['edge'] == 'right'
    return dict(board=o, edge='left', pos=t['pos'], target=rects[k][2])


def run_drc(cli, pcb, out):
    subprocess.run([str(cli), 'pcb', 'drc', '--format', 'json', '--severity-all', '--units', 'mm',
                    '--output', str(out), str(pcb)], check=True, capture_output=True)
    d = json.loads(pathlib.Path(out).read_text(encoding='utf-8'))
    c = Counter()
    for sec in ('violations', 'unconnected_items', 'schematic_parity'):
        for v in d.get(sec, []):
            c[(v.get('severity', '?'), v.get('type', sec))] += 1
    return c


def main(cfg_path):
    cfg = Config(cfg_path)
    p, out = cfg.p, cfg.out
    out.mkdir(parents=True, exist_ok=True)
    src_hash_before = {k: sha256(b['pcb']) for k, b in cfg.boards.items()}

    # 1. 各板参数
    info = {k: board_info(cfg.boards[k]['pcb']) for k in cfg.order}
    print('板                      宽×高 mm        层  板厚   规则（最小线宽/最小钻孔/孔间距/铜到板边）  .kicad_dru')
    for k in cfg.order:
        i, r = info[k], info[k]['rules']
        print(f"{k:22s}  {i['size'][0]:7.3f}×{i['size'][1]:<7.3f}  {i['copper_layers']}  {i['thickness']:.3f}  "
              f"{r['TrackMinWidth']}/{r['MinThroughDrill']}/{r['HoleToHoleMin']}/{r['CopperEdgeClearance']}"
              f"  {(i['dru_sha256'] or '无')[:8]}")
    ref = info[cfg.rules_from]
    for k in cfg.order:
        if (info[k]['copper_layers'], info[k]['thickness']) != (ref['copper_layers'], ref['thickness']):
            sys.exit(f'{k} 的层数或板厚和 {cfg.rules_from} 不同，不能放进同一单')
        diff = [f for f in ('rules', 'dru_sha256') if info[k][f] != ref[f]]
        if diff:
            print(f'注意：{k} 的 {diff} 和 {cfg.rules_from} 不同。KiKit 只继承 {cfg.rules_from} 的设计规则，'
                  f'拼板 DRC 对 {k} 不作数，先问设计者。')

    # 2. 布局和连接筋
    sizes = {k: info[k]['size'] for k in cfg.order}
    rects, cells, colw, rowh, frame_in, frame_out = layout(cfg, sizes)
    tabs = plan_tabs(cfg, rects, cells, frame_in)
    per_board = Counter(t['board'] for t in tabs) + Counter(t['other'] for t in tabs if t['other'] != 'frame')
    for k in cfg.order:
        n = per_board.get(k, 0)
        if n == 0:
            sys.exit(f'{k} 一根连接筋都没有：换个位置，或者设 tabs_between_columns，或者检查 no_tab_edges')
        if n == 1:
            print(f'注意：{k} 只有 1 根连接筋，嘉立创要求至少对称放 2 组')

    # 3. 拼板
    kp = kp_factory(cfg)
    panel = Panel(str(cfg.panel_pcb))
    index = {}
    for i, k in enumerate(cfg.order):
        x0, y0, x1, y1 = rects[k]
        cx, cy = kp((x0 + x1) / 2, (y0 + y1) / 2)
        src = str(cfg.boards[k]['pcb'])
        panel.appendBoard(src, pcbnew.VECTOR2I(cx, cy), origin=Origin.Center, rotationAngle=fromDegrees(0),
                          tolerance=fromMm(p['board_tolerance_mm']), inheritDrc=(k == cfg.rules_from))
        if k == cfg.rules_from:
            panel.inheritDesignSettings(pcbnew.LoadBoard(src))
            panel.inheritProperties(pcbnew.LoadBoard(src))
        index[k] = len(panel.substrates) - 1

    polys, cuts = [], []
    for t in tabs:
        poly, cut = build_tab(panel, kp, index[t['board']], t, p['tab_width_mm'])
        polys.append(poly); cuts.append(cut)
        if t['other'] != 'frame':
            bt = back_tab(t, rects)
            poly2, cut2 = build_tab(panel, kp, index[bt['board']], bt, p['tab_width_mm'])
            polys.append(poly2); cuts.append(cut2)
    panel.forwardTabs.extend(polys)
    panel.boardSubstrate.union(unary_union(polys))
    # 铣刀圆角要在建外框之前加：建了外框再加，外框外角的坐标会挪几微米，KiCad DRC 报板框自相交
    panel.addMillFillets(fromMm(p['mill_radius_mm']))
    fw, gap = fromMm(p['frame_width_mm']), fromMm(p['gap_mm'])
    panel.makeFrame(fw, fw, gap, gap)   # 返回的跨外框切线不用，外框保持闭环
    panel.makeMouseBites(cuts, diameter=fromMm(p['mousebite_drill_mm']), spacing=fromMm(p['mousebite_pitch_mm']),
                         offset=fromMm(p['mousebite_offset_mm']), prolongation=fromMm(0))
    panel.addCornerTooling(4, fromMm(p['tooling_offset_mm']), fromMm(p['tooling_offset_mm']),
                           fromMm(p['tooling_drill_mm']))
    panel.addCornerFiducials(p['fiducial_count'], fromMm(p['fiducial_side_offset_mm']),
                             fromMm(p['fiducial_edge_offset_mm']), fromMm(p['fiducial_copper_mm']),
                             fromMm(p['fiducial_opening_mm']))
    panel.setAuxiliaryOrigin(pcbnew.VECTOR2I(*kp(0, 0)))   # Gerber 零点放在外框左下角
    panel.save()

    # 4. KiKit 只把设计规则写进 .kicad_pro，自定义规则文件照抄
    dru = cfg.boards[cfg.rules_from]['pcb'].with_suffix('.kicad_dru')
    if dru.exists():
        shutil.copyfile(dru, cfg.panel_pcb.with_suffix('.kicad_dru'))
    for lck in out.glob('~*.lck'):
        lck.unlink()

    # 5. DRC：拼板和每块原板（不重灌铺铜）
    cli = find_kicad_cli()
    panel_drc = run_drc(cli, cfg.panel_pcb, out / 'drc.json')
    (out / 'drc_sources').mkdir(exist_ok=True)
    src_drc = Counter()
    for k in cfg.order:
        src_drc += run_drc(cli, cfg.boards[k]['pcb'], out / 'drc_sources' / f'{k}.json')
    print('DRC（严重程度, 类别）    原板合计  拼板')
    extra_drc = []
    for key in sorted(set(panel_drc) | set(src_drc)):
        flag = '  <- 拼板多出来的' if panel_drc[key] > src_drc[key] else ''
        if flag:
            extra_drc.append(key)
        print(f'  {key[0]:8s} {key[1]:28s} {src_drc[key]:5d}  {panel_drc[key]:5d}{flag}')

    # 6. 嘉立创生产文件
    fab = out / 'jlcpcb'
    shutil.rmtree(fab, ignore_errors=True)
    plan = [x for x in fullGerberPlotPlan if x[0] != 'CmtUser']
    gerberImpl(str(cfg.panel_pcb), str(cfg.gerber_dir), plot_plan=plan, settings=exportSettingsJlcpcb)
    for lck in out.glob('~*.lck'):
        lck.unlink()
    with zipfile.ZipFile(cfg.gerber_zip, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for f in sorted(cfg.gerber_dir.iterdir()):
            z.write(f, f.name)

    # 7. 清单
    W, H = frame_out[2], frame_out[3]
    corners = [(0, H), (W, H), (0, 0), (W, 0)]          # 左上、右上、左下、右下（KiKit 的顺序）
    sign = [(1, -1), (-1, -1), (1, 1), (-1, 1)]
    to = p['tooling_offset_mm']
    tooling = [(cx + sx * to, cy + sy * to) for (cx, cy), (sx, sy) in zip(corners, sign)]
    fids = [(cx + sx * p['fiducial_side_offset_mm'], cy + sy * p['fiducial_edge_offset_mm'])
            for (cx, cy), (sx, sy) in zip(corners, sign)][:p['fiducial_count']]
    r3 = lambda seq: [round(v, 3) for v in seq]
    manifest = dict(
        config=str(cfg.path),
        panel=dict(name=cfg.name, size_mm=r3([W, H]), grid=cfg.grid, params=p, tabs=len(tabs), cuts=len(cuts),
                   column_widths_mm=r3(colw), row_heights_mm=r3(rowh), frame_inner=r3(frame_in),
                   tooling_positions=[r3(q) for q in tooling], fiducial_positions=[r3(q) for q in fids]),
        boards={k: dict(label=cfg.boards[k]['label'], size_mm=[round(v, 4) for v in sizes[k]],
                        rect_on_panel=[round(v, 4) for v in rects[k]], tabs=per_board[k],
                        no_tab_edges=sorted(cfg.boards[k]['no_tab_edges']),
                        copper_layers=info[k]['copper_layers'], thickness_mm=info[k]['thickness'])
                for k in cfg.order},
        tabs=tabs,
        drc=dict(panel={f'{a} {b}': n for (a, b), n in sorted(panel_drc.items())},
                 sources_total={f'{a} {b}': n for (a, b), n in sorted(src_drc.items())}),
        sources={k: dict(path=str(cfg.boards[k]['pcb']), sha256=src_hash_before[k]) for k in cfg.order},
        outputs={f.name: sha256(f) for f in sorted(cfg.gerber_dir.iterdir())} | {cfg.gerber_zip.name: sha256(cfg.gerber_zip)},
    )
    (out / 'manifest.json').write_bytes(json.dumps(manifest, indent=1, ensure_ascii=False).encode('utf-8'))
    changed = [k for k, b in cfg.boards.items() if sha256(b['pcb']) != src_hash_before[k]]
    assert not changed, f'原板文件被改了：{changed}'
    print(f'拼板 {W:.2f} × {H:.2f} mm，{len(tabs)} 根连接筋，{len(cuts)} 条切线；'
          f'每块板的筋数 {dict((k, per_board[k]) for k in cfg.order)}')
    print(f'上传用的压缩包：{cfg.gerber_zip}')
    if extra_drc:
        sys.exit(f'拼板 DRC 比原板合计多出 {extra_drc}，看 drc.json 改排法或参数（例如 hole_clearance 是邮票孔离铜太近，'
                 f'把 mousebite_offset_mm 往缝里挪），改好重跑')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])

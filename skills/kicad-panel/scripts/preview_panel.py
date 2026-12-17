"""出拼板的预览图：<output_dir>/preview_top.png、preview_bottom.png（各层合成，底面左右镜像）和 layout.png（布局示意）。

用法（先跑 panelize.py）：
    python -I preview_panel.py path/to/panel.json

各层用 pygerber 从 jlcpcb/gerber/ 渲染；拼板外形用 pcbnew 从拼板工程读（含铣刀圆角）。
layout.png 给人看排法：每块板的名字和尺寸，红线是 no_tab_edges（只铣边、不放筋），
蓝点是邮票孔和定位孔，金点是 Mark 点。
"""
import pathlib
import sys

import numpy as np
import pcbnew
from PIL import Image, ImageDraw
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt   # noqa: E402
from matplotlib.patches import Polygon as MplPolygon, Rectangle   # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gerber_check as V   # noqa: E402
from panel_config import Config   # noqa: E402


def outline_polys(cfg, X0, Y0):
    """拼板外形：[(外环点列, [内环点列…])]，拼板坐标（mm，零点在外框左下角，Y 向上）。"""
    b = pcbnew.LoadBoard(str(cfg.panel_pcb))
    ps = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(ps, False)
    conv = lambda ln: [(ln.CPoint(j).x / 1e6 - X0, Y0 - ln.CPoint(j).y / 1e6) for j in range(ln.PointCount())]
    return [(conv(ps.Outline(i)), [conv(ps.Hole(i, k)) for k in range(ps.HoleCount(i))])
            for i in range(ps.OutlineCount())]


def stack_previews(cfg, polys, dpmm=20):
    V.DPMM = dpmm
    GD, NAME = cfg.gerber_dir, cfg.name
    xs = [q[0] for o, _ in polys for q in o]
    ys = [q[1] for o, _ in polys for q in o]
    bl, tr = (min(xs) - 3, min(ys) - 3), (max(xs) + 3, max(ys) + 3)
    layer = lambda suffix: V.render_registered((GD / f'{NAME}-{suffix}').read_text(encoding='utf-8'), bl, tr)
    holes = V.parse_excellon(GD / f'{NAME}-PTH.drl') + V.parse_excellon(GD / f'{NAME}-NPTH.drl')
    for side, cu, mask, silk in (('top', 'CuTop.gtl', 'MaskTop.gts', 'SilkTop.gto'),
                                 ('bottom', 'CuBottom.gbl', 'MaskBottom.gbs', 'SilkBottom.gbo')):
        C, a, b = layer(cu)
        M, *_ = layer(mask)
        S, *_ = layer(silk)
        h, w = C.shape
        px = lambda x, y: (a + dpmm * x, b - dpmm * y)
        board = Image.new('L', (w, h), 0)
        d = ImageDraw.Draw(board)
        for outer, inners in polys:
            d.polygon([px(*q) for q in outer], fill=255)
            for ring in inners:
                d.polygon([px(*q) for q in ring], fill=0)
        for hx, hy, dia in holes:
            cx, cy = px(hx, hy)
            r = dia / 2 * dpmm
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=0)
        Bd = np.array(board) > 0
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (245, 245, 245)
        img[Bd] = (20, 90, 40)                  # 绿油盖基材
        img[Bd & C] = (60, 150, 70)             # 绿油盖铜
        img[Bd & M & ~C] = (205, 190, 150)      # 开窗露基材
        img[Bd & M & C] = (212, 175, 55)        # 开窗露铜（沉金）
        img[Bd & S & ~M] = (250, 250, 250)      # 丝印
        out = Image.fromarray(img)
        if side == 'bottom':
            out = out.transpose(Image.FLIP_LEFT_RIGHT)   # 从底面看，左右镜像
        out.save(cfg.out / f'preview_{side}.png')


def layout_figure(cfg, km, polys):
    xs = [q[0] for o, _ in polys for q in o]
    ys = [q[1] for o, _ in polys for q in o]
    W, H = max(xs) - min(xs), max(ys) - min(ys)
    fig, ax = plt.subplots(figsize=(10, 10 * H / W + 0.8), dpi=150)
    for p in km['boards'].values():
        x0, y0, x1, y1 = p['rect_on_panel']
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, facecolor='#e8efe6', edgecolor='none', zorder=0))
        ax.text((x0 + x1) / 2, (y0 + y1) / 2, f"{p['label']}\n{x1 - x0:.2f} × {y1 - y0:.2f}",
                ha='center', va='center', fontsize=8)
        for e in p['no_tab_edges']:
            seg = {'left': ([x0, x0], [y0, y1]), 'right': ([x1, x1], [y0, y1]),
                   'bottom': ([x0, x1], [y0, y0]), 'top': ([x0, x1], [y1, y1])}[e]
            ax.plot(*seg, color='#c0392b', lw=2.5, solid_capstyle='butt', zorder=3)
    for outer, inners in polys:
        for ring in [outer] + inners:
            ax.add_patch(MplPolygon(ring, closed=True, fill=False, edgecolor='k', lw=0.8, zorder=2))
    for hx, hy, dia in V.parse_excellon(cfg.gerber_dir / f'{cfg.name}-NPTH.drl'):
        ax.add_patch(plt.Circle((hx, hy), dia / 2, color='#1f5fa8', lw=0, zorder=4))
    for fx, fy in km['panel']['fiducial_positions']:
        ax.add_patch(plt.Circle((fx, fy), km['panel']['params']['fiducial_opening_mm'] / 2,
                                color='#d4af37', lw=0, zorder=4))
    ax.set_xlim(min(xs) - 3, max(xs) + 3)
    ax.set_ylim(min(ys) - 3, max(ys) + 3)
    ax.set_aspect('equal')
    ax.set_xlabel('mm')
    ax.set_ylabel('mm')
    ax.set_title(f'{cfg.name}  {W:.2f} × {H:.2f} mm：红线为不放筋的边（只铣边），'
                 f'蓝点为邮票孔和定位孔，金点为 Mark 点', fontsize=9)
    fig.tight_layout()
    fig.savefig(cfg.out / 'layout.png')
    return W, H


def main(cfg_path):
    cfg = Config(cfg_path)
    km = cfg.manifest()
    X0, Y0 = km['panel']['params']['origin_kicad_mm']
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'PingFang SC', 'Noto Sans CJK SC', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    polys = outline_polys(cfg, X0, Y0)
    W, H = layout_figure(cfg, km, polys)
    stack_previews(cfg, polys)
    print(f'拼板外形 {W:.3f} × {H:.3f} mm，{len(polys)} 块连通的板材，内环 {sum(len(i) for _, i in polys)} 个；'
          f'图在 {cfg.out}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])

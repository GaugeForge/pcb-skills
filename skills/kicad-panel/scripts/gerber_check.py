"""比对 Gerber 用的小工具，独立于 KiCad 的出图：用 pygerber 渲染成位图，自写钻孔和板框解析。

verify_panel.py 和 preview_panel.py 用它。只处理 KiCad 写出的 4.6 格式（FSLAX46）、公制、
十进制坐标、PTH 和 NPTH 分开的钻孔；钻孔里有槽孔（G85 或铣槽）时会报错停下。
"""
import io
import pathlib
import re
import zipfile

import numpy as np
from PIL import Image
from pygerber.gerberx3.api.v2 import ColorScheme, GerberFile, ImageFormatEnum, PixelFormatEnum

DPMM = 40          # 渲染分辨率，像素/mm；调用方可以改
MARK_D = 0.4       # 定位圆点直径，mm
COORD = re.compile(r'([XYIJ])(-?\d+)')


def read_text(path):
    return pathlib.Path(path).read_text(encoding='utf-8')


def zip_member_text(zpath, name):
    """从 Gerber 压缩包里按文件名（不含目录）读一个文件的文本。"""
    with zipfile.ZipFile(zpath) as z:
        hits = [n for n in z.namelist() if pathlib.PurePosixPath(n).name == name]
        assert len(hits) == 1, f'{zpath} 里找不到或有多个 {name}'
        return z.read(hits[0]).decode('utf-8')


def find_member_text(source, suffixes):
    """在一套 Gerber（压缩包或目录）里找文件名以 suffixes 之一结尾的那个文件，返回文本；没有返回 None。
    同一个后缀匹配到多个文件时报错。"""
    source = pathlib.Path(source)
    if source.is_dir():
        names = {f.name: f for f in source.iterdir() if f.is_file()}
        read = lambda n: names[n].read_text(encoding='utf-8')
    else:
        z = zipfile.ZipFile(source)
        names = {pathlib.PurePosixPath(n).name: n for n in z.namelist() if not n.endswith('/')}
        read = lambda n: z.read(names[n]).decode('utf-8')
    for suf in suffixes:
        hits = [n for n in names if n.endswith(suf)]
        assert len(hits) <= 1, f'{source} 里有多个以 {suf} 结尾的文件：{hits}'
        if hits:
            return read(hits[0])
    return None


def has_objects(text):
    return re.search(r'D0[123]\*', text) is not None


def add_marks(text, pts):
    """在 M02 前加一个圆光圈和几个闪烁点（亮极性），格式按 FSLAX46。"""
    assert '%FSLAX46Y46*%' in text, '只处理 4.6 格式'
    marks = '%LPD*%\n%ADD999C,{:.6f}*%\nD999*\n'.format(MARK_D)
    for x, y in pts:
        marks += 'X{}Y{}D03*\n'.format(int(round(x * 1e6)), int(round(y * 1e6)))
    i = text.rindex('M02*')
    return text[:i] + marks + text[i:]


def render(text):
    pf = GerberFile.from_str(text).parse()
    buf = io.BytesIO()
    pf.render_raster(buf, dpmm=DPMM, color_scheme=ColorScheme.COPPER,
                     image_format=ImageFormatEnum.PNG, pixel_format=PixelFormatEnum.RGBA)
    a = np.array(Image.open(io.BytesIO(buf.getvalue())))
    return a[..., 1] > 90   # COPPER 配色：图形是亮绿，底色近黑


def _blob_centroid(mask, corner):
    h, w = mask.shape
    n = int(MARK_D * DPMM * 3) + 4
    if corner == 'bl':
        sub = mask[h - n:, :n]; r0, c0 = h - n, 0
    else:
        sub = mask[:n, w - n:]; r0, c0 = 0, w - n
    rr, cc = np.nonzero(sub)
    assert len(rr) > 0, '没找到定位点'
    return c0 + cc.mean() + 0.5, r0 + rr.mean() + 0.5


def render_registered(text, p_bl, p_tr):
    """加左下、右上两个定位点后渲染，用定位点算出 mm→像素：col = a + DPMM*x，row = b - DPMM*y。
    返回 (位图, a, b)，位图里的定位点已抹掉。"""
    m = render(add_marks(text, [p_bl, p_tr]))
    c1, r1 = _blob_centroid(m, 'bl')
    c2, r2 = _blob_centroid(m, 'tr')
    sx = (c2 - c1) / (p_tr[0] - p_bl[0])
    sy = (r1 - r2) / (p_tr[1] - p_bl[1])
    assert abs(sx / DPMM - 1) < 0.005 and abs(sy / DPMM - 1) < 0.005, (sx, sy)
    a = c1 - DPMM * p_bl[0]
    b = r1 + DPMM * p_bl[1]
    rr, cc = np.ogrid[:m.shape[0], :m.shape[1]]
    for (x, y) in (p_bl, p_tr):
        c, r = a + DPMM * x, b - DPMM * y
        m[(rr + 0.5 - r) ** 2 + (cc + 0.5 - c) ** 2 <= (MARK_D * DPMM) ** 2] = False
    return m, a, b


def parse_excellon_text(text):
    """返回 [(x, y, d)]。只认十进制坐标（带小数点），公制。"""
    tools, cur, hits = {}, None, []
    header = True
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(';'):
            continue
        if line == '%':
            header = False
            continue
        m = re.fullmatch(r'T(\d+)C([\d.]+)', line)
        if m and header:
            tools[int(m.group(1))] = float(m.group(2)); continue
        m = re.fullmatch(r'T(\d+)', line)
        if m and not header:
            cur = int(m.group(1)); continue
        m = re.fullmatch(r'X([-\d.]+)Y([-\d.]+)', line)
        if m:
            assert '.' in m.group(1) and '.' in m.group(2), line
            hits.append((float(m.group(1)), float(m.group(2)), tools[cur]))
            continue
        assert not line.startswith(('X', 'Y', 'G00', 'G01', 'M15')), f'未处理的钻孔语句：{line}'
    return hits


def parse_excellon(path):
    return parse_excellon_text(read_text(path))


def parse_outline_text(text):
    """板框里的直线段 [((x1, y1), (x2, y2))]（只认 D01/D02 直线）。"""
    segs, cur = [], None
    for line in text.splitlines():
        m = re.fullmatch(r'X(-?\d+)Y(-?\d+)D0([12])\*', line.strip())
        if m:
            p = (int(m.group(1)) / 1e6, int(m.group(2)) / 1e6)
            if m.group(3) == '1':
                segs.append((cur, p))
            cur = p
    return segs


def outline_bbox_text(text):
    """板框 Gerber 的外接矩形 (x0, y0, x1, y1)，mm。直线和圆弧（G02/G03，含整圆）都算；圆弧按 128 段取点。"""
    import math
    xs, ys = [], []
    cur, mode = None, 'G01'
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(('%', 'G04')):
            continue
        for g in re.findall(r'G0?([123])(?!\d)', line.split('X')[0].split('Y')[0]):
            mode = 'G0' + g
        m = re.search(r'(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0([123])\*$', line)
        if not m or not (m.group(1) or m.group(2)):
            continue
        x = int(m.group(1)) / 1e6 if m.group(1) is not None else cur[0]
        y = int(m.group(2)) / 1e6 if m.group(2) is not None else cur[1]
        d = m.group(5)
        if d == '1' and cur is not None:
            if mode in ('G02', 'G03') and (m.group(3) or m.group(4)):
                i = int(m.group(3) or 0) / 1e6
                j = int(m.group(4) or 0) / 1e6
                cx, cy = cur[0] + i, cur[1] + j
                r = math.hypot(i, j)
                a0 = math.atan2(cur[1] - cy, cur[0] - cx)
                a1 = math.atan2(y - cy, x - cx)
                if mode == 'G03':    # 逆时针
                    sweep = (a1 - a0) % (2 * math.pi) or 2 * math.pi
                else:
                    sweep = -((a0 - a1) % (2 * math.pi) or 2 * math.pi)
                for k in range(129):
                    a = a0 + sweep * k / 128
                    xs.append(cx + r * math.cos(a)); ys.append(cy + r * math.sin(a))
            xs += [cur[0], x]; ys += [cur[1], y]
        cur = (x, y)
    assert xs, '板框文件里没有画线'
    return min(xs), min(ys), max(xs), max(ys)

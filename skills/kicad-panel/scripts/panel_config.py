"""读拼板配置（panel.json），补默认值，解析路径。panelize.py、verify_panel.py、preview_panel.py 共用。

配置里的相对路径都按配置文件所在的目录算。格式见同目录的 panel.example.json，各项含义见 SKILL.md。
"""
import json
import os
import pathlib
import shutil

# 默认参数。依据见 jlc-order skill 的 references/panel.md（嘉立创自行拼板的要求）。
DEFAULTS = dict(
    gap_mm=2.0,                  # 格子间距，也是板到外框的距离
    frame_width_mm=5.0,          # 闭环外框（工艺边）宽
    tab_width_mm=5.0,            # 连接筋宽
    max_frame_tab_mm=7.0,        # 板边离外框超过这个距离，就不往外框伸筋（免得留细长的悬臂筋）
    tabs_between_columns=False,  # 左右相邻两列的板之间也加横向筋
    max_board_tab_mm=7.0,        # 横向板间筋：两块板相隔超过这个距离就不加
    mousebite_drill_mm=0.60,     # 邮票孔直径（无铜孔）
    mousebite_pitch_mm=1.00,     # 孔心距；孔边距 = 孔心距 - 直径
    mousebite_offset_mm=0.0,     # 孔心相对板框线的偏移，负值往缝里挪
    min_mousebite_copper_mm=0.225, # 邮票孔边到铜的下限，设计值（verify_panel.py 判定用）：嘉立创要 0.2，
                                   # 无铜孔会被钻大 0.05，孔边近 0.025
    mill_radius_mm=0.5,          # 板和筋的内角按铣刀加圆角
    tooling_drill_mm=2.0,        # 外框四角的无铜定位孔
    tooling_offset_mm=2.5,       # 定位孔中心离外框外边
    fiducial_copper_mm=1.0,      # Mark 点铜的直径
    fiducial_opening_mm=2.0,     # Mark 点阻焊开窗直径
    fiducial_edge_offset_mm=3.85,  # Mark 点中心离外框上下外边
    fiducial_side_offset_mm=12.0,  # Mark 点中心离外框左右外边（避开四角的定位孔）
    fiducial_count=3,            # 左上、右上、左下（不对称，能看出方向）
    board_tolerance_mm=15.0,     # 板框外多远以内的东西随板带进拼板（伸出板边的接头封装）
    origin_kicad_mm=[100.0, 200.0],  # 拼板外框左下角放在 KiCad 坐标的哪里
)
EDGES = ('left', 'right', 'top', 'bottom')


class Config:
    def __init__(self, path):
        self.path = pathlib.Path(path).resolve()
        self.dir = self.path.parent
        raw = json.loads(self.path.read_text(encoding='utf-8'))
        self.raw = raw
        self.name = raw['name']
        self.out = self._p(raw.get('output_dir', 'panel-out'))
        self.grid = raw['grid']
        ncol = len(self.grid[0])
        assert all(len(r) == ncol for r in self.grid), 'grid 每一行的格数要相同（空格子写 null）'
        self.boards = {}
        for key, b in raw['boards'].items():
            edges = set(b.get('no_tab_edges', []))
            assert edges <= set(EDGES), f'{key} 的 no_tab_edges 只能是 {EDGES}'
            self.boards[key] = dict(
                pcb=self._p(b['pcb']),
                gerbers=self._p(b['gerbers']) if b.get('gerbers') else None,
                no_tab_edges=edges,
                label=b.get('label', key),
            )
        placed = [k for row in self.grid for k in row if k]
        assert sorted(placed) == sorted(self.boards), 'grid 里的板和 boards 里的板要一一对应'
        self.order = placed
        self.rules_from = raw.get('design_rules_from', placed[0])
        assert self.rules_from in self.boards
        unknown = set(raw.get('params', {})) - set(DEFAULTS)
        assert not unknown, f'params 里有不认识的项：{sorted(unknown)}'
        self.p = dict(DEFAULTS, **raw.get('params', {}))

    def _p(self, s):
        q = pathlib.Path(s)
        return q if q.is_absolute() else (self.dir / q).resolve()

    @property
    def panel_pcb(self):
        return self.out / f'{self.name}.kicad_pcb'

    @property
    def gerber_dir(self):
        return self.out / 'jlcpcb' / 'gerber'

    @property
    def gerber_zip(self):
        return self.out / 'jlcpcb' / f'{self.name}-gerbers.zip'

    def manifest(self):
        return json.loads((self.out / 'manifest.json').read_text(encoding='utf-8'))


def find_kicad_cli():
    """kicad-cli 的位置只在这里找：环境变量 KICAD_CLI、PATH，再按 KiCad 10 在 Windows、macOS 上的默认安装位置。"""
    cands = [os.environ.get('KICAD_CLI'), shutil.which('kicad-cli'),
             pathlib.Path.home() / 'AppData/Local/Programs/KiCad/10.0/bin/kicad-cli.exe',
             pathlib.Path('C:/Program Files/KiCad/10.0/bin/kicad-cli.exe'),
             pathlib.Path('/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli')]
    for c in cands:
        if c and pathlib.Path(c).exists():
            return pathlib.Path(c)
    raise FileNotFoundError('找不到 kicad-cli，设环境变量 KICAD_CLI 指向它')

# kicad_gen — KiCad 原理图代码生成框架
# 核心保证（全部确定性，不依赖视觉）：
#   1. 占位台账：凡画上图的文字（元件 ref/value、电源 Value、全局标签、注记）都经同一碰撞台账落位
#   2. 朝向规则由调用方 rot 参数表达；旋转件属性文字自动补偿角度保持水平
#   3. finalize() 内置「导线不得穿越器件体」断言（引脚连接与 T 接豁免）
# 几何模型均经渲染校准（见同目录的 kicad-format-notes.md），修改前先读该文件。
import re
import uuid
import field_ownership


def _u():
    return str(uuid.uuid4())


# 图上各对象的 uuid 由页文件 uuid 加对象内容算出（uuid5），同一输入重生成得到同一文件：
# PCB 靠符号 uuid 关联原理图，重生成后不断链；改动的 diff 也只含真改了的对象。
_NS = uuid.UUID("5f0c2a52-3c4e-4d7b-9a0e-8a3c1f6b2d71")


_REF_RE = re.compile(r"^(#?[A-Za-z_]+?)(\d+)$")


F = '(effects (font (size 1.27 1.27)))'
FH = '(effects (font (size 1.27 1.27)) (hide yes))'
FL = '(effects (font (size 1.27 1.27)) (justify left))'
# 图纸可用区（由渲染出的 PDF 量得）：KiCad 默认图框外线距纸边 10 mm、
# 内线 12 mm，两线之间 2 mm 是行列标尺带。任何图元落在 12 mm 以内都会压在框线/标尺上。
PAPER = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}
FRAME_LINE = 12.0   # KiCad 内框线
EDGE_CLEAR = 3.0    # 框架在内框线以内再留的余量

def usable(paper):
    """(纸宽, 纸高, 可用区左上, 可用区右下)；可用区 = 内框线再内缩 EDGE_CLEAR。"""
    w, h = PAPER.get(paper, PAPER["A3"])
    m = FRAME_LINE + EDGE_CLEAR
    return w, h, m, (w - m, h - m)


# ---------- 符号体图元 ----------
def rect(x1, y1, x2, y2):
    return (f'(rectangle (start {x1} {y1}) (end {x2} {y2}) '
            f'(stroke (width 0.254) (type default)) (fill (type background)))')


def poly(pts, w=0.254):
    p = " ".join(f"(xy {x} {y})" for x, y in pts)
    return f'(polyline (pts {p}) (stroke (width {w}) (type default)) (fill (type none)))'


def pin(ptype, num, name, x, y, rot, length=2.54, hide=False):
    return (f'(pin {ptype} line (at {x} {y} {rot}) (length {length}){" hide" if hide else ""} '
            f'(name "{name}" {F}) (number "{num}" {F}))')


def twidth(s):
    """文本近似宽度 mm（1.27 字号；CJK≈1.9、ASCII≈1.08）。"""
    return sum(1.9 if ord(c) > 127 else 1.08 for c in s)


def xform(px, py, rot):
    """符号局部坐标 → 图纸偏移（图纸 Y 向下）。旋转为 KiCad 屏幕逆时针。"""
    if rot == 0:
        return (px, -py)
    if rot == 90:
        return (-py, -px)
    if rot == 180:
        return (-px, py)
    if rot == 270:
        return (py, px)
    raise ValueError(rot)


def _overlap(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _pt_on_seg(p, s, tol=0.01):
    (x1, y1), (x2, y2) = s
    px, py = p
    if abs(x1 - x2) < tol:
        return abs(px - x1) < tol and min(y1, y2) - tol <= py <= max(y1, y2) + tol
    if abs(y1 - y2) < tol:
        return abs(py - y1) < tol and min(x1, x2) - tol <= px <= max(x1, x2) + tol
    return False


class Sheet:
    def __init__(self, project, title, rev="draft", company="",
                 date="", comment="", paper="A4",
                 ref_offset=0, file_uuid=None, instance_path=None, aux_ref_base=50, field_hook=None):
        """多页工程参数：
        ref_offset      迁移旧脚本用——place()/P() 里的位号数字部分统一平移（U1→U101），
                        脚本内文与期望表经 xr()/xexp() 同步；新页直接写终态位号（offset=0）。
        file_uuid       页文件 uuid 固定（跨重生成稳定）；缺省随机。
        instance_path   符号 instances 的 path。层次工程页 = "/<根uuid>/<该页 sheet 符号uuid>"；
                        缺省 "/<本文件uuid>"（单页模式）。
        aux_ref_base    框架自动位号（gnd_at/pwr_at/flag_at 的 #PWR/#FLG）计数起点，
                        避免与脚本自编号（通常 <50）冲突。
        field_hook      (lib, val, fields) -> fields：出图前补 BOM 字段（如按值查型号表）。"""
        self.project, self.title, self.rev = project, title, rev
        self.field_hook = field_hook
        self.company, self.date, self.comment, self.paper = company, date, comment, paper
        self.root = file_uuid or _u()
        self._uid_seen = {}
        self.inst_path = instance_path or ("/" + self.root)
        self.ref_offset = ref_offset
        self._aux = {"#PWR": aux_ref_base, "#FLG": aux_ref_base}
        self.libs = {}
        self.sym_corner_bad = []       # name -> dict(sexpr, pins, body, power)
        self.records = []    # 元件记录（延迟输出）
        self.placed = {}
        self.wires, self.extras, self.segs = [], [], []
        self.obstacles = []  # 占位台账
        self.labels = []     # (name, box, anchor) —— finalize 断言用
        self.direct_exempt = {}   # ref -> 理由：单脚件标签跳接断言的显式豁免（打印但不计违规）
        self.notes_pending = []
        self.warns = []
        self.zones = []      # (x1,y1,x2,y2,title,refs,margin) —— 分组框，finalize 断言用
        self.sheet_boxes = []  # (页名, 盒) —— 根页页符号，出图框断言用

    # ---------- 位号平移（迁移旧脚本） ----------
    def xr(self, ref):
        """按 ref_offset 平移位号数字部分（U1→U101、#PWR03→#PWR103）；offset=0 恒等。"""
        if not self.ref_offset:
            return ref
        m = _REF_RE.match(ref)
        return f"{m.group(1)}{int(m.group(2)) + self.ref_offset}" if m else ref

    def xexp(self, expected):
        """网表期望表整体平移：键位号与 via_ref 规则内位号同步。"""
        out = {}
        for (ref, p), rule in expected.items():
            if rule[0] == "via_ref":
                rule = (rule[0], self.xr(rule[1]), rule[2])
            elif rule[0] == "chain":
                rule = (rule[0], [self.xr(r) for r in rule[1]], rule[2])
            elif rule[0] == "thru":
                rule = (rule[0], self.xr(rule[1]), rule[2], rule[3], rule[4])
            out[(self.xr(ref), str(p))] = rule
        return out

    def _next_ref(self, prefix):
        self._aux[prefix] += 1
        return f"{prefix}{self._aux[prefix]}"

    # ---------- 符号库 ----------
    def add_symbol(self, name, body_elems, pin_specs, body, ref="U", power=False, body4=None,
                   show_pin_numbers=False):
        """pin_specs: [(ptype,num,name,x,y,rot[,length[,hide]])]；body=(半宽,半高) 供碰撞检测；
        body4=(x1,y1,x2,y2) 局部坐标非对称碰撞盒（图形不对称的符号如 GND 用它，避免误判）；
        show_pin_numbers=True 显示引脚号（多脚 IC 必开；两脚件保持隐藏）。"""
        pins_sexpr, pins_map = [], {}
        for spec in pin_specs:
            ptype, num, pname, x, y, prot = spec[:6]
            length = spec[6] if len(spec) > 6 else 2.54
            hide = spec[7] if len(spec) > 7 else False
            pins_sexpr.append(pin(ptype, num, pname, x, y, prot, length, hide))
            pins_map[str(num)] = (x, y, prot)
        # 断言：侧边引脚不得贴体角（margin < 1.27；
        # 连接器首末脚 margin=1.27 为合法惯例，故阈值取 <1.27 只抓真贴角/出角）
        if not power:
            bx = body4 if body4 else (-body[0], -body[1], body[0], body[1])
            for spec in pin_specs:
                px, py = spec[3], spec[4]
                m = None
                if px < bx[0] - 0.01 or px > bx[2] + 0.01:      # 水平引脚（左右边）
                    m = min(py - bx[1], bx[3] - py)
                elif py < bx[1] - 0.01 or py > bx[3] + 0.01:    # 垂直引脚（上下边）
                    m = min(px - bx[0], bx[2] - px)
                if m is not None and m < 1.26:
                    self.sym_corner_bad.append(f"[引脚贴体角] {name}.pin{spec[1]}({spec[2]}) 距边端 {m:.2f} < 1.27")
            # 断言：体内引脚名互不相压（名字从引脚内端起，横脚横排、竖脚竖排，宽度按 twidth 估）
            boxes = []
            for spec in pin_specs:
                ptype_, num, pname, x, y, prot = spec[:6]
                length = spec[6] if len(spec) > 6 else 2.54
                if (len(spec) > 7 and spec[7]) or pname == "~":
                    continue
                w_ = twidth(pname.replace("~{", "").replace("}", "")) + 0.254
                if prot == 0:
                    boxes.append((num, pname, (x + length, y - 0.7, x + length + w_, y + 0.7)))
                elif prot == 180:
                    boxes.append((num, pname, (x - length - w_, y - 0.7, x - length, y + 0.7)))
                elif prot == 90:
                    boxes.append((num, pname, (x - 0.7, y + length, x + 0.7, y + length + w_)))
                else:
                    boxes.append((num, pname, (x - 0.7, y - length - w_, x + 0.7, y - length)))
            for i, (n1, s1, b1) in enumerate(boxes):
                for n2, s2, b2 in boxes[i + 1:]:
                    if _overlap(b1, b2):
                        self.sym_corner_bad.append(f"[引脚名互压] {name}: {s1}({n1}) 压 {s2}({n2})")
        pn = "" if show_pin_numbers else "(pin_numbers hide) "
        sexpr = f'''(symbol "LIB:{name}" {"(power) " if power else ""}{pn}(pin_names (offset 0.254)) (exclude_from_sim no) (in_bom yes) (on_board yes)
      (property "Reference" "{ref}" (at 0 1.27 0) {F})
      (property "Value" "{name}" (at 0 -1.27 0) {F})
      (property "Footprint" "" (at 0 0 0) {FH})
      (property "Datasheet" "~" (at 0 0 0) {FH})
      (symbol "{name}_0_1" {" ".join(body_elems)})
      (symbol "{name}_1_1" {" ".join(pins_sexpr)}))'''
        self.libs[name] = dict(sexpr=sexpr, pins=pins_map, body=body, power=power, body4=body4)

    def std_lib(self):
        """注册常用件：R、C、L、SMA_L/SMA_R（图形背向信号）、GND、PWR_FLAG。"""
        self.add_symbol("R", [rect(-2.54, -1.016, 2.54, 1.016)],
                        [("passive", 1, "~", -5.08, 0, 0), ("passive", 2, "~", 5.08, 0, 180)],
                        body=(5.1, 1.1), ref="R")
        self.add_symbol("L", [poly([(-3.81, 0), (-2.54, 1.27), (-1.27, 0), (0, 1.27),
                                    (1.27, 0), (2.54, 1.27), (3.81, 0)])],
                        [("passive", 1, "~", -5.08, 0, 0), ("passive", 2, "~", 5.08, 0, 180)],
                        body=(5.1, 1.6), ref="L")
        self.add_symbol("C", [poly([(-0.762, -1.905), (-0.762, 1.905)]),
                              poly([(0.762, -1.905), (0.762, 1.905)])],
                        [("passive", 1, "~", -3.81, 0, 0, 3.048), ("passive", 2, "~", 3.81, 0, 180, 3.048)],
                        body=(3.9, 2.0), ref="C")
        self.add_symbol("SMA_L", [poly([(-1.27, -2.54), (-1.27, 2.54)]), poly([(-1.27, 0), (0, 0)]),
                                  poly([(-2.54, -1.27), (-2.54, 1.27)])],
                        [("passive", 1, "~", 2.54, 0, 180), ("passive", 2, "~", 0, -5.08, 90, 2.54)],
                        body=(2.8, 5.2), ref="J")
        self.add_symbol("SMA_R", [poly([(1.27, -2.54), (1.27, 2.54)]), poly([(1.27, 0), (0, 0)]),
                                  poly([(2.54, -1.27), (2.54, 1.27)])],
                        [("passive", 1, "~", -2.54, 0, 0), ("passive", 2, "~", 0, -5.08, 90, 2.54)],
                        body=(2.8, 5.2), ref="J")
        self.add_symbol("GND", [poly([(0, 0), (0, -1.27)]), poly([(-1.27, -1.27), (1.27, -1.27)]),
                                poly([(-0.762, -1.905), (0.762, -1.905)]),
                                poly([(-0.254, -2.54), (0.254, -2.54)])],
                        [("power_in", 1, "GND", 0, 0, 270, 0, True)],
                        body=(1.5, 2.7), ref="#PWR", power=True, body4=(-1.4, -2.9, 1.4, 0.2))
        self.add_symbol("PWR_FLAG", [poly([(0, 0), (0, 1.27), (-1.016, 1.905), (0, 2.54),
                                           (1.016, 1.905), (0, 1.27)])],
                        [("power_out", 1, "pwr", 0, 0, 90, 0, True)],
                        body=(1.3, 2.7), ref="#FLG", power=True, body4=(-1.2, -0.2, 1.2, 2.8))

    def add_ground(self, net):
        """注册地符号（如隔离地 GND_ISO），画法同 GND，引脚名=网络名，隐藏引脚。"""
        self.add_symbol(net, [poly([(0, 0), (0, -1.27)]), poly([(-1.27, -1.27), (1.27, -1.27)]),
                              poly([(-0.762, -1.905), (0.762, -1.905)]),
                              poly([(-0.254, -2.54), (0.254, -2.54)])],
                        [("power_in", 1, net, 0, 0, 270, 0, True)],
                        body=(1.5, 2.7), ref="#PWR", power=True, body4=(-1.4, -2.9, 1.4, 0.2))

    def add_power(self, net):
        """注册正电源符号（如 +3V3 / +1V8），引脚名=网络名，隐藏引脚。"""
        self.add_symbol(net, [poly([(0, 0), (0, 1.27)]),
                              poly([(-0.762, 1.27), (0, 2.54), (0.762, 1.27), (-0.762, 1.27)])],
                        [("power_in", 1, net, 0, 0, 90, 0, True)],
                        body=(1.3, 2.7), ref="#PWR", power=True, body4=(-1.0, -0.2, 1.0, 2.8))

    # ---------- 摆放与连线 ----------
    def place(self, lib, ref, val, x, y, rot=0, dnp=False, text=None, fields=None):
        """text=(rdx,rdy,vdx,vdy) 显式文字位覆盖；fields=dict 额外 BOM 字段（默认补 LCSC/MPN 空位）。
        ref 经 xr() 平移后入账。"""
        assert lib in self.libs, f"未注册符号: {lib}"
        ref = self.xr(ref)
        self.placed[ref] = (lib, x, y, rot)
        self.records.append(dict(lib=lib, ref=ref, val=val, X=x, Y=y, rot=rot,
                                 dnp=(dnp or "DNP" in val), text=text, fields=fields))

    def _P(self, ref_final, num):
        """内部版：ref 已是终态位号（records/placed 键），不再平移。"""
        lib, x, y, rot = self.placed[ref_final]
        px, py, _prot = self.libs[lib]["pins"][str(num)]
        dx, dy = xform(px, py, rot)
        return (round(x + dx, 2), round(y + dy, 2))

    def P(self, ref, num):
        return self._P(self.xr(ref), num)

    def _pin_stick(self, ref_final, num):
        """引脚外伸方向（图纸系单位向量）：(-1,0)=向左伸出、(1,0)=右、(0,1)=下、(0,-1)=上。"""
        lib, _x, _y, rot = self.placed[ref_final]
        prot = self.libs[lib]["pins"][str(num)][2]
        local = {0: (-1, 0), 90: (0, -1), 180: (1, 0), 270: (0, 1)}[prot]  # 局部系（Y 向上）
        return xform(local[0], local[1], rot)

    # ---------- 引脚锚定 API（连接坐标由框架从符号引脚表推出，不心算“中心±半跨”：
    #            心算差一点，引脚就落不到导线端点上，图上像连着，ERC 却报未连接） ----------
    def place_pin_at(self, lib, ref, val, pinnum, xy, rot=0, dnp=False, text=None, fields=None):
        """摆放元件使其指定引脚恰落 xy；中心坐标由框架从符号引脚表反推。"""
        px, py, _ = self.libs[lib]["pins"][str(pinnum)]
        dx, dy = xform(px, py, rot)
        self.place(lib, ref, val, round(xy[0] - dx, 2), round(xy[1] - dy, 2), rot,
                   dnp=dnp, text=text, fields=fields)

    def gnd_at(self, ref, pinnum, drop=0.0, net="GND"):
        """GND 符号引脚恰落在 (目标引脚 + drop 向下)；drop>0 自动补短竖线。位号自动（aux 段）。"""
        x, y = self.P(ref, pinnum)
        if drop:
            self.w((x, y), (x, round(y + drop, 2)))
        r = self._next_ref("#PWR")
        self.place(net, r, net, x, round(y + drop, 2))
        return r

    def pwr_at(self, net, ref, pinnum, rise=0.0):
        """正电源符号引脚恰落在 (目标引脚 + rise 向上)；rise>0 自动补短竖线。"""
        x, y = self.P(ref, pinnum)
        if rise:
            self.w((x, y), (x, round(y - rise, 2)))
        r = self._next_ref("#PWR")
        self.place(net, r, net, x, round(y - rise, 2))
        return r

    def pwr_here(self, net, xy):
        """正电源符号引脚落在给定点（坐标须来自 P()/stub() 等框架返回值，不得心算）。"""
        r = self._next_ref("#PWR")
        self.place(net, r, net, xy[0], xy[1])
        return r

    def gnd_here(self, xy, net="GND"):
        r = self._next_ref("#PWR")
        self.place(net, r, net, xy[0], xy[1])
        return r

    def flag_at(self, x, y):
        """PWR_FLAG 挂到既有导线上的点（引脚落线段中段=T 接豁免）；自动补视觉圆点。"""
        self.jct(x, y)
        r = self._next_ref("#FLG")
        self.place("PWR_FLAG", r, "PWR_FLAG", x, y)
        return r

    def wire_pins(self, refA, pA, refB, pB, via=None):
        """两引脚间连线：共线直连；否则须显式 via='x'（先横后竖）/'y'（先竖后横）。"""
        a, b = self.P(refA, pA), self.P(refB, pB)
        if a[0] == b[0] or a[1] == b[1]:
            self.w(a, b)
        elif via == "x":
            self.w(a, (b[0], a[1]), b)
        elif via == "y":
            self.w(a, (a[0], b[1]), b)
        else:
            raise AssertionError(f"wire_pins {refA}.{pA}->{refB}.{pB} 不共线，须给 via='x'/'y'")

    def stub(self, ref, pinnum, dx=0.0, dy=0.0):
        """从引脚引出短线，返回端点坐标（供继续接线/挂标签）。"""
        p = self.P(ref, pinnum)
        q = (round(p[0] + dx, 2), round(p[1] + dy, 2))
        self.w(p, q)
        return q

    def glabel_pin(self, ref, pinnum, name, shape="passive", lead=5.08):
        """沿引脚外伸方向引 lead 长导线后挂全局标签（朝向自动：左伸→rot180、右伸→rot0）。
        仅水平引脚（glabel 只校准了 0/180）。"""
        x, y = self.P(ref, pinnum)
        sx, sy = self._pin_stick(self.xr(ref), pinnum)
        assert sy == 0, f"glabel_pin 仅支持水平引脚: {ref}.{pinnum}"
        ex = round(x + sx * lead, 2)
        self.w((x, y), (ex, y))
        self.glabel(name, ex, y, shape=shape, rot=(180 if sx < 0 else 0))

    def nc_pin(self, ref, pinnum):
        self.nc(*self.P(ref, pinnum))

    def w(self, *pts):
        for a, b in zip(pts, pts[1:]):
            self.segs.append((a, b))
            self.wires.append(f'  (wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) '
                              f'(stroke (width 0) (type default)) (uuid "{self._uid("wire", a, b)}"))')

    def _uid(self, *key):
        """确定性 uuid：同一页里同样内容的第 n 个对象总得到同一个 uuid。"""
        k = "|".join(str(v) for v in key)
        n = self._uid_seen.get(k, 0)
        self._uid_seen[k] = n + 1
        return str(uuid.uuid5(_NS, f"{self.root}|{k}|{n}"))

    def jct(self, x, y):
        self.extras.append(f'  (junction (at {x} {y}) (diameter 0) (color 0 0 0 0) (uuid "{self._uid("junction", x, y)}"))')

    def glabel(self, name, x, y, shape="output", rot=0):
        """几何模型（渲染校准）：rot0=锚点在左、文字向右、justify left；rot180 反之、justify right。"""
        wl = twidth(name) + 3.5
        if rot == 0:
            just, box = "left", (x + 0.5, y - 1.2, x + wl, y + 1.2)
        elif rot == 180:
            just, box = "right", (x - wl, y - 1.2, x - 0.5, y + 1.2)
        else:
            raise ValueError("glabel 仅校准了 0/180；90/270 需先渲染校准再启用")
        blockers = self._label_blockers(box, (x, y))
        if blockers:  # 落位即时反馈（台账双向：登记之前先自检）
            self.warns.append(f"[标签落位冲突] {name} @({x},{y}) 压到: {', '.join(blockers)}")
        self.labels.append((name, box, (x, y)))
        self.obstacles.append(box)
        self.extras.append(f'  (global_label "{name}" (shape {shape}) (at {x} {y} {rot}) '
                           f'(effects (font (size 1.27 1.27)) (justify {just})) (uuid "{self._uid("glabel", name, x, y)}"))')

    def _label_blockers(self, box, anchor):
        """标签盒与导线/器件体的冲突清单（接入自身锚点的导线豁免）。"""
        out = []
        for s in self.segs:
            if anchor == s[0] or anchor == s[1] or _pt_on_seg(anchor, s):
                continue
            if _overlap(box, self._seg_box(s)):
                out.append(f"导线{s}")
        for r in self.records:
            if _overlap(box, self._body_box(r)):
                out.append(r["ref"])
        return out

    def nc(self, x, y):
        self.extras.append(f'  (no_connect (at {x} {y}) (uuid "{self._uid("nc", x, y)}"))')
        self.obstacles.append((x-1,y-1,x+1,y+1))

    def note(self, txt, x, y):
        self.notes_pending.append((txt.replace('"', "'"), x, y))

    def zone(self, x1, y1, x2, y2, title, refs=(), margin=5.08):
        """分组虚线框 + 左上标题。
        refs 列出的器件体必须整体落在框内且距框线 ≥margin；任何器件体/全局标签不得被框线穿过，
        导线不得穿越框线；框须在图纸可用区内（内框线 12 mm 再往里 3 mm，见 usable()）、不进标题栏区、同页各框互不重叠。违规计入 finalize。"""
        self.zones.append((x1, y1, x2, y2, title, tuple(self.xr(r) for r in refs), margin))
        self.extras.append(f'  (rectangle (start {x1} {y1}) (end {x2} {y2}) '
                           f'(stroke (width 0.15) (type dash) (color 132 132 132 1)) (fill (type none)) (uuid "{self._uid("zone", x1, y1, x2, y2)}"))')
        self.note(title, x1 + 2.54, y1 + 5.08)

    def _assert_zones(self, pw_, ph_):
        """分组框断言：越界/穿体/穿线/穿标签/出图框/压标题栏/框重叠。"""
        bad = 0
        def fail(msg):
            nonlocal bad
            self.warns.append(f"[断言违规] {msg}"); print(f"  [断言违规] {msg}"); bad += 1
        def inside(b, x1, y1, x2, y2, m):
            return b[0] >= x1 + m and b[1] >= y1 + m and b[2] <= x2 - m and b[3] <= y2 - m
        bodies = {r["ref"]: self._body_box(r) for r in self.records}
        for zi, (x1, y1, x2, y2, title, refs, margin) in enumerate(self.zones):
            tag = f"分组框「{title}」"
            lo, (rx, by) = usable(self.paper)[2], usable(self.paper)[3]
            if x1 < lo or y1 < lo or x2 > rx or y2 > by:
                fail(f"[分组框出图框] {tag} ({x1},{y1})-({x2},{y2}) 超出 {self.paper} 可用区"
                     f"（内框线 {FRAME_LINE}mm + 余量 {EDGE_CLEAR}mm）")
            if x2 > pw_ - 122 and y2 > ph_ - 52:
                fail(f"[分组框压标题栏] {tag} 右下角 ({x2},{y2})")
            for zj in range(zi + 1, len(self.zones)):
                o = self.zones[zj]
                if _overlap((x1, y1, x2, y2), (o[0], o[1], o[2], o[3])):
                    fail(f"[分组框重叠] {tag} ↔ 「{o[4]}」")
            for ref in refs:
                if ref not in bodies:
                    fail(f"[分组框位号缺失] {tag} 列出未放置的 {ref}"); continue
                if not inside(bodies[ref], x1, y1, x2, y2, margin):
                    fail(f"[分组框越界] {ref} 体 {tuple(round(v,2) for v in bodies[ref])} 不在 {tag} 内（边距 {margin}）")
            outer = (x1 - 1.27, y1 - 1.27, x2 + 1.27, y2 + 1.27)
            for ref, b in bodies.items():
                if _overlap(b, outer) and not inside(b, x1, y1, x2, y2, 1.27):
                    fail(f"[分组框穿体] {tag} 框线穿过 {ref} 体 {tuple(round(v,2) for v in b)}")
            for name, box, _anchor in self.labels:
                if _overlap(box, outer) and not inside(box, x1, y1, x2, y2, 1.27):
                    fail(f"[分组框穿标签] {tag} 框线穿过标签 {name}")
            for s in self.segs:
                sb = self._seg_box(s, pad=0.0)
                if _overlap(sb, outer) and not inside(sb, x1, y1, x2, y2, 1.27):
                    fail(f"[分组框穿线] {tag} 框线穿过导线 {s}")
        return bad

    # ---------- 占位台账 ----------
    def _eff_body(self, lib, rot):
        hw, hh = self.libs[lib]["body"]
        return (hh, hw) if rot in (90, 270) else (hw, hh)

    def _body_box(self, r, shrink=0.0):
        b4 = self.libs[r["lib"]]["body4"]
        if b4:  # 非对称盒：局部四角经旋转变换取包络
            (x1, y1), (x2, y2) = (b4[0], b4[1]), (b4[2], b4[3])
            pts = [xform(px, py, r["rot"]) for px, py in ((x1, y1), (x1, y2), (x2, y1), (x2, y2))]
            xs = [r["X"] + p[0] for p in pts]; ys = [r["Y"] + p[1] for p in pts]
            return (min(xs) + shrink, min(ys) + shrink, max(xs) - shrink, max(ys) - shrink)
        hw, hh = self._eff_body(r["lib"], r["rot"])
        return (r["X"] - hw + shrink, r["Y"] - hh + shrink, r["X"] + hw - shrink, r["Y"] + hh - shrink)

    def _seg_box(self, s, pad=0.3):
        (x1, y1), (x2, y2) = s
        return (min(x1, x2) - pad, min(y1, y2) - pad, max(x1, x2) + pad, max(y1, y2) + pad)

    def _collides(self, box, own_ref=None):
        for s in self.segs:
            if _overlap(box, self._seg_box(s)):
                return True
        for r in self.records:
            if r["ref"] == own_ref:
                continue
            if _overlap(box, self._body_box(r)):
                return True
        for o in self.obstacles:
            if _overlap(box, o):
                return True
        return False

    def _text_box(self, x, dx, ycenter, s):
        hw = twidth(s) / 2 + 0.3
        return (x + dx - hw, ycenter - 0.85, x + dx + hw, ycenter + 0.85)

    def _drawn_body(self, r):
        """Actual body graphics, independent of conservative pin/body collision envelopes."""
        lib = self.libs[r["lib"]]
        if "field_points" not in lib:
            lib["field_points"] = field_ownership.body_points(field_ownership.parse(lib["sexpr"]), 1)
        pts = [xform(*p, r["rot"]) for p in lib["field_points"]]
        return (r["X"] + min(p[0] for p in pts), r["Y"] + min(p[1] for p in pts),
                r["X"] + max(p[0] for p in pts), r["Y"] + max(p[1] for p in pts))

    def _field_candidate_clear(self, r, boxes):
        own = self._drawn_body(r)
        if not hasattr(self, '_pin_number_obstacles'):
            self._pin_number_obstacles = [mark['box'] for item in self.records
                for mark in field_ownership.pin_number_boxes(
                    field_ownership.parse(self.libs[item['lib']]['sexpr']),1,item['X'],item['Y'],item['rot'])]
        for box in boxes:
            if self._collides(box, r["ref"]) or field_ownership.overlap(box, own):
                return False
            if any(field_ownership.overlap(box, mark) for mark in self._pin_number_obstacles):
                return False
            distance = field_ownership.gap(box, own)
            if distance > field_ownership.MAX_GAP:
                return False
            for other in self.records:
                if other["ref"] != r["ref"] and not self.libs[other["lib"]]["power"]:
                    if field_ownership.gap(box, self._drawn_body(other)) + field_ownership.OWNERSHIP_MARGIN < distance:
                        return False
            # Own pin stubs also need a clear corridor. Wires outside pins are
            # already in the common ledger; do not place text on a bare pin.
            for num in self.libs[r["lib"]]["pins"]:
                p = self._P(r["ref"], num)
                q = (min(max(p[0], own[0]), own[2]), min(max(p[1], own[1]), own[3]))
                if _overlap(box, self._seg_box((p, q), pad=0.4)):
                    return False
        return not field_ownership.overlap(*boxes)

    def _autoplace(self, r):
        """Bounded local field groups; all candidates satisfy the final ownership gate."""
        x1,y1,x2,y2 = self._drawn_body(r)
        cx,cy = (x1+x2)/2, (y1+y2)/2
        rw,vw = twidth(r["ref"])+0.6, twidth(r["val"])+0.6
        cands = []
        # A side pair is edge-aligned; long values do not push the reference away.
        side_ys = [cy]
        if y2-y1 > 8:
            side_ys += [y1+2.54, y2-2.54]
            side_ys += [y1+1.27*k for k in range(2,int((y2-y1)/1.27))]
        for y in side_ys:
            for sign,edge in ((1,x2),(-1,x1)):
                cands.append((edge+sign*(0.8+rw/2), y-1.27,
                              edge+sign*(0.8+vw/2), y+1.27))
                if y2-y1 > 8:
                    cands.append((edge+sign*(0.8+rw/2), y-2.54,
                                  edge+sign*(0.8+vw/2), y+2.54))
        side_count = len(cands)
        xs = [cx]
        if x2-x1 > 8:
            xs += [x1, x2]
            xs += [x1+max(rw,vw)/2, x2-max(rw,vw)/2]
            xs += [x1+2.54*k for k in range(1,int((x2-x1)/2.54))]
        for x in xs:
            for sign,edge in ((-1,y1),(1,y2)):
                # Stacked, or a single Ref / Value row in a narrow row corridor.
                near=edge+sign*1.6
                cands.append((x, near if sign>0 else near-2.54,
                              x, near+2.54 if sign>0 else near))
                group_width=rw+1.2+vw
                cands.append((x-group_width/2+rw/2, near,
                              x+group_width/2-vw/2, near))
        # Prioritize conventional vertical-passive side fields and horizontal
        # passive top fields. Large ICs may need an empty part of a side edge.
        if r["rot"] not in (90,270):
            cands=cands[side_count:]+cands[:side_count]
        for rx,ry,vx,vy in cands:
            rb=self._text_box(0,rx,ry,r["ref"]); vb=self._text_box(0,vx,vy,r["val"])
            if self._field_candidate_clear(r,(rb,vb)):
                self.obstacles += [rb,vb]
                return tuple(round(v,2) for v in (rx-r["X"],ry-r["Y"],vx-r["X"],vy-r["Y"]))
        self.warns.append(f"[元件文字落位失败] {r['ref']} 本体邻域无空位；需改布局，回退仅供诊断")
        rx,ry,vx,vy=cands[0]
        return rx-r["X"],ry-r["Y"],vx-r["X"],vy-r["Y"]

    def _ambig_collides(self, box, own_pts, margin=1.5):
        """反歧义间距：文字盒不得贴近「他网」导线或标签（膨胀 margin），否则会被误读为
        该导线/标签的标注。接在 own_pts（本符号引脚）上的导线豁免——贴自己的线是正确归属。"""
        for s in self.segs:
            if any(p == s[0] or p == s[1] or _pt_on_seg(p, s) for p in own_pts):
                continue
            if _overlap(box, self._seg_box(s, pad=margin)):
                return True
        for _n, lb, _a in self.labels:
            if _overlap(box, (lb[0] - margin, lb[1] - margin, lb[2] + margin, lb[3] + margin)):
                return True
        return False

    def _autoplace_power(self, r):
        """电源符号 Value 只允许轴向落位（正上/正下，对齐即归属；无横向回退——
        「放得远而不重叠」比「报失败」更糟），且满足反歧义间距。失败=结构问题：挪器件。"""
        up = not r["lib"].startswith("GND")
        base, step = (-3.81, -2.54) if up else (4.45, 2.54)
        own_pts = [self._P(r["ref"], n) for n in self.libs[r["lib"]]["pins"]]
        for k in range(2):  # 仅两档（≤7mm）：在轴线上但离得远，同样看不出归属，例如数值漂到旁边另一根线附近，读起来像那根线的标注
            vb = self._text_box(r["X"], 0, r["Y"] + base + k * step, r["val"])
            if not self._collides(vb, r["ref"]) and not self._ambig_collides(vb, own_pts):
                self.obstacles.append(vb)
                return 0, base + k * step
        self.warns.append(f"[电源值落位失败-结构] {r['ref']}({r['val']}) 轴向无可用位，需挪器件/改布局")
        return 0, base

    def _process_notes(self):
        for t, x, y in self.notes_pending:
            for dy in (0, 2.54, -2.54, 5.08, -5.08, 7.62):
                b = (x, y + dy - 2.0, x + twidth(t), y + dy + 0.3)
                if not self._collides(b):
                    self.obstacles.append(b)
                    self.extras.append(f'  (text "{t}" (exclude_from_sim no) (at {x} {round(y + dy, 2)} 0) {FL} (uuid "{self._uid("text", t, x, y)}"))')
                    break
            else:
                self.warns.append(f"注记避让失败(用原位): {t[:24]}")
                self.extras.append(f'  (text "{t}" (exclude_from_sim no) (at {x} {y} 0) {FL} (uuid "{self._uid("text", t, x, y)}"))')

    def _assert_labels_clear(self):
        """断言：全局标签不得压导线或器件体（终态复检，与落位检查独立——导线可能画在标签之后）。"""
        bad = 0
        for name, box, anchor in self.labels:
            blockers = self._label_blockers(box, anchor)
            if blockers:
                self.warns.append(f"[断言违规] 标签 {name} 压到: {', '.join(blockers)}")
                bad += 1
        return bad

    def _assert_no_body_overlap(self):
        """断言：任意两器件体不得重叠，例如 R1 的体压在 C1 下面的 GND 符号上。
        豁免：共点连接（一方引脚恰落另一方引脚＝刻意贴装，如 GND 直落引脚）；
        shrink 0.5 用于吸收碰撞盒保守带来的亚毫米相邻（L/C 引线区之类），只抓真形体冲突。"""
        bad = 0
        info = []
        for r in self.records:
            pins = {self._P(r["ref"], n) for n in self.libs[r["lib"]]["pins"]}
            info.append((r["ref"], self._body_box(r, shrink=0.5), pins))
        for i in range(len(info)):
            for j in range(i + 1, len(info)):
                if info[i][2] & info[j][2]:
                    continue
                if _overlap(info[i][1], info[j][1]):
                    self.warns.append(f"[断言违规] 器件体重叠 {info[i][0]} ↔ {info[j][0]}")
                    bad += 1
        return bad

    def _wire_clusters(self):
        """几何连通簇（KiCad 语义）：导线端点落在他线中段=连通；引脚端点仅在导线端点/junction 处连通。
        返回 (find, pin_pt, label_pts, junctions)。"""
        import re as _re
        parent = {}

        def find(a):
            parent.setdefault(a, a)
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        def rp(pt):
            return (round(float(pt[0]), 2), round(float(pt[1]), 2))

        jcts = []
        for e in self.extras:
            m = _re.match(r"\s*\(junction \(at ([\d.\-]+) ([\d.\-]+)\)", e)
            if m:
                jcts.append(rp((m.group(1), m.group(2))))
        segs = [(rp(a), rp(b)) for a, b in self.segs]
        for a, b in segs:
            union(a, b)
        ends = [pt for s in segs for pt in s] + jcts
        for pt in ends:
            for s in segs:
                if pt != s[0] and pt != s[1] and _pt_on_seg(pt, s):
                    union(pt, s[0])
        for j in jcts:
            find(j)
        return find, jcts, segs, rp

    def _auto_junctions(self):
        """三个及以上连接（导线端点、器件引脚）汇于一点而没画圆点的，补 junction，
        和 KiCad 编辑器连线时自动加点的规则一致。同一器件叠在一点的多个引脚算一个。"""
        _find, jcts, segs, rp = self._wire_clusters()
        deg = {}
        for s in segs:
            for pt in s:
                deg[pt] = deg.get(pt, 0) + 1
        for r in self.records:
            for pt in {rp(self._P(r["ref"], n)) for n in self.libs[r["lib"]]["pins"]}:
                deg[pt] = deg.get(pt, 0) + 1
        have = set(jcts)
        for pt, n in sorted(deg.items()):
            if n >= 3 and pt not in have:
                self.jct(*pt)

    def _assert_direct_singles(self):
        """断言「单脚件标签跳接」：一脚在电源/地簇的两脚件（上拉/下拉/配置电阻/旁路），
        其信号脚经导线与两脚件可达范围内若无同页多脚器件引脚，且同名标签在本页另一簇可达多脚器件引脚
        ——即本可直连同页 IC 引脚却经标签跳接 → 违规。self.direct_exempt[ref]=理由 可显式豁免（打印不计）。"""
        find, jcts, segs, rp = self._wire_clusters()
        jset = set(jcts)
        seg_ends = {pt for s in segs for pt in s}
        pin_pts = {}
        for r in self.records:
            for n in self.libs[r["lib"]]["pins"]:
                q = rp(self._P(r["ref"], n))
                pin_pts[q] = pin_pts.get(q, 0) + 1

        def attach(pt):
            """引脚/标签锚点所属簇：须为导线端点、junction 点或与他脚共点（引脚落线中段不连通）。"""
            pt = rp(pt)
            if pt in seg_ends or pt in jset or pin_pts.get(pt, 0) >= 2:
                return find(pt)
            return None

        pins_of = {}      # ref -> [(num, cluster)]
        power_cl, multi_cl = set(), {}
        two_pin = {}      # ref -> [cluster, cluster]
        for r in self.records:
            info = self.libs[r["lib"]]
            cl = [(n, attach(self._P(r["ref"], n))) for n in info["pins"]]
            pins_of[r["ref"]] = cl
            prefix = _REF_RE.match(r["ref"]).group(1) if _REF_RE.match(r["ref"]) else r["ref"]
            if info.get("power") or r["ref"].startswith("#"):
                for _n, c in cl:
                    if c is not None:
                        power_cl.add(c)
            elif len(cl) >= 3 or prefix not in ("R", "C", "L", "D", "F", "FB"):
                # IC 锚点：多脚器件，或任何非无源前缀（含 2 脚连接器如 SMA、开关）
                for _n, c in cl:
                    if c is not None:
                        multi_cl.setdefault(c, set()).add(r["ref"])
            elif len(cl) == 2:
                two_pin[r["ref"]] = [c for _n, c in cl]
        label_cl = {}
        for name, _box, anchor in self.labels:
            c = attach(anchor)
            if c is not None:
                label_cl.setdefault(c, set()).add(name)

        def reach(c0, skip):
            seen, todo = set(), [c0]
            while todo:
                c = todo.pop()
                if c is None or c in seen or c in power_cl:
                    continue
                seen.add(c)
                for ref, cls in two_pin.items():
                    if ref == skip or c not in cls:
                        continue
                    for c2 in cls:
                        if c2 != c:
                            todo.append(c2)
            return seen

        bad = 0
        for ref, cls in two_pin.items():
            if ref[0] not in "RCLDF" or None in cls:
                continue
            pw = [c in power_cl for c in cls]
            if pw.count(True) != 1:
                continue
            sig = cls[0] if not pw[0] else cls[1]
            rs = reach(sig, ref)
            if any(c in multi_cl for c in rs):
                continue
            names = set()
            for c in rs:
                names |= label_cl.get(c, set())
            if not names:
                continue
            hit = None
            for c, ns in label_cl.items():
                if c in rs or not (ns & names):
                    continue
                r2 = reach(c, None)
                tgt = {ref2 for c2 in r2 for ref2 in multi_cl.get(c2, ())}
                if tgt:
                    hit = (sorted(ns & names)[0], sorted(tgt))
                    break
            if hit:
                msg = f"[单脚件标签跳接] {ref} 经标签 {hit[0]} 跳接同页 {'/'.join(hit[1])}（应直连引脚）"
                if ref in self.direct_exempt:
                    self.warns.append(f"[豁免] {msg} —— {self.direct_exempt[ref]}")
                else:
                    self.warns.append(f"[断言违规] {msg}")
                    bad += 1
        return bad

    def _assert_no_wire_through_body(self):
        # 豁免"引脚在线段上"只给电源符号/PWR_FLAG（插轨 T 接）。普通器件的引脚落在
        # 导线中段且导线穿体，图面等于把器件短接（KiCad 里中段不连通，GUI 一拖就可能真连上），
        # 例如 U1 某脚引出的线从 R1 体上穿过。
        bad = 0
        for r in self.records:
            bb = self._body_box(r, shrink=0.15)
            power = self.libs[r["lib"]]["power"]
            pins_abs = [self._P(r["ref"], n) for n in self.libs[r["lib"]]["pins"]]
            for s in self.segs:
                if not _overlap(self._seg_box(s, pad=0.0), bb):
                    continue
                mid = [p for p in pins_abs if p != s[0] and p != s[1] and _pt_on_seg(p, s)]
                if power and any(p == s[0] or p == s[1] for p in pins_abs) or power and mid:
                    continue
                if not power and not mid and any(p == s[0] or p == s[1] for p in pins_abs):
                    continue
                what = "引脚落在导线中段、导线穿体" if mid else "导线穿越器件"
                self.warns.append(f"[断言违规] {what} {r['ref']}: {s}")
                bad += 1
        return bad

    # ---------- 输出 ----------
    def _emit_parts(self, libname):
        out = []
        for r in self.records:  # 输出顺序：电源 Value 先落位
            if self.libs[r["lib"]]["power"] and r["lib"] != "PWR_FLAG":
                r["pv"] = self._autoplace_power(r)
        for r in self.records:
            lib, ref, val, X, Y, rot = r["lib"], r["ref"], r["val"], r["X"], r["Y"], r["rot"]
            pin_uuids = "\n      ".join(f'(pin "{n}" (uuid "{self._uid("pin", ref, n)}"))' for n in self.libs[lib]["pins"])
            if self.libs[lib]["power"]:
                show = lib != "PWR_FLAG"
                vdx, vdy = r.get("pv", (0, 0))
                props = f'''      (property "Reference" "{ref}" (at {X} {Y} 0) {FH})
      (property "Value" "{val}" (at {round(X + vdx, 2)} {round(Y + vdy, 2)} 0) {F if show else FH})'''
                bomf = ""
            else:
                rdx, rdy, vdx, vdy = r["text"] if r["text"] else self._autoplace(r)
                if r["text"]:
                    # 显式给的文字位也要查：压到别的器件体（含电源符号体）即违规，例如 U1 的位号压在 +5V 电源符号上
                    for bx, what in ((self._text_box(X, rdx, Y + rdy, ref), "ref"),
                                     (self._text_box(X, vdx, Y + vdy, val), "val")):
                        for r2 in self.records:
                            if r2["ref"] != ref and _overlap(bx, self._body_box(r2, shrink=0.1)):
                                self.warns.append(f"[显式文字压体] {ref}.{what} 压到 {r2['ref']}")
                        self.obstacles.append(bx)
                pang = 90 if rot in (90, 270) else 0
                props = f'''      (property "Reference" "{ref}" (at {round(X + rdx, 2)} {round(Y + rdy, 2)} {pang}) {F})
      (property "Value" "{val}" (at {round(X + vdx, 2)} {round(Y + vdy, 2)} {pang}) {F})'''
                fields = dict(LCSC="", MPN="")
                fields.update(r["fields"] or {})
                if self.field_hook:
                    fields = self.field_hook(lib, val, fields)
                footprint = fields.pop("Footprint", "")
                bomf = "".join(f'\n      (property "{k}" "{v}" (at {X} {Y} 0) {FH})' for k, v in fields.items())
            if self.libs[lib]["power"]:
                footprint = ""
            out.append(f'''  (symbol (lib_id "{libname}:{lib}") (at {X} {Y} {rot}) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp {"yes" if r["dnp"] else "no"}) (uuid "{self._uid("symbol", ref)}")
{props}
      (property "Footprint" "{footprint}" (at {X} {Y} 0) {FH})
      (property "Datasheet" "~" (at {X} {Y} 0) {FH}){bomf}
      {pin_uuids}
      (instances (project "{self.project}" (path "{self.inst_path}" (reference "{ref}") (unit 1)))))''')
        return out

    def sheet_ref(self, name, filename, page, x, y, w=33.02, h=15.24, suuid=None):
        """根页的层次页符号（hierarchical sheet）。suuid 必须与该页 Sheet 的 instance_path
        第二段一致（跨重生成固定）。跨页互连全靠全局标签，页符号不带 hierarchical pin。"""
        su = suuid or _u()
        self.extras.append(
            f'''  (sheet (at {x} {y}) (size {w} {h}) (fields_autoplaced yes)
    (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000)) (uuid "{su}")
    (property "Sheetname" "{name}" (at {x} {round(y - 0.71, 2)} 0) (effects (font (size 1.27 1.27)) (justify left bottom)))
    (property "Sheetfile" "{filename}" (at {x} {round(y + h + 0.71, 2)} 0) (effects (font (size 1.27 1.27)) (justify left top)))
    (instances (project "{self.project}" (path "/{self.root}" (page "{page}")))))''')
        self.obstacles.append((x, y - 2.2, x + w, y + h + 2.2))
        # 页符号也登记进出图框检查，和器件体同一规则：页符号出了图框，别的断言和 ERC 都查不出来。
        self.sheet_boxes.append((name, (x, y - 2.2, x + w, y + h + 2.2)))
        return su

    def finalize(self, out_dir, basename, libname="LIB", write_table=True):
        """按序输出并写文件；返回 (断言违规数, 警告列表)。违规数必须为 0 才可交付。
        write_table=False：多页工程模式，sym-lib-table 由根页生成器合并统写。"""
        import os
        lib_all = "\n".join(v["sexpr"].replace('"LIB:', f'"{libname}:') for v in self.libs.values())
        parts = self._emit_parts(libname)
        self._process_notes()
        for msg in self.sym_corner_bad:
            print(f"  [断言违规] {msg}")
        # 元件体出图框断言：页外的元件别的断言和 ERC 都查不出来
        pw_, ph_, lo_, (rx_, by_) = usable(self.paper)
        for _kind, _name, _b in ([('标签', n, b) for n, b, _a in self.labels]
                                 + [('注记', t[:18], (x, y - 2.0, x + twidth(t), y + 0.3))
                                    for t, x, y in self.notes_pending]):
            if _b[0] < lo_ or _b[1] < lo_ or _b[2] > rx_ or _b[3] > by_:
                msg = f"[{_kind}出图框] {_name} {tuple(round(v, 2) for v in _b)} 超出 {self.paper} 可用区"
                self.sym_corner_bad.append(msg)
                print(f"  [断言违规] {msg}")
        for _name, _b in self.sheet_boxes:
            if _b[0] < lo_ or _b[1] < lo_ or _b[2] > rx_ or _b[3] > by_:
                msg = f"[页符号出图框] {_name} {tuple(round(v, 2) for v in _b)} 超出 {self.paper} 可用区"
                self.sym_corner_bad.append(msg)
                print(f"  [断言违规] {msg}")
        for _ref, (_lib, _x, _y, _rot) in self.placed.items():
            info = self.libs[_lib]
            b4 = info.get("body4")
            bx = b4 if b4 else (-info["body"][0], -info["body"][1], info["body"][0], info["body"][1])
            xs, ys = [], []
            for cx, cy in ((bx[0], bx[1]), (bx[0], bx[3]), (bx[2], bx[1]), (bx[2], bx[3])):
                dx, dy = xform(cx, cy, _rot)
                xs.append(_x + dx); ys.append(_y + dy)
            if min(xs) < lo_ or min(ys) < lo_ or max(xs) > rx_ or max(ys) > by_:
                self.sym_corner_bad.append(f"[元件出图框] {_ref} @({_x},{_y}) 超出 {self.paper} 可用区")
                print(f"  [断言违规] [元件出图框] {_ref} @({_x},{_y}) 超出 {self.paper} 可用区")
            elif max(xs) > pw_ - 122 and max(ys) > ph_ - 52:   # 标题栏禁区（下同）；栏高约 44 mm，加边距
                self.sym_corner_bad.append(f"[元件压标题栏] {_ref} @({_x},{_y})")
                print(f"  [断言违规] [元件压标题栏] {_ref} @({_x},{_y})")
        # KiCad default title-block comment is a fixed-width, unwrapped field.
        # Keep the same conservative glyph widths used by the drawing ledger.
        comment_width = sum(1.9 if ord(c) > 127 else 1.08 for c in self.comment)
        if comment_width > 93.0:
            msg = f"[标题栏注释溢出] {comment_width:.1f} > 93；缩短摘要，详文放页内注记"
            self.sym_corner_bad.append(msg)
            print("  [断言违规]", msg)
        self._auto_junctions()
        bad = (len(self.sym_corner_bad)
               + self._assert_no_wire_through_body() + self._assert_labels_clear()
               + self._assert_no_body_overlap() + self._assert_direct_singles()
               + self._assert_zones(pw_, ph_)
               + sum(1 for w in self.warns if w.startswith(("[显式文字压体]", "[元件文字落位失败]"))))
        doc = f'''(kicad_sch (version 20231120) (generator "kicad_gen")
  (uuid "{self.root}")
  (paper "{self.paper}")
  (title_block (title "{self.title}") (date "{self.date}") (rev "{self.rev}") (company "{self.company}")
    (comment 1 "{self.comment}"))
  (lib_symbols
{lib_all})
{chr(10).join(parts)}
{chr(10).join(self.wires)}
{chr(10).join(self.extras)}
  (sheet_instances (path "/" (page "1")))
)'''
        # Validate the complete final representation, not just the placement
        # order. Explicit text= and later fields must face the same gate.
        try:
            ownership = field_ownership.audit_text(doc)
            self.field_geometry_findings = ownership["findings"]
            for finding in self.field_geometry_findings:
                print("  [断言违规] [元件文字归属]", finding)
            bad += len(self.field_geometry_findings)
        except (ValueError, KeyError, IndexError) as exc:
            print("  [断言违规] [元件文字几何未校准]", exc)
            bad += 1
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, basename + ".kicad_sch"), "w", encoding="utf-8") as f:
            f.write(doc)
        libdoc = f'(kicad_symbol_lib (version 20231120) (generator "kicad_gen")\n{lib_all.replace(chr(34) + libname + ":", chr(34))})\n'
        with open(os.path.join(out_dir, f"{libname}.kicad_sym"), "w", encoding="utf-8") as f:
            f.write(libdoc)
        if write_table:
            with open(os.path.join(out_dir, "sym-lib-table"), "w", encoding="utf-8") as f:
                f.write(f'(sym_lib_table (version 7)\n  (lib (name "{libname}")(type "KiCad")'
                        f'(uri "${{KIPRJMOD}}/{libname}.kicad_sym")(options "")(descr "项目符号库"))\n)\n')
        return bad, self.warns

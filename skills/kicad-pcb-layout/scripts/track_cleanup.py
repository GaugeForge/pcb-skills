"""Freerouting 的 SES 导回 KiCad 以后清线（只动没锁定的走线）。用 KiCad 自带的 Python 跑：

  track_cleanup.py in.kicad_pcb out.kicad_pcb        # 也可以 import 后调 cleanup(board)

做四件事，打印各做了多少：
1. 重复的过孔只留一份（留锁定的那份）。
2. 整段在 10 µm 内压在同层、同网络、不比它窄的另一段线上的，删掉。Freerouting 会把锁定的线切成几截写进 SES，
   坐标还取整过，导回来就多出差几微米的重叠段。它端点上还接着别的线时，先在那儿把盖住它的线断开。
3. 线头离别的线头不到 2 µm 的对齐过去；落在同网络别的线中间的，在那儿把那条线断开（落在线中间、
   偏了零点几微米的接头，KiCad 会判悬空）。
4. 一头什么都没接（同层同网络的线、过孔、焊盘都不挨着）的线段删掉，反复删到没有。

几何量先取成整数（nm），按 0.5 mm 的格子分桶；上千段线两两比较、每次都调 KiCad 接口会慢到十几分钟。
"""
import math
import sys

import pcbnew

TOL = 10000          # nm：判"压在线上""挨着"
ALIGN_TOL = 2000     # nm：对齐接头只修这么小的偏差（挪铜多了会把贴着最小间距的线挪进违规）
_KEEP = []           # 拆下来的对象留着引用：被 Python 回收后板子内部还有指针会崩


def _remove(board, item):
    board.Remove(item)
    _KEEP.append(item)


class Segs:
    """一个网络、一层上的走线。记录：[走线, ax, ay, cx, cy, 半宽, 锁定, 还在, 序号]。"""
    CELL = 500000

    def __init__(self, tracks):
        self.recs, self.grid, self.ends = [], {}, {}
        for t in tracks:
            a, c = t.GetStart(), t.GetEnd()
            self._add([t, a.x, a.y, c.x, c.y, t.GetWidth() // 2, t.IsLocked(), True, 0])

    def _add(self, r):
        r[8] = len(self.recs)
        self.recs.append(r)
        self._index(r)
        for k in ((r[1], r[2]), (r[3], r[4])):
            self.ends[k] = self.ends.get(k, 0) + 1
        return r

    def _index(self, r):
        m, C = r[5] + 2 * TOL, self.CELL
        for gx in range((min(r[1], r[3]) - m) // C, (max(r[1], r[3]) + m) // C + 1):
            for gy in range((min(r[2], r[4]) - m) // C, (max(r[2], r[4]) + m) // C + 1):
                self.grid.setdefault((gx, gy), []).append(r[8])

    def near(self, x, y):
        return [self.recs[i] for i in set(self.grid.get((x // self.CELL, y // self.CELL), ())) if self.recs[i][7]]

    def set_end(self, r, which, x, y):
        k = 1 if which == 0 else 3
        self.ends[(r[k], r[k + 1])] -= 1
        r[k], r[k + 1] = x, y
        (r[0].SetStart if which == 0 else r[0].SetEnd)(pcbnew.VECTOR2I(x, y))
        self.ends[(x, y)] = self.ends.get((x, y), 0) + 1
        self._index(r)

    def split(self, board, r, x, y):
        v = pcbnew.PCB_TRACK(board)
        v.SetStart(pcbnew.VECTOR2I(x, y))
        v.SetEnd(pcbnew.VECTOR2I(r[3], r[4]))
        v.SetWidth(r[0].GetWidth())
        v.SetLayer(r[0].GetLayer())
        v.SetNet(r[0].GetNet())
        v.SetLocked(r[6])
        board.Add(v)
        nr = self._add([v, x, y, r[3], r[4], r[5], r[6], True, 0])
        self.set_end(r, 1, x, y)
        return nr

    def remove(self, board, r):
        r[7] = False
        for k in ((r[1], r[2]), (r[3], r[4])):
            self.ends[k] -= 1
        _remove(board, r[0])


def _groups(board):
    by = {}
    for t in board.GetTracks():
        if t.GetClass() == "PCB_TRACK":
            by.setdefault((t.GetNetCode(), t.GetLayer()), []).append(t)
    return by


def _dist(x, y, r):
    ax, ay, cx, cy = r[1], r[2], r[3], r[4]
    dx, dy = cx - ax, cy - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(x - ax, y - ay), 0.0
    s = ((x - ax) * dx + (y - ay) * dy) / L2
    k = min(1.0, max(0.0, s))
    return math.hypot(x - (ax + k * dx), y - (ay + k * dy)), s


def _off_ends(x, y, r, gap=2000):
    return min(abs(x - r[1]) + abs(y - r[2]), abs(x - r[3]) + abs(y - r[4])) >= gap


def dedupe_vias(board):
    seen, n = {}, 0
    for v in list(board.GetTracks()):
        if v.GetClass() != "PCB_VIA":
            continue
        p = v.GetPosition()
        key = (p.x, p.y, v.GetNetCode())
        keep = seen.get(key)
        if keep is None:
            seen[key] = v
            continue
        if keep.IsLocked() and v.IsLocked():
            continue
        if v.IsLocked():
            seen[key], v = v, keep
        _remove(board, v)
        n += 1
    return n


def drop_covered(board):
    """两遍：先标出要删的段（盖住它的线不能是已经标了要删的，免得两份重复线互相"盖住"一起删掉）；
    再删，删之前只在端点上还接着留下来的线时，才在那儿把盖住它的线断开（一串重叠的碎段全要删时不去动原线）。"""
    n = 0
    for lst in _groups(board).values():
        S = Segs(lst)
        cover = {}
        for t in S.recs:
            if t[6] or not t[7]:
                continue
            u = next((u for u in S.near(t[1], t[2]) if u is not t and id(u) not in cover and u[5] >= t[5]
                      and _dist(t[1], t[2], u)[0] <= TOL and _dist(t[3], t[4], u)[0] <= TOL), None)
            if u is not None:
                cover[id(t)] = (t, u)
        if not cover:
            continue
        kept = {}
        for r in S.recs:
            if r[7] and id(r) not in cover:
                for k in ((r[1], r[2]), (r[3], r[4])):
                    kept[k] = kept.get(k, 0) + 1
        parts = {}                                # 留下来的线被断开后的各段
        for t, u in list(cover.values()):
            while id(u) in cover:                 # 盖住它的线自己也要删：找最后留下来的那条
                u = cover[id(u)][1]
            pieces = parts.setdefault(id(u), [u])
            for x, y in ((t[1], t[2]), (t[3], t[4])):
                if not kept.get((x, y)):
                    continue
                # 只在垂足落在那段线中间时断开：落在端点外面时"断开"等于把端点挪过去，两段线会来回倒
                w = next((w for w in pieces if _dist(x, y, w)[0] <= TOL and 0 < _dist(x, y, w)[1] < 1
                          and _off_ends(x, y, w)), None)
                if w is not None:
                    pieces.append(S.split(board, w, x, y))
            S.remove(board, t)
            n += 1
    return n


def align_joints(board):
    n = 0
    for lst in _groups(board).values():
        S = Segs(lst)
        for r in list(S.recs):
            if r[6] or not r[7]:
                continue
            for which in (0, 1):
                x, y = (r[1], r[2]) if which == 0 else (r[3], r[4])
                if S.ends.get((x, y), 0) >= 2:
                    continue
                q = next(((qx, qy) for u in S.near(x, y) if u is not r for qx, qy in ((u[1], u[2]), (u[3], u[4]))
                          if (qx, qy) != (x, y) and abs(qx - x) <= ALIGN_TOL and abs(qy - y) <= ALIGN_TOL), None)
                if q is not None:
                    S.set_end(r, which, *q)
                    n += 1
                    continue
                u = next((u for u in S.near(x, y) if u is not r and _dist(x, y, u)[0] <= ALIGN_TOL
                          and 0 < _dist(x, y, u)[1] < 1 and _off_ends(x, y, u)), None)
                if u is not None:
                    S.split(board, u, x, y)
                    n += 1
    return n


def drop_dangling(board):
    pads, vias = {}, {}
    for fp in board.GetFootprints():
        for p in fp.Pads():
            bb = p.GetBoundingBox()
            pads.setdefault(p.GetNetCode(), []).append(((bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()), p))
    for v in board.GetTracks():
        if v.GetClass() == "PCB_VIA":
            q = v.GetPosition()
            vias.setdefault(v.GetNetCode(), []).append((q.x, q.y, v.GetWidth(pcbnew.F_Cu) // 2))
    segs = {key: Segs(lst) for key, lst in _groups(board).items()}
    total = 0
    while True:
        n = 0
        for (net, layer), S in segs.items():
            for r in S.recs:
                if r[6] or not r[7]:
                    continue
                for x, y in ((r[1], r[2]), (r[3], r[4])):
                    if any(u is not r and _dist(x, y, u)[0] <= max(TOL, u[5]) for u in S.near(x, y)):
                        continue
                    if any(abs(vx - x) <= vr and abs(vy - y) <= vr for vx, vy, vr in vias.get(net, ())):
                        continue
                    if any(b[0] <= x <= b[2] and b[1] <= y <= b[3] and p.IsOnLayer(layer) and p.HitTest(pcbnew.VECTOR2I(x, y))
                           for b, p in pads.get(net, ())):
                        continue
                    S.remove(board, r)
                    n += 1
                    break
        total += n
        if not n:
            return total


def cleanup(board, verbose=True):
    import time
    t0 = time.time()

    def lap(what, n):
        if verbose:
            print(f"  {what}：{n}（{time.time() - t0:.1f} s）", flush=True)
        return n
    v = lap("重复过孔", dedupe_vias(board))
    c = 0
    for _ in range(4):
        k = lap("被盖住的段", drop_covered(board))
        c += k
        if not k:
            break
    a = lap("对齐接头", align_joints(board))
    c += lap("对齐后又被盖住的段", drop_covered(board))
    g = lap("悬空线段", drop_dangling(board))
    print(f"重复过孔 {v}，被盖住的段 {c}，对齐接头 {a}，悬空线段 {g}")
    return v, c, a, g


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    b = pcbnew.LoadBoard(sys.argv[1])
    cleanup(b)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(sys.argv[2], b)
    print("saved", sys.argv[2])

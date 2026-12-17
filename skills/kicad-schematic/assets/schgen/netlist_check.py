# netlist_check — 网表↔引脚定义表核对原理图检查（kicad-schematic skill）
# 用法：生成器跑完 kicad-cli sch export netlist 后调用 check()。
# 独立性原则：期望表必须从权威文档独立构建（如 parse_pin_table 解析引脚对照 md），
# 不得复用生成器内部的引脚字典——否则转录错误查不出来。
#
# 规则类型（expected[(ref, pin)] 取值）：
#   ("net", "NAME")        引脚网络名必须恰为 NAME
#   ("nc",)                引脚必须未接（no_connect；网表中为单节点 unconnected-* 网络）
#   ("ac_coupled", "NAME") 引脚网络上恰有一只电容，其另一脚网络名为 NAME（AC 耦合结构核对）
#   ("via_ref", "REF", "NAME") 引脚网络上有指定位号 REF 的一脚，且 REF 的另一脚网络名为 NAME
#                          （经电感/保险/串阻等两端件转接的网络核对，如 buck 的 LX 经 L1 到 +3V3）
#   ("chain", [REF1, REF2, ...], "NAME") 引脚经列表内两端件逐级跳链后到达名为 NAME 的网
#                          （两端皆无名网的多跳链核对，如 LED 直连行经串阻再经上拉到轨）
#   ("thru", "REF", PIN_IN, PIN_OUT, "NAME") 引脚网络上有 REF.PIN_IN，且 REF.PIN_OUT 的网络名为 NAME
#                          （经多脚件指定元件直通的核对，如排阻的一个元件；via_ref 只认两脚件）
import re


def _tokenize(s):
    return re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+', s)


def _parse(tokens):
    tok = tokens.pop(0)
    if tok == "(":
        out = []
        while tokens[0] != ")":
            out.append(_parse(tokens))
        tokens.pop(0)
        return out
    return tok[1:-1] if tok.startswith('"') else tok


def load_netlist(path):
    """返回 (net_of[(ref,pin)] -> netname, nodes_of[netname] -> [(ref,pin)...])"""
    with open(path, encoding="utf-8") as f:
        tree = _parse(_tokenize(f.read()))
    net_of, nodes_of = {}, {}
    nets = next(x for x in tree if isinstance(x, list) and x and x[0] == "nets")
    for net in nets[1:]:
        name = next(x[1] for x in net if isinstance(x, list) and x[0] == "name")
        for node in (x for x in net if isinstance(x, list) and x[0] == "node"):
            ref = next(y[1] for y in node if isinstance(y, list) and y[0] == "ref")
            p = next(y[1] for y in node if isinstance(y, list) and y[0] == "pin")
            net_of[(ref, p)] = name
            nodes_of.setdefault(name, []).append((ref, p))
    return net_of, nodes_of


def load_pin_functions(path):
    """返回 {(ref,pin): pinfunction}（网表里引脚的功能名，没有的为空串）"""
    with open(path, encoding="utf-8") as f:
        tree = _parse(_tokenize(f.read()))
    out = {}
    nets = next(x for x in tree if isinstance(x, list) and x and x[0] == "nets")
    for net in nets[1:]:
        for node in (x for x in net if isinstance(x, list) and x[0] == "node"):
            ref = next(y[1] for y in node if isinstance(y, list) and y[0] == "ref")
            p = next(y[1] for y in node if isinstance(y, list) and y[0] == "pin")
            fn = next((y[1] for y in node if isinstance(y, list) and y[0] == "pinfunction"), "")
            out[(ref, p)] = fn
    return out


def parse_pin_table(md_path, col):
    """解析「完整引脚对照」式的 Markdown 表（每行两个 pin 条目）。
    col = 表内器件列序号（1 起，Pin 列后：1=第一个器件 2=第二个器件，依此类推）。返回 {pin(str): 功能名}。"""
    pinmap = {}
    with open(md_path, encoding="utf-8") as f:
        for line in f:
            cells = [c.strip() for c in line.split("|")]
            for base in (1, 6):  # 左右两半
                if len(cells) > base + col and cells[base].isdigit():
                    func = cells[base + col].split("→")[0].strip()  # 去修正注记
                    pinmap[cells[base]] = func
    return pinmap


def parse_ref_pin_table(md_path):
    """解析「### REF 型号」分段式引脚定义 md：每段一个器件，
    段内 `| pin | 名称 | 网络 |` 行。返回 {(ref, pin): 网络名}。"""
    with open(md_path, encoding="utf-8") as f:
        txt = f.read()
    out = {}
    for seg in re.split(r"^### ", txt, flags=re.M)[1:]:
        ref = seg.split()[0]
        for m in re.finditer(r"^\| (\w+) \| ([^|]+) \| ([^|]+) \|", seg, flags=re.M):
            if m.group(1).isdigit():
                out[(ref, m.group(1))] = m.group(3).strip()
    return out


def check(netlist_path, expected):
    """核对，返回违规信息列表（空 = 通过）。"""
    net_of, nodes_of = load_netlist(netlist_path)
    bad = []
    def _pk(s):
        return (0, int(s)) if str(s).isdigit() else (1, str(s))

    for (ref, p), rule in sorted(expected.items(), key=lambda kv: (kv[0][0], _pk(kv[0][1]))):
        actual = net_of.get((ref, p))
        if rule[0] == "net":
            if actual != rule[1]:
                bad.append(f"{ref}.{p}: 期望网络 {rule[1]}，实际 {actual or '（引脚缺失/未接）'}")
        elif rule[0] == "nc":
            if actual is not None and not (actual.startswith("unconnected-") and len(nodes_of[actual]) == 1):
                bad.append(f"{ref}.{p}: 期望悬空，实际在网络 {actual}（{len(nodes_of.get(actual, []))} 节点）")
        elif rule[0] == "via_ref":
            vref, vnet = rule[1], rule[2]
            if actual is None:
                bad.append(f"{ref}.{p}: 期望经 {vref} 接 {vnet}，实际引脚缺失/未接")
                continue
            mine = [pn for r2, pn in nodes_of[actual] if r2 == vref]
            if len(mine) != 1:
                bad.append(f"{ref}.{p}: 网络 {actual} 上 {vref} 的脚数 {len(mine)} ≠ 1")
                continue
            other = net_of.get((vref, "1" if mine[0] == "2" else "2"))
            if other != vnet:
                bad.append(f"{ref}.{p}: {vref} 另一脚在 {other}，期望 {vnet}")
        elif rule[0] == "chain":
            cur, broke = actual, False
            for vref in rule[1]:
                if cur is None:
                    bad.append(f"{ref}.{p}: 跳链在 {vref} 前网络缺失/未接")
                    broke = True
                    break
                mine = [pn for r2, pn in nodes_of[cur] if r2 == vref]
                if len(mine) != 1:
                    bad.append(f"{ref}.{p}: 网络 {cur} 上 {vref} 的脚数 {len(mine)} ≠ 1")
                    broke = True
                    break
                cur = net_of.get((vref, "1" if mine[0] == "2" else "2"))
            if not broke and cur != rule[2]:
                bad.append(f"{ref}.{p}: 跳链终点 {cur or '（缺失）'}，期望 {rule[2]}")
        elif rule[0] == "thru":
            vref, pin_in, pin_out, vnet = rule[1], str(rule[2]), str(rule[3]), rule[4]
            if actual is None:
                bad.append(f"{ref}.{p}: 期望经 {vref}.{pin_in}→{pin_out} 到 {vnet}，实际引脚缺失/未接")
                continue
            if (vref, pin_in) not in nodes_of.get(actual, []):
                bad.append(f"{ref}.{p}: 网络 {actual} 上无 {vref}.{pin_in}")
                continue
            other = net_of.get((vref, pin_out))
            if other != vnet:
                bad.append(f"{ref}.{p}: {vref}.{pin_out} 在 {other}，期望 {vnet}")
        elif rule[0] == "ac_coupled":
            if actual is None:
                bad.append(f"{ref}.{p}: 期望经电容耦合自 {rule[1]}，实际引脚缺失/未接")
                continue
            caps = [(r, pn) for r, pn in nodes_of[actual] if r.startswith("C")]
            if len(caps) != 1:
                bad.append(f"{ref}.{p}: 耦合节点上电容数 {len(caps)} ≠ 1（网络 {actual}）")
                continue
            cref, cpin = caps[0]
            other = net_of.get((cref, "1" if cpin == "2" else "2"))
            if other != rule[1]:
                bad.append(f"{ref}.{p}: 耦合电容 {cref} 另一脚在 {other}，期望 {rule[1]}")
        else:
            bad.append(f"{ref}.{p}: 未知规则 {rule}")
    return bad

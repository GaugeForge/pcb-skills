"""原理图 / BOM 立创编号与 DNP 硬门禁检查脚本（不依赖 KiCad Python）。

用法：
  python check_lcsc.py <root.kicad_sch | bom.csv> [选项]

选项：
  --allow-ref GLOB    显式豁免已获用户批准的无 C 号位号或通配式（可重复）
  --exceptions FILE   已批准例外清单 JSON（含 "refs": [...] 或 "mpns": [...]）
  --max-show INT      最多打印多少条违规明细（默认 50）

规则：
  - 所有需入 BOM 且非 DNP 的器件，必须有合法的国内立创编号（格式 C + 至少 4 位数字）。
  - 编号为空、写着"待核 / TBD / N/A"或填了非 C 号（例如海外料号或链接）一律判失败。
  - 决定文件里写"预留"的件默认应标 DNP；若确实要贴且无立创编号，须在例外清单中显式登记。
  - 全部通过返回退出码 0，有违规返回 1，输入错误返回 2。
"""
import argparse
import csv
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import sys

LCSC_RE = re.compile(r"^C\d{4,}$", re.I)
LCSC_FIELDS = ("LCSC", "LCSC Part", "LCSC Part #", "LCSC_Part", "JLC", "JLCPCB Part #")
MPN_FIELDS = ("MPN", "Manufacturer_Part_Number", "PartNumber", "Mfr. Part #")
DNP_VALUES = {"1", "yes", "true", "dnp", "do not populate", "nf", "nc"}


def _tokenize_sexp(text):
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif c == '"':
                    j += 1
                    break
                else:
                    buf.append(c)
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_sexp(tokens, pos=0):
    if tokens[pos] != "(":
        raise ValueError(f"Expected '(' at token {pos}")
    lst = []
    pos += 1
    while pos < len(tokens) and tokens[pos] != ")":
        if tokens[pos] == "(":
            sub, pos = _parse_sexp(tokens, pos)
            lst.append(sub)
        else:
            tok = tokens[pos]
            if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
                lst.append(tok[1:-1])
            else:
                lst.append(tok)
            pos += 1
    return lst, pos + 1


def _collect_sch_files(root_path: Path):
    visited = []
    seen = set()

    def walk(path: Path):
        resolved = path.resolve()
        if resolved in seen or not resolved.is_file():
            return
        seen.add(resolved)
        visited.append(resolved)
        text = resolved.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'\(property\s+"Sheetfile"\s+"([^"]+)"', text):
            child = (resolved.parent / m.group(1)).resolve()
            walk(child)

    walk(root_path)
    return visited


def _read_schematic_parts(root_path: Path):
    parts = {}
    for sch in _collect_sch_files(root_path):
        tokens = _tokenize_sexp(sch.read_text(encoding="utf-8", errors="replace"))
        tree, _ = _parse_sexp(tokens, 0)
        for node in tree[1:]:
            if not isinstance(node, list) or not node or node[0] != "symbol":
                continue
            # Skip library symbol definitions (only top-level placed instances have lib_id)
            if not any(isinstance(c, list) and c and c[0] == "lib_id" for c in node[1:]):
                continue
            in_bom = True
            dnp = False
            props = {}
            inst_refs = []
            for child in node[1:]:
                if not isinstance(child, list) or not child:
                    continue
                tag = child[0]
                if tag == "in_bom" and len(child) >= 2:
                    in_bom = child[1].lower() == "yes"
                elif tag == "dnp" and len(child) >= 2:
                    dnp = child[1].lower() == "yes"
                elif tag == "property" and len(child) >= 3:
                    props[child[1]] = child[2]
                elif tag == "instances":
                    for proj in child[1:]:
                        if not isinstance(proj, list):
                            continue
                        for pnode in proj[1:]:
                            if isinstance(pnode, list) and pnode and pnode[0] == "path":
                                for sub in pnode[1:]:
                                    if isinstance(sub, list) and len(sub) >= 2 and sub[0] == "reference":
                                        inst_refs.append(sub[1])
            refs = inst_refs or ([props["Reference"]] if "Reference" in props else [])
            if not refs:
                continue
            val = props.get("Value", "")
            if not dnp and re.search(r"\bDNP\b", val, re.I):
                dnp = True
            lcsc = ""
            for k in LCSC_FIELDS:
                if props.get(k, "").strip():
                    lcsc = props[k].strip()
                    break
            mpn = ""
            for k in MPN_FIELDS:
                if props.get(k, "").strip():
                    mpn = props[k].strip()
                    break
            for ref in refs:
                if ref.startswith("#"):
                    continue
                # Multi-unit symbols appear multiple times; merge keeping non-empty fields
                prev = parts.get(ref)
                if prev is None:
                    parts[ref] = {
                        "ref": ref,
                        "value": val,
                        "footprint": props.get("Footprint", ""),
                        "mpn": mpn,
                        "lcsc": lcsc,
                        "dnp": dnp,
                        "in_bom": in_bom,
                    }
                else:
                    prev["in_bom"] = prev["in_bom"] or in_bom
                    prev["dnp"] = prev["dnp"] or dnp
                    if not prev["lcsc"] and lcsc:
                        prev["lcsc"] = lcsc
                    if not prev["mpn"] and mpn:
                        prev["mpn"] = mpn
    return sorted(parts.values(), key=lambda x: x["ref"])


def _read_csv_parts(csv_path: Path):
    parts = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("Empty CSV header")
        fields = {name.strip(): name for name in reader.fieldnames}

        def pick(row, candidates):
            for c in candidates:
                for k, orig in fields.items():
                    if k.lower() == c.lower() and (row.get(orig) or "").strip():
                        return row[orig].strip()
            return ""

        for row in reader:
            ref = pick(row, ("Reference", "Designator", "Ref", "Refs"))
            if not ref or ref.startswith("#"):
                continue
            val = pick(row, ("Value", "Comment"))
            dnp_col = pick(row, ("DNP", "Exclude from BOM", "Populate"))
            dnp = (
                dnp_col.lower() in DNP_VALUES
                or bool(re.search(r"\bDNP\b", val, re.I))
                or bool(re.search(r"\bDNP\b", dnp_col, re.I))
            )
            lcsc = pick(row, LCSC_FIELDS)
            mpn = pick(row, MPN_FIELDS)
            parts.append({
                "ref": ref,
                "value": val,
                "footprint": pick(row, ("Footprint", "Package")),
                "mpn": mpn,
                "lcsc": lcsc,
                "dnp": dnp,
                "in_bom": True,
            })
    return parts


def _load_exceptions(path: str):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    refs = set(data.get("refs", []))
    mpns = set(data.get("mpns", []))
    return refs, mpns


def _is_allowed(part, allow_globs, allow_refs, allow_mpns):
    ref_tokens = [r.strip() for r in re.split(r"[,\s]+", part["ref"]) if r.strip()]
    if any(r in allow_refs or any(fnmatchcase(r, g) for g in allow_globs) for r in ref_tokens):
        return True
    if part["mpn"] and part["mpn"] in allow_mpns:
        return True
    return False


def main():
    ap = argparse.ArgumentParser(description="Hard gate for LCSC part numbers and DNP markings.")
    ap.add_argument("target", help="Root .kicad_sch file or BOM .csv file")
    ap.add_argument("--allow-ref", action="append", default=[], metavar="GLOB",
                    help="Explicitly exempt approved reference or glob (repeatable)")
    ap.add_argument("--exceptions", help="JSON file listing approved exceptions (refs / mpns)")
    ap.add_argument("--max-show", type=int, default=50, help="Max violations to display (default 50)")
    args = ap.parse_args()

    target = Path(args.target)
    if not target.is_file():
        print(f"ERROR: file not found: {target}", file=sys.stderr)
        return 2

    try:
        if target.suffix.lower() == ".kicad_sch":
            parts = _read_schematic_parts(target)
        elif target.suffix.lower() == ".csv":
            parts = _read_csv_parts(target)
        else:
            print(f"ERROR: unsupported file type: {target.suffix}", file=sys.stderr)
            return 2
    except Exception as exc:
        print(f"ERROR: failed to parse {target}: {exc}", file=sys.stderr)
        return 2

    allow_refs, allow_mpns = _load_exceptions(args.exceptions) if args.exceptions else (set(), set())

    checked = 0
    dnp_count = 0
    exempt_count = 0
    bad = []

    for part in parts:
        if not part["in_bom"]:
            continue
        if part["dnp"]:
            dnp_count += 1
            continue
        checked += 1
        lcsc = part["lcsc"]
        if LCSC_RE.match(lcsc):
            continue
        if _is_allowed(part, args.allow_ref, allow_refs, allow_mpns):
            exempt_count += 1
            continue
        reason = "empty LCSC" if not lcsc else f"invalid LCSC '{lcsc}'"
        bad.append((part["ref"], part["value"], part["mpn"], reason))

    ok = len(bad) == 0
    status = "PASS" if ok else "FAIL"
    print(
        f"[LCSC] {status}: {checked - len(bad)} / {checked} populated items valid "
        f"(dnp={dnp_count}, exempt={exempt_count}, fail={len(bad)})"
    )
    for ref, val, mpn, reason in bad[:args.max_show]:
        print(f"  - {ref:16s} val={val:18s} mpn={mpn:24s} -> {reason}")
    if len(bad) > args.max_show:
        print(f"  ... ({len(bad) - args.max_show} more)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

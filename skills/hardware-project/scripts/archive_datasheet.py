"""把规格书或参考资料放进 reference/<sub_dir>/，并在 tools/resources.json 登记路径、字节数、SHA-256、来源和版本。

用法：
  python tools/archive_datasheet.py lcsc C12345 [C23456 ...]
      从立创产品页取规格书。文件名带 distributor_copy（不是原厂取得的副本）。
  python tools/archive_datasheet.py local 源文件 目标文件名 "source_version" "source_locator" [子目录]
      已经下载好的文件（例如从原厂下的），按 reference/README.md 的规则命名后放进来。
      子目录缺省 datasheet；手册放 manual，其余放 misc。
同一路径已登记且内容相同则跳过；内容不同就报错，不覆盖。
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG = os.path.join(ROOT, "tools", "resources.json")
REF = os.path.join(ROOT, "reference")
UA = {"User-Agent": "curl/8"}


def pages(path):
    try:
        import pymupdf
    except ImportError:
        return None
    return len(pymupdf.open(path))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def register(src, name, version, locator, sub="datasheet"):
    os.makedirs(os.path.join(REF, sub), exist_ok=True)
    if os.path.exists(REG):
        with open(REG, encoding="utf-8") as f:
            reg = json.load(f)
    else:
        reg = {
            "schema": 1,
            "description": "Every tracked file under reference/ with its source, version and sha256.",
            "files": [],
        }
    target = os.path.join(REF, sub, name)
    rel = f"reference/{sub}/" + name
    digest = sha256(src)
    for e in reg["files"]:
        if e["path"] == rel:
            if e["sha256"] != digest:
                raise SystemExit(f"{rel} 已登记但内容不同，不覆盖")
            print("已有", rel)
            return
        if e["sha256"] == digest:
            print("内容和已登记的相同，不再放一份：", e["path"])
            return
    shutil.copyfile(src, target)
    reg["files"].append(dict(
        path=rel,
        bytes=os.path.getsize(target),
        sha256=digest,
        delivery="git",
        generation_input=False,
        source_version=version,
        source_locator=locator,
    ))
    with open(REG, "w", encoding="utf-8", newline="\n") as f:
        json.dump(reg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("登记", rel, os.path.getsize(target))


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
        return r.read()


def clean(s):
    return re.sub(r"[^A-Za-z0-9._+-]+", "-", s).strip("-")


def from_lcsc(code, tmp):
    today = datetime.date.today().isoformat()
    url = f"https://www.lcsc.com/product-detail/{code}.html"
    s = get(url).decode("utf-8", "replace").replace('\\"', '"').replace("\\u002F", "/")
    # 编号不存在时页面会退回推荐页，只认当前编号自己的记录
    i = s.find('"productCode":"%s"' % code)
    if i < 0:
        print(code, "页面里没有该编号的产品记录，请手动找规格书", url)
        return
    rec = s[i:]

    def field(k):
        m = re.search(r'"%s":"([^"]*)"' % k, rec)
        return m.group(1) if m else ""

    model, brand = field("productModel"), field("brandNameEn")
    links = re.findall(r'https://datasheet\.lcsc\.com/datasheet/pdf/[^" ]+\.pdf(?=\?productCode=%s")' % code, s)
    if not links:
        print(code, model, "页面上没有规格书链接，请手动查看", url)
        return
    pdf = os.path.join(tmp, code + ".pdf")
    data = get(links[0])
    if not data.startswith(b"%PDF"):
        print(code, model, "取回来的不是 PDF，请手动查看", links[0])
        return
    with open(pdf, "wb") as f:
        f.write(data)
    n = pages(pdf)
    name = f"{clean(brand)}_{clean(model)}_LCSC-{code}_distributor_copy_download_{today}.pdf"
    ver = f"{brand} {model} datasheet" + (f", {n} pages" if n else "") + f"; distributor copy from LCSC product page, downloaded {today}"
    register(pdf, name, ver, url)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    mode = sys.argv[1]
    if mode == "lcsc":
        tmp = os.path.join(ROOT, ".work", "lcsc")
        os.makedirs(tmp, exist_ok=True)
        for c in sys.argv[2:]:
            from_lcsc(c, tmp)
    elif mode == "local":
        register(*sys.argv[2:7])
    else:
        raise SystemExit(__doc__)

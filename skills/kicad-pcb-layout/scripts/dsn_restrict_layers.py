"""给 KiCad 导出的 Specctra DSN 里指定的网络类补上层限制（Freerouting 1.9.0 认 use_layer）。
KiCad 导出时每个网络类只写线宽、间距和过孔，不写层的限制，受控阻抗的线会被布进参考面不好的内层。

  python dsn_restrict_layers.py board.dsn SE50,DIFF100 F.Cu,B.Cu

在每个点名的网络类的 (circuit ...) 里加一行 (use_layer F.Cu B.Cu)，原地改写，打印改了几个类。
网络类名要和 KiCad 工程里的一致；同一个类已经有 use_layer 的不重复加。
"""
import re
import sys


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    path, classes, layers = sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(",")
    s = open(path, encoding="utf-8", newline="").read()
    n = 0
    for c in classes:
        m = re.search(r"\(class " + re.escape(c) + r"\s.*?\(circuit[ \t]*\r?\n", s, re.S)
        if not m:
            print(f"没找到网络类 {c}")
            continue
        rest = s[m.end():]
        block = rest[:rest.find("(rule")] if "(rule" in rest else rest[:300]
        if "use_layer" in block:
            print(f"{c} 已经有 use_layer")
            continue
        s = s[:m.end()] + "        (use_layer " + " ".join(layers) + ")\n" + s[m.end():]
        n += 1
    open(path, "w", encoding="utf-8", newline="").write(s)
    print(f"限层的网络类：{n}")


if __name__ == "__main__":
    main()

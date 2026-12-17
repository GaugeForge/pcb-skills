# schgen：KiCad 原理图生成框架

用 Python 写 KiCad 10 原理图（S 表达式），每页一个生成器。正确性交给机器检查：ERC、网表对照、栅格、文字归属。新项目把这个目录整个拷到仓库里（例如 `tools/kicad/schgen/`），在项目说明里写清它从哪来。

| 文件 | 作用 |
|---|---|
| `kicad_gen.py` | `Sheet` 类：建符号、摆件、按引脚锚定连线、标签、电源、不连接标记、注记、占位台账、出图断言；三条以上的线相会处自动加连接点；uuid 由稳定的键算出（uuid5） |
| `kicad-format-notes.md` | KiCad 格式的坑：坐标变换、文字方向、电源符号、层次工程、ERC 引脚类型。改生成代码前先读 |
| `field_ownership.py`、`test_field_ownership.py` | 位号和数值的文字归属检查 |
| `netlist_check.py` | 读 KiCad 网表，按期望表逐脚核对 |
| `toolchain.py` | 找 kicad-cli 和 KiCad 的封装库；可用环境变量 `KICAD_CLI`、`KICAD_FOOTPRINT_DIR` 指定 |
| `check_connection_grid.py` | 连接点是否都在 1.27 mm 栅格上 |

规则：
- 连接坐标一律用引脚锚定的接口推导（`place_pin_at`、`gnd_at`、`pwr_at`、`stub`、`wire_pins`、`glabel_pin`、`nc_pin`），不心算。手写坐标只有器件锚点和显式的引线长度。
- 画上图的文字都经占位台账。
- 期望网表从设计文档或厂家资料独立解析，不复用生成器里的引脚字典。
- 位号全工程唯一：每页一个百位段。
- `PWR_FLAG` 每个电源网络只在它诞生的那一页放一个；跑全工程 ERC。

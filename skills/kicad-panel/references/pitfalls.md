# 已知的坑

开工前扫一遍。每条写现象、原因和做法。嘉立创下单页上的坑在 jlc-order 的 [panel.md](../../jlc-order/references/panel.md)。

## 开工前

### 只有 Gerber 就开工拼 Gerber

- **现象。** 只拿到 Gerber 就直接拼 Gerber（例如用 Python 库 gerbonara），等拿到 `.kicad_pcb` 改用 KiCad 加 KiKit 拼，前面拼的那一版只能作废。
- **原因。** 收到 Gerber 就开工，没有先要 KiCad 工程。
- **做法。** 先向设计者要 KiCad 工程，至少要每块板的 `.kicad_pcb`。等的时候只做 [SKILL.md](../SKILL.md) 的第 1 到 3 步。

### 嘉立创的拼板规定漏摘了三条

- **现象。** 拼板没有外框，外形不规则，也没有光点和定位孔，不合嘉立创的规定。
- **原因。** 没把《拼版操作指南》读完就摘，漏了三条。一是外形不规则要加工艺边，二是外框要闭环，三是客户自行拼板要加光点和定位孔。
- **做法。** 整篇读完再摘。排之前拿 [panel.md](../../jlc-order/references/panel.md) 的规定表逐条对一遍。

### DRC 没报同一网络里的窄缝

- **现象。** 同一网络里两块铜之间的窄缝 DRC 不报。例如馈线末端和谐振器外环之间 0.10 mm 的耦合缝，正好卡在板厂高频板的最小线距上（嘉立创的见 jlc-order 的 [panel.md](../../jlc-order/references/panel.md#高频板)），只有从 Gerber 量才看得出来。
- **原因。** 缝两边的铜属于同一网络。DRC 不查同一网络的两块铜之间的间距。
- **做法。** 每块板另外从 Gerber 按图形量最小铜间距，和板厂能力比。可疑的问设计者。

## 排板

### 两条接头边隔着缝面对面

- **现象。** 试排时 DRC 报 courtyards_overlap。
- **原因。** 两块板装边缘接头的边隔着 2 mm 的缝相对。接头封装伸出板边，两个封装的 courtyard 在拼板上重叠。courtyard 是封装上画的一圈轮廓，标出元件装上后要占的地方。
- **做法。** 换网格位置，让接头边对着外框，或者对着别的板没有接头的边。排完看相邻两块板相对的边，不能都在 `no_tab_edges` 里。

### 邮票孔放在板框线上，离铜没有余量

- **现象。** 板边的地铜离板边 0.5 mm 时，直径 0.60 mm 的邮票孔放在板框线上（`mousebite_offset_mm` 设 0），孔边离铜 0.20 mm，刚好等于嘉立创的下限，KiCad DRC 却报了一片 hole_clearance 错误。
- **原因。** 孔半径 0.3 mm，0.5 mm 减去 0.3 mm 只剩 0.2 mm。原板自己设的孔间隙规则（hole_clearance）是 0.25 mm，0.2 mm 比它小。
- **做法。**
  - 脚本默认把孔放在板框线上（嘉立创的规定）。每次跑完先看 `panelize.py` 打印的 DRC 对比，报了 hole_clearance，就把孔心往缝里挪（`mousebite_offset_mm` 取负值），挪到 DRC 不报为止。例如上面这种挪 0.05 mm，孔边离铜 0.25 mm。精确的检查是这个 DRC。
  - 嘉立创会把无铜孔钻大 0.05 mm（见 jlc-order 的 [panel.md](../../jlc-order/references/panel.md#不算问题的差异)），孔边离铜比设计近 0.025 mm。所以 verify 的下限取 0.225 mm，见 [SKILL.md](../SKILL.md#配置) 的 `min_mousebite_copper_mm`。嘉立创的 0.2 mm 指设计值还是成品值，页面没写。
  - verify 按像素量的孔边距离比实际小约 0.03 mm，判定留了 0.04 mm 的偏差，见 [SKILL.md](../SKILL.md#verify-怎么判)。
  - 孔心挪进缝里就不在板框线上，和嘉立创的规定稍有偏离；嘉立创审核不一定提出来，审核通过不等于合规定，见 jlc-order 的 [panel.md](../../jlc-order/references/panel.md#审核)。

## KiKit

### 先建外框再加圆角，板框自相交

- **现象。** KiCad DRC 报 invalid_outline，也就是板框自相交，板框线自己和自己交叉。
- **原因。** 先建了外框，再加铣刀圆角。圆角那一步把外框外角的坐标挪了几微米。
- **做法。** 先在板和筋的内角上加圆角，再建外框。`panelize.py` 已经按这个次序做。

### 设计规则只能从一块板继承

- **现象。** 拼板只带一块板的设计规则。
- **原因。** KiKit 只能从一块板继承设计规则。
- **做法。** `panelize.py` 列出各板的层数、板厚、规则和 `.kicad_dru` 哈希，和继承规则的那块板比。全部相同时，从一块继承就等于继承了全部。层数或板厚不同时，脚本直接报错退出，这几款不能同单。只是设计规则或 `.kicad_dru` 不同时，脚本打印提示，照样往下跑。这时拼板的 DRC 只按继承的那块板查，结果对规则不同的那块板不作数，先问设计者。

### 自定义规则没进拼板工程

- **现象。** 拼板工程里没有 `.kicad_dru`，原板的自定义规则不进拼板的 DRC。
- **原因。** KiKit 只把设计规则写进拼板的 `.kicad_pro`。
- **做法。** 照抄 `design_rules_from` 那块板的 `.kicad_dru`。`panelize.py` 已经做了。

### 出图里多了 CmtUser 层

- **现象。** KiKit 出的 Gerber 默认带 CmtUser 层。
- **原因。** KiKit 在这一层画 V 割线。不用 V 割时这一层没有用处。
- **做法。** 出图时去掉这一层。`panelize.py` 已经去掉。

### Gerber 文件头里有 X2 属性

- **现象。** KiKit 出的 Gerber 文件头里有 X2 属性的字样，而嘉立创只收 RS-274-X、不收 X2（见 jlc-order 的 [capabilities.md](../../jlc-order/references/capabilities.md)）。
- **原因。** KiKit 的嘉立创出图设置把 X2 属性写成 G04 注释，文件仍是 RS-274-X。
- **做法。** 不用改，看一眼文件头核过就行。

### 丝印和原板不一样

- **现象。** 拼板的丝印和原板比有差异，差的部分都在阻焊开窗里。
- **原因。** KiKit 的嘉立创出图设置扣掉阻焊开窗里的丝印。
- **做法。** 这是预期的差异。`verify_panel.py` 把它单独归类，不算问题。

## 核对

### 重跑一次，SHA-256 就变一次

- **现象。** 同样的输入重跑，Gerber 的 SHA-256 每次不同。
- **原因。** Gerber 文本里的光圈编号、元素顺序和日期每次都变。光圈是 Gerber 里画图用的笔头形状。
- **做法。** 结果对不对靠 `verify_panel.py` 的渲染比对，不比哈希。钻孔文件去掉注释行后每次一样。

## 环境

### gerbonara 写出的 Gerber 有格式错

- **现象。** gerbonara 1.6.3 写出的文件头是 "G75"，少了结束符 "*"，pygerber 直接拒绝解析。区域（G36）开头写成 "G01**"，多出一个空语句。
- **原因。** 这两处出在 gerbonara 写文件的代码里。它还要 Python 3.12 以上，和 pcbnew 装不进一个环境。
- **做法。** 别用它写 Gerber。拼板用 KiKit，比对用 pygerber。

### import 不了 pcbnew

- **现象。** 普通的虚拟环境里 import 不了 pcbnew，KiKit 跑不起来。
- **原因。** pcbnew 是 KiCad 读写板图的 Python 模块，装在 KiCad 自带的 Python 里。
- **做法。** 虚拟环境建在 KiCad 自带的 Python 3.11.5 上，带 `--system-site-packages`。

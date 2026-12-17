# pcb-skills

给 AI 编程 agent 用的硬件与 PCB 研发 skill 合集：覆盖硬件项目组织、KiCad 原理图与 PCB 布局布线、KiKit 拼板、嘉立创国内站供料与下单，以及首板验收计划与到板测试。每个 skill 在 [`skills/`](skills/) 下占一个目录，包含 `SKILL.md` 及配套的 `references/`、`scripts/`、`assets/`。skill 正文为中文。

## 包含的 skill

| 阶段 | skill | 管什么 |
|---|---|---|
| 项目组织 | [`hardware-project`](skills/hardware-project/SKILL.md) | 硬件项目目录与文档分工：`docs/`、`analysis/`、`hardware/`、`reference/`（含 Git LFS）、`.work/` 与引用校验钩子 |
| 原理图 | [`kicad-schematic`](skills/kicad-schematic/SKILL.md) | KiCad 原理图：性能指标与规格确认表、符号自建、封装按立创编号取、生成脚本或改动计划写图、ERC 与网表对照门禁、独立审图 |
| 布局布线 | [`kicad-pcb-layout`](skills/kicad-pcb-layout/SKILL.md) | KiCad PCB 布局布线：叠层与阻抗、按块摆放、扇出在前、按坐标手画锁线、电源分配、3D 渲染与机械核对、DRC 与生产文件 |
| 拼板 | [`kicad-panel`](skills/kicad-panel/SKILL.md) | 用 KiKit 把几款 KiCad 板拼成一板在嘉立创同单生产：网格排板、连接筋与邮票孔、外框与工艺边、定位孔与 Mark 点、Gerber 与钻孔比对 |
| 供料下单 | [`jlc-order`](skills/jlc-order/SKILL.md) | 嘉立创国内站供料与下单：SMT 库存门槛、核库存与留证、私有库采买顺序、生产文件与贴装角度换算、PCB/贴片下单与 DFM 确认 |
| 验收规划 | [`test-planning`](skills/test-planning/SKILL.md) | 首板验证与测试计划：每项写明改变什么、所需仪器与条件、台前耗时、能否自测，按四条筛值不值得测 |
| 到板测试 | [`bench-testing`](skills/bench-testing/SKILL.md) | 到板测试时人与 agent 配合：整轮规划、风险递增与最少换线、可执行探头指令、动手前先核实被测状态 |

这些 skill 之间有相对链接互相引用（例如原理图和布局布线链到 `jlc-order` 与 `test-planning`）。请**整套安装**，不要只单独拷其中一个。

## 安装

### Claude Code（插件市场）

```text
/plugin marketplace add GaugeForge/pcb-skills
/plugin install pcb@gaugeforge-pcb-skills
```

如果使用 Claude Code 2.1.275 或更新版本，也可以一行安装：

```text
/plugin install pcb --marketplace GaugeForge/pcb-skills
```

安装后 skill 会带上插件前缀，例如 `pcb:kicad-schematic`。

### 通用 Agent Skills CLI（Codex / Cursor / Antigravity / OpenCode 等）

```bash
npx skills add GaugeForge/pcb-skills
```

### 手动安装

克隆本仓库后，把 `skills/` 下的 7 个目录整体复制或软链接到对应工具的 skills 目录即可。

## 自检

```bash
python check_links.py
claude plugin validate .
```

## 说明与许可证

本仓库为只读分享镜像，上游持续维护并不定期同步更新。

采用 [MIT](LICENSE) 许可证发布：可自由使用、修改和再分发，只需保留版权声明与许可证原文。

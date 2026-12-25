# 保留原生特征名、驱动尺寸与 ISO 异型孔向导

本页对应 [hk9992221 的 Fork](https://github.com/hk9992221/solidworks-automation-skill)。改动仅作用于新调用。已有零件的名称和欠定义草图不会被批量重写。新功能完成离线测试，原生建模效果需在 Windows SolidWorks 上复验。

## 安装与确认

在 Windows PowerShell 中执行。以下以 Codex 为例，Claude 用户可将 `codex` 换为 `claude`。

```powershell
npx github:hk9992221/solidworks-automation-skill --target codex --dry-run
npx github:hk9992221/solidworks-automation-skill --target codex
```

如果目标目录已有上游版本，安装器默认拒绝覆盖。推荐先保留现有安装，按 [源码方式](../README.md#option-2--mcp) 在独立目录中配置 MCP，仅注册需要切换的客户端。需要同时切换 Skill 时，先检查并备份旧目录中的本地改动。明确接受旧目录改名备份后，才给安装命令追加 `--force-reinstall`。

重启对应客户端。在默认发现模式下，用 `sw_search_tools` 搜索“异型孔向导”，确认能看到 `solidworks_create_hole_wizard`。若只有普通孔工具，请检查实际启动的服务端路径。上游 v2.2.0 的已发布安装包不含这些修改。

## 选择建模方式

| 目标 | 入口 | 输入和结果 |
|---|---|---|
| 切除、凸台 | `solidworks_sketch_and_extrude` | 默认检查草图。单向切除允许 `depth_mm=0` 表示贯穿 |
| 按直径、槽宽等自定几何 | `solidworks_create_hole_feature` | 草图平面局部 XY，单位 mm。普通孔、复合孔和半圆端槽使用草图切除 |
| [多段高级孔](advanced-hole.md) | `solidworks_create_advanced_hole` | 原生 `AdvHoleWzd` 特征，近端和远端分别按由外向内的顺序给出孔段 |
| 标准紧固件孔、异型孔向导 | `solidworks_create_hole_wizard` | 模型空间 XYZ，单位 mm。试用单个原生 `HoleWzd` 特征，可有多个定位点 |
| 规则孔距、数量可改 | [设计规格](design-spec.md) 中的 `holes[].pattern` | 单特征通孔或盲孔作为母孔，支持单向、双向线性和整周圆周阵列 |
| 已有母特征的双向线性阵列 | `solidworks_pattern` | 传实际母特征名和两组方向、间距、数量。第二组字段为 `second_direction`、`second_spacing_mm`、`second_count` |
| 需要实体螺旋牙型 | [螺纹孔模板](../subskills/solidworks-threaded-holes/SKILL.md) | 使用独立的 Thread 流程。向导攻丝规格本身不能证明存在螺旋牙型 |

数组数量含母特征。普通孔的底层 Python 脚本使用米，本文 MCP 参数与异型孔 Python 接口使用毫米。设计规格中的单位以规格文件为准。

## 让尺寸承担设计意图

以一张以原点为中心的 120 × 80 mm 板为例。圆孔中心在 (30, 18) mm，可用相对原点的 30、18 和直径控制。若图纸要求孔到右边始终为 30 mm，宽度由 120 增至 140 mm 后，该孔的 X 应移到 40 mm。此时要用右边线作为基准，单纯以原点标注 X 会让孔留在原位置。

1. 建模前写明基准、孔径、边距、孔距及需要联动的几何。优先用有意义的同心、水平、竖直、对称和等距关系。使用规则阵列时只编辑母孔和阵列参数。
2. 以坐标放置初始轮廓后，默认调用 SolidWorks 的完全定义草图功能补尺寸和关系。当前自动补尺寸以原点为基准，不能从坐标反推所需边距。要求随边变化时，应先显式建立相应尺寸或几何关系并复核。
3. 读取 `sketch_quality`。严格模式要求求解器返回完全定义、有驱动尺寸、无未知类型尺寸、无固定关系。纯参考尺寸、批量固定和仅坐标正确均不能通过。完全依靠外部关系而无驱动尺寸的草图也会被保守拦下。
4. 普通圆孔还核对求解后圆心、孔径以及非零偏移所需的定位尺寸。沉孔第二级圆通过同心关系引用底孔，避免重复标注。失败时当前轮廓不再切除，之前已建的特征和草图可能仍在模型中。只有明确要草稿时才能将普通孔或通用拉伸的 `fully_define` 设为 `false`，此时结果仍需复核。
5. 业务标签如“孔组1”放在 `semantic_id`。普通孔从 `feature_evidence.feature_names` 读取实际名称。拉伸和向导从 `feature_name` 读取。传入业务标签默认不改变特征树，只有普通孔工具显式传入 `rename_features=true` 和名称才会改名。
6. 在副本中改一次关键尺寸，重建、核对关联孔位，再保存重开。确认草图由对应特征使用且无错误。检查模型时区分向导自动生成的轮廓草图与用户可编辑的定位草图。

## 示例 · 一个向导特征创建四个 M6 圆柱沉孔

需要单实体零件，板中心在 XY 原点，板底 Z=0，顶面 Z=20 mm，顶面包含以下四点。选用本机 ISO 孔库里内六角圆柱头螺钉的精确规格名。示例使用 `M6`。默认任务模式下将下面的 JSON 作为 `sw_call_tool` 的参数。使用服务端审批时，依照 [文档绑定规则](../mcp-server/README.md#任务授权和可选逐次审批) 在顶层另给 `document_target`。

```json
{
  "name": "solidworks_create_hole_wizard",
  "arguments": {
    "params": {
      "standard": "ISO",
      "hole_type": "counterbore",
      "size": "M6",
      "positions_mm": [[-30, -18, 20], [30, -18, 20], [-30, 18, 20], [30, 18, 20]],
      "end_condition": "through_all"
    }
  }
}
```

支持 `counterbore`（内六角圆柱头沉孔）、`countersink`（内六角沉头螺钉孔）、`clearance`（螺钉间隙孔）、`tapped`（攻丝孔）。每次限同一平面实体面上的 1–100 个点。盲孔传 `end_condition="blind"` 和 `depth_mm`。仅盲攻丝孔另传 `thread_depth_mm`，且不得超过底孔深度。贯穿孔省略深度。当前没有实现 GB、DIN、ANSI 或任意异形截面。多段高级孔另用 [Advanced Hole](advanced-hole.md)。

工具通过 `CreateDefinition`、`InitializeHole` 和 `CreateFeature` 调用本机向导。创建后核对实际类型、规格、深度、孔数、定位点、求解状态和名称。结果中的 `sketch_positions_mm` 是变换后的草图局部坐标，顺序可能变化。多点向导与原生阵列分别建模，前者没有独立阵列特征。

- `ok` 时检查 `feature_type=HoleWzd`、`fully_defined=true`、`hole_count=4`，并对照 `specification` 和 `measurements`。
- `blocked` 时核对本机类型库、孔库、规格和选面条件。
- `review_required` 时查看 `stage`、`error` 和当前特征树。即使未收到创建确认，也可能已有部分特征。向导不自动重试、保存或改用普通切除。

## SW2026 真机验收

在 Windows 上准备可用的 SolidWorks 2026、空白零件模板、`swconst.tlb`、ISO 孔库和已安装仓库依赖的 Python 环境。先手动保存并关闭全部文档，保持 SolidWorks 空会话。在仓库根目录运行，指定一个尚不存在的输出目录。测试期间不要操作 CAD。

```powershell
python tests/manual_sw_hole_wizard.py --output-dir .\wizard-check-01 --size M6
```

脚本新建 120 × 80 × 20 mm 四孔板，检查特征定义和实体圆柱面，保存 `wizard_plate.SLDPRT` 后只读重开复验，并输出 `wizard_check.json`。只有报告为 `pass` 才表示该机器上的该组参数通过。对其他类型应逐一复验。另测普通孔时，给工具传入业务标签，确认树中仍显示本机默认名称。在零件副本中将孔位驱动尺寸从 30 改为 35 mm，核对孔心随动、孔径不变、沉孔保持同心。

# 保留原生特征名、驱动尺寸与异型孔向导

本页对应 [hk9992221 的 Fork](https://github.com/hk9992221/solidworks-automation-skill)。改动仅作用于新调用。已有零件的名称和欠定义草图不会被批量重写。

中文 SolidWorks 2024 SP0.1 实测，普通通孔传入业务标签“孔组1”后仍保留“切除-拉伸1”。修改 X 驱动尺寸 30 → 35 → 30 mm，实测孔心随动，Y 保持 18 mm，直径保持 6 mm。重新打开后草图完全定义。ISO M6 间隙孔、柱形沉头孔和锥形沉头孔以及单面和双面高级孔的四孔板也通过保存及重开检查。其他版本、孔库和规格需分别复验。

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
| 螺纹孔 | 异型孔向导、高级孔或[螺纹孔模板](../subskills/solidworks-threaded-holes/SKILL.md) | 默认用装饰螺纹线。需要实体牙型时显式选 `modeled` |

数组数量含母特征。普通孔的底层 Python 脚本使用米，本文 MCP 参数与异型孔 Python 接口使用毫米。设计规格中的单位以规格文件为准。

## 让尺寸承担设计意图

以一张以原点为中心的 120 × 80 mm 板为例。圆孔中心在 (30, 18) mm，可用相对原点的 30、18 和直径控制。若图纸要求孔到右边始终为 30 mm，宽度由 120 增至 140 mm 后，该孔的 X 应移到 40 mm。此时要用右边线作为基准，单纯以原点标注 X 会让孔留在原位置。

1. 建模前写明基准、孔径、边距、孔距及需要联动的几何。优先用有意义的同心、水平、竖直、对称和等距关系。使用规则阵列时只编辑母孔和阵列参数。
2. 以坐标放置初始轮廓后，默认调用 SolidWorks 的完全定义草图功能补尺寸和关系。当前自动补尺寸以原点为基准，不能从坐标反推所需边距。要求随边变化时，应先显式建立相应尺寸或几何关系并复核。
3. 读取 `sketch_quality`。严格模式要求求解器返回完全定义、有驱动尺寸、无未知类型尺寸、无固定关系。纯参考尺寸、批量固定和仅坐标正确均不能通过。完全依靠外部关系而无驱动尺寸的草图也会被保守拦下。
4. 普通圆孔还核对求解后圆心、孔径以及非零偏移所需的定位尺寸。沉孔第二级圆通过同心关系引用底孔，避免重复标注。失败时当前轮廓不再切除，之前已建的特征和草图可能仍在模型中。只有明确要草稿时才能将普通孔或通用拉伸的 `fully_define` 设为 `false`，此时结果仍需复核。
5. 业务标签如“孔组1”放在 `semantic_id`。普通孔从 `feature_evidence.feature_names` 读取实际名称。拉伸和向导从 `feature_name` 读取。传入业务标签默认不改变特征树，只有普通孔工具显式传入 `rename_features=true` 和名称才会改名。
6. 在副本中改一次关键尺寸，重建、核对关联孔位，再保存重开。确认草图由对应特征使用且无错误。检查模型时区分向导自动生成的轮廓草图与用户可编辑的定位草图。

## 孔标准与螺纹表示

两个工具的 `standard` 默认是 `ISO`，还可选 `GB`、`DIN`、`JIS`、`ANSI_METRIC`、`KS`。例如国标孔传 `"standard": "GB"`。选标准与选螺纹表示相互独立。每种孔形只映射到该标准的一个[紧固件系列](../scripts/sw_hole_standards.py)，规格名和沉头角度须按本机孔库核对。若指定系列不可用，停止并报告，不自动改用 ISO。

以 M6 直攻丝为例，已核对的 SW2024 孔库中，JIS 和 ANSI_METRIC 的 `size` 为 `M6x1.0`，其余四种标准为 `M6`。其他机器和其他孔形需另查。实测范围限于下列试件，不能推断全部 GB/T 系列、细牙、管螺纹或英制规格都能用。

- 中文 SolidWorks 2024 SP0.1 上，六种标准的 M6 贯穿攻丝孔及带台阶的 M6 高级孔均通过四孔板保存、只读重开、重建及草图检查。每件回读到四条原生装饰螺纹线。创建后还逐一检查孔特征下的 `CosmeticThread` 数量和压缩状态，名称返回在 `cosmetic_threads` 中。
- GB M6 另测了盲攻丝孔（底孔 Ø5 深 14，螺纹深 10）、间隙孔（Ø6.6）、柱形沉头孔（Ø11 深 6.8）和锥形沉头孔（Ø12.8，90°）。长度单位为 mm。这些是测试机所选系列的回读值，创建其他规格时仍按本机孔库核对。
- GB M6 还通过 MCP 显式选择了 `modeled`。向导贯穿攻丝孔与上述带台阶的高级孔分别生成四个 `SweepThread`，保存重开后复查了切削体积与牙面。其他标准的实体牙型要另验。

每次新的交互建模任务涉及螺纹且用户未指定时，建孔前询问一次“这次用装饰螺纹线（默认），还是切出实体螺纹牙？”同一任务沿用选择，用户已明确时直接执行。无人值守或接口省略 `thread_representation` 时使用 `cosmetic`。任一模式失败都保留现场，禁止自动切换或重试。已有零件不会自动转换。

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

支持 `counterbore`（柱形沉孔）、`countersink`（锥形沉孔）、`clearance`（螺钉间隙孔）、`tapped`（攻丝孔）。每次限同一平面实体面上的 1–100 个点。盲孔传 `end_condition="blind"` 和 `depth_mm`。仅盲攻丝孔另传 `thread_depth_mm`，且不得超过底孔深度。贯穿孔省略深度。任意异形截面不在此工具范围内。多段孔另用 [Advanced Hole](advanced-hole.md)。

工具用 `CreateDefinition` 和 `InitializeHole` 预检本机孔库。创建后核对标准、紧固件、规格、深度、孔数、定位点、求解状态和名称。`sketch_positions_mm` 是变换后的草图局部坐标，顺序可能变化。多点向导没有独立阵列特征。

### 攻丝孔示例

以下参数创建一个底孔深 14 mm、螺纹深 10 mm 的 ISO M6 盲孔。

```json
{
  "standard": "ISO", "hole_type": "tapped", "size": "M6",
  "thread_representation": "cosmetic", "positions_mm": [[30,18,20]],
  "end_condition": "blind", "depth_mm": 14, "thread_depth_mm": 10
}
```

- **装饰螺纹线** `cosmetic` 调用 `HoleWizard5` 创建带原生装饰螺纹的 `HoleWzd`。回读攻丝孔类型、底径、螺纹直径和终止条件。盲孔另查两个深度。孔壁保留圆柱面，不生成实体牙面。
- **实体牙型** 将上例的 `thread_representation` 改成 `modeled`。先建攻丝底孔，再逐孔切削 `SweepThread`。检查 `modeled_threads` 数量、螺距、旋向、长度、切削体积和牙面。工程图标注需另行核对。

实体模式支持 M3、M4、M5、M6、M8、M10、M12 公制粗牙右旋内螺纹，要求底径与本机 `Metric Tap.SLDLFP` 牙型匹配。此前 SW2024 SP0.1 的 ISO M6 实体试件使用 Ø5 mm 底孔和 `M6x1.0` 轮廓。贯穿螺纹按实测圆柱壁长除以螺距设定圈数，修改板厚后应复查圈数和长度。库存牙型未验证制造公差。

锥形沉头孔的角度在创建前统一为弧度，返回的 `CounterSinkAngle_deg` 为夹角度数。此前实测 ISO M6 为 90°，其他系列按库值核对。重建后还会将每个实体锥面的半角换算成夹角并核对。攻丝孔逐点核对底孔圆柱面的实际直径。

SW2024 选面时首点可能有微小偏差。`initial_pick_error_mm` 记录原始误差，`seed_adjusted` 表示是否已校正。只在能确认新建草图的唯一初始点且偏差不超过 1 mm 时允许校正，最终逐点验收公差仍为 0.001 mm。若重建后 `FastenerType2` 返回 -1，报告保留原始值，并核对初始化的枚举、孔型、非空本地紧固件名称、规格和实际尺寸。

- `ok` 时检查 `feature_type=HoleWzd`、`fully_defined=true`、`hole_count=4`，并对照 `specification` 和 `measurements`。
- `blocked` 时核对本机类型库、孔库、规格和选面条件。
- `review_required` 时查看 `stage`、`error` 和当前特征树。即使未收到创建确认，也可能已有部分特征。向导不自动重试、保存或改用普通切除。

## SW2024 / SW2026 真机验收

在 Windows 上准备可用的 SolidWorks、空白零件模板、`swconst.tlb`、ISO 孔库和已安装仓库依赖的 Python 环境。先手动保存并关闭全部文档，保持 SolidWorks 空会话。在仓库根目录运行，指定一个尚不存在的输出目录。测试期间不要操作 CAD。测试 2026 时将版本号改为 2026。

```powershell
python tests/manual_sw_hole_wizard.py --version 2024 --output-dir .\wizard-check-01 --size M6
```

关闭前一次只读重开的试件后，可单独复验默认装饰盲孔。另选新目录并加 `--thread-representation modeled` 可测实体牙型。省略两个深度参数可测贯穿攻丝。测试其他标准时加 `--standard GB` 等并核对 `--size`。

```powershell
python tests/manual_sw_hole_wizard.py --version 2024 --output-dir .\tap-check-01 --hole-type tapped --size M6 --depth-mm 14 --thread-depth-mm 10
```

脚本新建 120 × 80 × 20 mm 四孔板，检查特征定义和实体圆柱面，保存 `wizard_plate.SLDPRT` 后只读重开复验，并输出 `wizard_check.json`。只有报告为 `pass` 才表示该机器上的该组参数通过。对其他类型应逐一复验。另测普通孔时，给工具传入业务标签，确认树中仍显示本机默认名称。在零件副本中将孔位驱动尺寸从 30 改为 35 mm，核对孔心随动、孔径不变、沉孔保持同心。

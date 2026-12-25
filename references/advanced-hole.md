# 原生高级孔 Advanced Hole

使用 `solidworks_create_advanced_hole` 在活动零件中创建一个可编辑的 `AdvHoleWzd` 特征。适用于单面多段阶梯孔、正反面都有沉孔的通孔，以及含沉头和攻丝段的组合孔。保留 SolidWorks 原生特征名及定位草图名。以下 ISO M6 单面和双面四孔板已在中文 SolidWorks 2024 SP0.1 上通过保存、只读重开和几何复验，特征树显示“高级异型孔1”。其他规格和版本仍需实测。

同版本另测了 ISO、GB、DIN、JIS、ANSI_METRIC 和 KS 的单面四孔板。每个孔由 Ø11 mm 深 6 mm 的柱形沉头段与 Ø5 mm 底孔的 M6 贯穿攻丝段组成。保存并只读重开后，均有四条原生装饰螺纹线。台阶尺寸由请求显式指定，选择孔库不代表自定义尺寸符合特定标准条款。

## 先选对工具

| 设计要求 | MCP 工具 |
|---|---|
| 按自定尺寸做普通切除、圆孔或直槽 | `solidworks_create_hole_feature` |
| 按标准紧固件选单一向导规格 | `solidworks_create_hole_wizard` |
| 多段同轴孔，每段独立指定孔型和尺寸 | `solidworks_create_advanced_hole` |

[从 Fork 源码安装或更新](native-parametric-modeling.md#安装与确认)后重启 MCP 客户端。用 `sw_search_tools` 搜索“高级孔”，应能找到本工具。一次写入会作用于当前活动文档。要指定已保存的目标零件，请按 [MCP 绑定规则](../mcp-server/README.md#任务授权和可选逐次审批) 传递 `document_target`。

## 示例 · 20 mm 厚板，四个双面阶梯孔

板的 XY 中心在原点，顶面 Z=20 mm，底面 Z=0 mm。四个孔共用一个原生高级孔特征。每个孔的近端为 Ø11 深 6 mm，远端为 Ø10 深 3 mm，中间是 Ø6.6 的连接段。中间孔壁长度为 20 − 6 − 3 = 11 mm。规格字符串 `M6` 以本机 ISO 孔库可用值为准。示例直径均为显式给定值，不代表特定标准的推荐加工尺寸。

在默认发现模式中，将以下 JSON 传给 `sw_call_tool`。

```json
{
  "name": "solidworks_create_advanced_hole",
  "arguments": {
    "params": {
      "standard": "ISO",
      "positions_mm": [[-30, -18, 20], [-30, 18, 20], [30, -18, 20], [30, 18, 20]],
      "near_normal": [0, 0, 1],
      "thickness_mm": 20,
      "near_side": [
        {"kind": "counterbore", "size": "M6", "diameter_mm": 11, "depth_mm": 6},
        {"kind": "straight", "size": "M6", "diameter_mm": 6.6, "end_condition": "up_to_next"}
      ],
      "far_side": [
        {"kind": "counterbore", "size": "M6", "diameter_mm": 10, "depth_mm": 3}
      ]
    }
  }
}
```

**单面贯穿示例**。在另一个同尺寸的空白板上试用，完整模式可直接将下方参数传给 `solidworks_create_advanced_hole`。

```json
{
  "params": {
    "positions_mm": [[30, 18, 20]],
    "near_side": [
      {"kind": "counterbore", "size": "M6", "diameter_mm": 11, "depth_mm": 6},
      {"kind": "straight", "size": "M6", "diameter_mm": 6.6, "end_condition": "through_all"}
    ]
  }
}
```

## 参数和支持范围

- 要求当前为单实体零件且已退出草图。选取同一平面上的 1–100 个模型空间 XYZ 入口点，单位 mm，各点使用相同孔段组合。工具按最大段径检查组内孔距。孔心位于指定面内不能保证边距或壁厚合格，制造前仍需按实际工艺检查。
- `near_normal` 为近端面的**向外**法向量，默认 [0, 0, 1]。孔从近端沿反方向向内。双面要求相互平行的平面和实际的 `thickness_mm`。远端点由入口点减去单位外法向乘板厚得到。单面可以省略板厚，指定后也会检查对应的背面。
- 整组共用 `standard`，默认 `ISO`，也可选 `GB`、`DIN`、`JIS`、`ANSI_METRIC`、`KS`。逐段检查 `standard_id` 和 `fastener_type`，本机孔库不匹配时停止。参见[各标准的规格示例及限制](native-parametric-modeling.md#孔标准与螺纹表示)。
- 每个端面的数组均从该面向内排列。近端 1–16 段，远端 0–16 段，总计至少 2 段。每段使用本机所选孔库的精确 `size` 和正的 `diameter_mm`。统一使用分段深度，`depth_mm` 表示本段深度，不能填累计孔深。
- 默认 `end_condition="blind"` 并要求给出 `depth_mm`。近端末段可改为 `through_all` 或 `up_to_next`，这两种情况应省略深度。双面时近端末段须为 `up_to_next`，其余各段均为盲段。已知板厚时，各盲段深度总和必须小于板厚。
- 暂不支持任意曲面入口、非平行双面、基准累计深度、指定曲面终止或独立的螺纹有效深度。同一定位草图的多点不等于独立阵列特征。

| `kind` | 孔段 | 额外参数 |
|---|---|---|
| `counterbore` | 柱形沉孔 | 使用显式直径与终止条件 |
| `countersink` | 锥形沉孔 | 可传夹角 `angle_deg`，省略时采用库角度 |
| `straight` | 螺钉间隙直孔 | 直径可覆盖 |
| `tapped` | 公制内螺纹 | `diameter_mm` 为攻丝底径。默认生成装饰螺纹线 |
| `tapered_tap` | 锥管攻丝孔 | 两种模式均暂不支持锥管螺纹，创建前返回 `blocked` |

## 高级孔的攻丝段

每次新的交互任务涉及螺纹且用户未指定时，建孔前问一次“这次用装饰螺纹线（默认），还是切出实体螺纹牙？”已指定时直接执行。整组攻丝段共用顶层 `thread_representation`，与 `standard` 独立。无人值守或省略参数时使用 `cosmetic`。失败时停止并保留现场，禁止自动切换模式。

- `cosmetic` 在原生高级孔直攻丝段内生成装饰螺纹线，回读各攻丝段 `custom_sizing=1`。保存重开后可用 `inspect_advanced_hole` 复核。
- `modeled` 先建无装饰螺纹的底孔（`custom_sizing=0`），再从各段起始圆边沿孔壁切出实体牙型。要求本机牙型匹配，孔距大于螺纹公称直径，螺纹段与前段不能等径。

以下为此前在 SW2024 SP0.1 通过保存和重开复验的 ISO M6 实体示例。先从顶面切 Ø11 深 6 mm 的柱形沉孔，再从 Z = 14 mm 的台阶面开始，在 Ø5 mm 底孔中切出长 14 mm 的内螺纹。需要装饰螺纹线时把 `modeled` 改为 `cosmetic`。

```json
{
  "params": {
    "standard": "ISO",
    "thread_representation": "modeled",
    "positions_mm": [[30, 18, 20]],
    "thickness_mm": 20,
    "near_side": [
      {"kind": "counterbore", "size": "M6", "diameter_mm": 11, "depth_mm": 6},
      {"kind": "tapped", "size": "M6", "diameter_mm": 5, "end_condition": "through_all"}
    ]
  }
}
```

## 结果检查

- `ok` 要求逐段返回码均成功，特征为 `AdvHoleWzd`，重建后类型、名称、孔位、分段规格及定位草图检查通过。返回 `near_side`、`far_side`、`hole_count`、`sketch_quality` 和 `geometry`。后续编辑用实际 `feature_name`。
- `geometry` 保存切削牙型前各孔位实际圆边的直径和沿孔轴距近端面的深度，单位 mm。直孔、攻丝底孔和柱形沉孔组合检查台阶位置。锥面和入口过渡形状另需剖视检查。定位点按模型到草图的坐标变换核对，自动补驱动尺寸后检查完全定义状态。边距、对称及孔距联动仍需按设计意图复查。
- 仅实体模式下，`modeled_threads` 应对每个孔位的每个攻丝段各有一条记录，特征名互不重复，切除体积均大于零。螺纹生成后原有整圈圆边可能不再完整。保存重开后使用 `scripts.sw_modeled_thread.verify_threads(model, records)` 复查记录中的实体螺纹，`inspect_advanced_hole` 仅检查切削牙型前的高级孔本体。
- `blocked` 表示未调用特征创建。先检查规格、选面、板厚和当前文档。`review_required` 表示需要检查现场，可能已创建部分特征。按 `stage`、`error`、`element_results` 和特征树排查。工具不会自动重试、保存或换成普通切除。

## SolidWorks 2024 / 2026 实机复验

准备已安装依赖的 Windows 环境、标准空白零件模板和可用的 ISO 孔库。SW2024 的部分孔段对象无法直接通过 makepy 转换，脚本从本机 `sldworks.tlb` 读取接口标识。必要时通过 `SOLIDWORKS_TYPELIB_DIRS` 指定类型库所在目录。先保存并关闭已有文档，保持 SolidWorks 空会话。在仓库根目录中选择尚不存在的输出目录。每次只运行一项，运行期间不要操作 CAD。测试 2026 时将版本号改为 2026。

```powershell
python tests/manual_sw_advanced_hole.py --version 2024 --output-dir .\advanced-both
```

检查 `advanced_check.json` 以及只读重开的 `advanced_plate.SLDPRT`。确认特征树保留原名，四个孔的定位草图完全定义，剖切后各段的直径和长度符合预期。手动关闭测试件，恢复空会话后再测单面。

```powershell
python tests/manual_sw_advanced_hole.py --version 2024 --output-dir .\advanced-near --near-only
```

脚本分别验证双面 12 段和单面 8 段圆柱孔壁的直径、起止位置、面积与板件净体积，并在保存后只读重开复查。该试件不覆盖所有螺纹和锥孔规格。

## API 依据

- [IFeatureManager.AdvancedHole2](https://help.solidworks.com/2026/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IFeatureManager~AdvancedHole2.html)
- [高级孔创建及多点定位官方示例](https://help.solidworks.com/2025/English/api/sldworksapi/Create_Advanced_Hole_Example_VB.htm)
- [IAdvancedHoleFeatureData](https://help.solidworks.com/2026/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IAdvancedHoleFeatureData_members.html)
- [直攻丝孔底径选项 swStraightTapHoleCustomSizing_e](https://help.solidworks.com/2026/english/api/swconst/SolidWorks.Interop.swconst~SolidWorks.Interop.swconst.swStraightTapHoleCustomSizing_e.html)

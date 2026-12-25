# 设计规格驱动建模

用一份**可版本控制的设计规格文件**描述零件，再由执行器幂等地重建模型。

## 为什么需要它

祈使式调用（`sketch_circle` → `extrude_boss` → `save`）适合一次性的脚本，但不适合
产品的迭代：工程师真正要做的是"把安装板改成 8mm 厚、四个 M6 孔改成 M8"，
而不是重写整个建模序列。规格文件的三个价值：

1. **可 diff / 可 commit** — 提交的是设计意图，不是一次性脚本。
2. **幂等可重建** — 同一份规格任何时候构建出的特征树结构一致。
3. **内建验证** — `verify` 段在构建后自动回读几何并与期望比对。

## 最小可用规格

```json
{
  "schema_version": "1.0",
  "part_name": "motor_mount",
  "units": "mm",
  "base": { "type": "rect_plate", "width": 120, "height": 80, "thickness": 8 },
  "holes": [
    {
      "id": "mount",
      "type": "through",
      "diameter": 6.6,
      "position": [15, 15],
      "pattern": { "type": "linear", "count": 2, "dx": 90, "count2": 2, "dy2": 50 }
    }
  ],
  "verify": { "envelope_mm": [120, 80, 8], "hole_count": 4, "tolerance_mm": 0.1 }
}
```

## 坐标系约定（重要）

**原点在板料左下角**，板面位于 XY 平面第一象限，沿 +Z 拉伸。

因此 `position: [15, 15]` 就是图纸上"距左边 15、距下边 15"，不必做居中偏移的心算。
这是机械图纸标注孔位的默认方式，规格直接沿用。

> 孔中心若落在板外，或有孔壁超出边界，执行器会在建孔**之前**报错并列出越界的孔。
> 越界的孔在 SolidWorks 里会被静默拒绝（表现为"特征创建成功但不存在"），
> 提前校验能让你立刻知道是坐标问题而不是 API 问题。

## 字段参考

### base（基础实体）

| type | 必填字段 | 说明 |
|---|---|---|
| `rect_plate` | `width` `height` `thickness` | 矩形板，原点在左下角 |
| `cylinder` | `diameter` `height` | 圆柱，轴心在原点 |
| `none` | — | 不建基础实体，只建后续特征（须**显式**写出） |

省略 `base` 会报 `SPEC_EMPTY`：漏写与"只要后续特征"是两种意图，不能默认混同。

### holes（孔）

| type | 必填字段 |
|---|---|
| `through` | `diameter` `position` |
| `blind` | `diameter` `depth` `position` |
| `counterbore` | `diameter` `counterbore_diameter` `counterbore_depth` `position` |
| `countersink` | `diameter` `countersink_diameter` `angle`（包含角，单位为度） `position` |

`id` 建议总是提供。缺省时会自动编号（`H1`、`H2`…）并给出提醒——检验记录需要
稳定的追溯标识，自动编号在插入新孔后会整体错位。

孔的 `id` 用于关联计划和检查记录。默认保留 SolidWorks 原生特征名称，创建后查看
`steps[].feature_names`。孔位填写 `[x, y]` 或 `[x, y, 0]`，盲孔和圆柱沉孔的定深部分
必须短于基体厚度。基体和孔草图都要通过完全定义、驱动尺寸与固定关系检查。
这里的四类孔用轮廓切除或倒角建模。需要在孔向导中编辑标准和紧固件规格时，应使用独立的原生孔向导入口。

### 原生阵列

可为单特征 `through`、`blind` 孔添加 `pattern`。执行器先计算各孔的理论位置，
预检边界、孔间相交和数量，再以回读的母孔特征名建立一个原生阵列。
母孔名称与 `id` 可不同。沉孔、沉头孔涉及多个特征，暂不支持该阵列入口。

**线性阵列**。上方安装板示例在 (15, 15) 创建母孔。X 向两列，间距 90 mm，Y 向两行，
间距 50 mm。四个孔共用一个母孔直径。该例表达固定孔距，板宽改变时孔距仍为 90 mm。

- `position` 是母孔的中心。仅沿一个方向排列时省略 `count2`、`dx2` 和 `dy2`。
- `dx` 和 `dy` 恰有一项非零，允许负值。第二方向的 `dx2`、`dy2` 与第一方向垂直。
  每个方向都需要模型上可选择的平行直边。Z 向和斜向暂不支持。
- `count` 和可选的 `count2` 都含母孔，每项至少为 2。双向孔数为两者的乘积，整个零件最多 200 孔。

**圆周阵列**。以下完整规格在圆柱端面创建 6 个 Ø6 通孔，分布圆半径为 35 mm。

```json
{
  "part_name": "flange",
  "units": "mm",
  "base": { "type": "cylinder", "diameter": 100, "height": 10 },
  "holes": [
    {
      "id": "bolt",
      "type": "through",
      "diameter": 6,
      "position": [0, 0],
      "pattern": { "type": "circular", "count": 6, "radius": 35, "start_angle": 0 }
    }
  ],
  "verify": { "hole_count": 6 }
}
```

- `position` 是阵列圆心，`start_angle` 从 +X 向 +Y 计量，单位为度，默认 0。
  示例中母孔在 (35, 0)。仅支持 360° 整周均布，`count` 包含母孔。
- 默认查找以该圆心为轴心且平行于 Z 轴的圆柱面，例如上例的外圆柱面或已建中心孔。
  还可以在 `pattern` 中指定已有基准轴的 `axis_name`。没有可用轴时会停止建模。
- 母孔的直径与孔位受驱动尺寸控制。分布圆半径和起始角决定初始母孔坐标，不会额外建立极坐标尺寸。

即便关闭 `verify_geometry`，仍需重建并通过阵列验收。执行器检查母孔终止条件、盲孔深度，
再用 B-Rep 回读孔轴与直径。对矩形板或圆柱基体，还核对孔壁轴向长度和独立孔轴总数。
默认几何匹配阈值为 0.01 mm，仅用于校验模型与输入是否相符。
如果选取、建模或验收失败，结果为 `error`，不会改用逐孔切除。检查已生成的特征后再处理，
不要在同一文档中盲目重试。阵列流程已做离线测试，仍需在目标 SolidWorks 版本上实测。

### fillets（圆角）

```json
{ "radius": 4, "axis": "z", "convex_only": true }
```

| 字段 | 说明 |
|---|---|
| `radius` | 圆角半径 |
| `axis` | `x` / `y` / `z` / `vertical` / `all`，只对平行于该轴的边倒圆角 |
| `convex_only` | 只倒凸边（外轮廓） |
| `concave_only` | 只倒凹边（内角） |

圆角半径超过板厚一半时会给出 DFM 警告（SolidWorks 可能无法生成或产生自交）。

选不到边线时该圆角被**跳过并记入警告**，不会退回"对当前选择集操作"——
后者会把圆角加到错误的边上，产生难以排查的模型。

### verify（构建后验证）

| 字段 | 说明 |
|---|---|
| `envelope_mm` | 期望的零件实体外形尺寸，按模型 `[X, Y, Z]` 轴排列 |
| `hole_count` | 期望的孔数 |
| `tolerance_mm` | 尺寸公差（默认 0.1） |
| `min_mass_g` / `max_mass_g` | 质量上下限 |

验证结果有三种状态：`pass`（全部符合）、`warn`（有偏差，需人工复核）、
`skipped`（未提供 verify 段）。**偏差不会自动判为失败**——设计变更也会导致
尺寸变化，必须由工程师判断。

## 单位

`units` 支持 `mm`（默认）、`cm`、`m`、`in`。规格内所有长度按该单位书写，
执行器统一换算为毫米。**不支持猜单位**：未知单位会直接报错。

## 使用方式

```
# 只校验，不建模型（改规格时反复调用）
design_spec_validate  { "spec_path": "D:/designs/motor_mount.json" }

# 校验并构建
design_spec_build     { "spec_path": "D:/designs/motor_mount.json",
                        "output_path": "D:/designs/motor_mount.sldprt" }
```

也可以直接调用 Python：

```python
from scripts.design_spec import load_design_spec
from scripts.build_from_spec import build_from_spec
from scripts.sw_connect import connect_solidworks, new_document, save_document

validation = load_design_spec("D:/designs/motor_mount.json")
if validation["status"] != "ok":
    raise ValueError(validation["errors"])

sw, _ = connect_solidworks()
model = new_document(sw, "part")
audit = build_from_spec(model, validation["normalized"])
print(audit["status"], audit["verification"])
if audit["status"] != "ok":
    raise RuntimeError(audit["errors"] or audit["warnings"])
if not save_document(model, "D:/designs/motor_mount.sldprt"):
    raise RuntimeError("保存失败")
```

## 返回结构与证据

`build_from_spec` 返回的审计结果包含：

| 字段 | 含义 |
|---|---|
| `status` | `ok` / `warn` / `error` |
| `steps` | 每一步的实际执行情况（特征名、位置、是否成功） |
| `hole_count_requested` / `hole_count_created` | 规格要求的孔数 vs 实际创建的孔数 |
| `fillet_results` | 每个圆角选中的边数与特征名 |
| `warnings` | 不阻断的问题（DFM 提示、圆角跳过、材料未分配） |
| `errors` | 阻断性问题，附带可操作的下一步 |
| `measurements.bounding_box` | 毫米包围盒。要求核验 `verify.envelope_mm` 时，按当前配置全部实体的轴向极值测量；否则为近似包围盒。 |
| `measurements.mass_properties` | 回读的质量、体积、材料 |
| `verification` | 与 `verify` 段的比对结论 |

增量检查应看 `steps`：它逐条列出"哪个孔在什么位置、创建成了什么特征"，
便于与图纸逐项核对。

## 常见错误码

| 错误码 | 含义与处理 |
|---|---|
| `SPEC_UNIT_UNSUPPORTED` | 单位不在支持列表；改为 mm/cm/m/in |
| `SPEC_EMPTY` | 未定义 `base`；确认是否漏写，或显式写 `"type": "none"` |
| `SPEC_HOLE_ID_DUPLICATE` | 孔 id 重复，改为唯一值 |
| `SPEC_FIELD_MISSING` | 缺少该孔类型必填的尺寸字段 |
| `SPEC_NOT_POSITIVE` | 尺寸必须为正数 |
| `SPEC_HOLE_TYPE` | 未知孔类型 |
| `SPEC_HOLES_TOO_MANY` | 包含阵列实例在内的总孔数超过 200 |
| `SPEC_PATTERN_INVALID` | 复核类型、数量、方向、间距、半径和字段拼写 |
| `SPEC_PATTERN_UNSUPPORTED` | 当前孔型不支持以单一母特征创建阵列 |
| `SPEC_JSON_INVALID` | JSON 语法错误，附带解析位置 |
| `SPEC_FILE_MISSING` | 文件路径不存在（使用绝对路径） |

校验器**一次性返回全部错误**，而不是遇到第一个就停，便于一次改完。

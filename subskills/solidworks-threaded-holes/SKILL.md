---
name: solidworks-threaded-holes
description: 创建公制内螺纹孔样件，默认使用原生装饰螺纹线，按需选择实体螺旋牙型。支持攻丝底孔、盲孔和贯穿孔、孔口倒角、左旋和右旋以及重建验证。
---

# SolidWorks 螺纹孔样件

## 先确认螺纹表达

每次涉及螺纹的建模任务开始前，用户尚未指定时询问一次「这次用装饰螺纹线（默认），还是切出实体螺旋牙型？」等用户选择后再执行。对同一批零件沿用本次选择，无需逐孔重复询问。用户已明确表示、要求直接按默认处理或使用无人值守脚本时，按明确要求或默认值执行。新任务不沿用上次选择。

- `--thread-representation cosmetic` 是默认值。创建攻丝底孔、原生装饰螺纹线和孔口倒角。STEP 的孔壁无螺旋牙面。
- `--thread-representation modeled` 使用 `Metric Tap` 切削实体螺旋牙型。需要实体牙面或导出含牙型的 STEP 时使用。
- 所选模式失败时停止，保留现场。禁止自动切换模式，禁止用属性或折线草图冒充螺纹特征。

## 选择入口

- 新建单孔样件使用 `scripts/create_threaded_hole_template.py`。内置 M3、M4、M5、M6、M8、M10 和 M12 公制粗牙规格。表外公制规格要求明确 `--tap-drill`。该样件自行指定直径和标注，不自动选用某一国家标准的孔库。
- 在当前零件按标准建孔时查阅 [异型孔向导](../../references/native-parametric-modeling.md) 或 [高级孔](../../references/advanced-hole.md)，核对本机的标准、规格和支持范围。不要另建样件代替修改当前零件。
- 外螺纹、英制及管螺纹、多头螺纹、钻尖与退刀槽的计划见 [扩展路线图](references/threaded-hole-roadmap.md)。

## 操作与验收

1. 在仓库根目录运行 `python scripts/sw_preflight.py`。仅实体模式需要检查本机的 `Metric Tap.SLDLFP` 轮廓及尺寸。
2. 核对规格、旋向、公差等级、孔位边界、底孔直径和深度。螺纹深度不得超过底孔深度。贯穿底孔允许指定较短的螺纹深度。
3. 每次只处理一件。基体和底孔草图使用驱动尺寸并检查完全定义，保留系统原生特征名。
4. 核对 `*_parameters.json` 中的 `thread_representation`、`thread_attempts`、`thread_status` 和 `thread_evidence`。两种模式都要求 `has_tap_drill_cut=true`、`has_mouth_chamfer=true`。
5. 检查 SLDPRT、STEP、审查报告和各视图。核对 `expected_outputs_exist` 和 `previews_not_blank`。验收通过并确认保存后，关闭本次创建的零件，再处理下一件。

| 模式 | 通过状态 | 复核内容 |
|---|---|---|
| 装饰 | `cosmetic-thread-verified` | `CosmeticThread` 未压缩，直径、终止方式和深度正确，添加装饰螺纹线不改变实体体积 |
| 实体 | `real-thread-verified` | `Metric Tap` 切削特征未压缩，规格、螺距、旋向和深度一致，切削体积为正 |

公差等级作为标注属性记录，实际制造公差和退刀量需要单独核对。更多细节见 [实测经验](references/threaded-hole-lessons.md)。

## 示例

默认使用 M6×1 右旋 6H 盲孔和装饰螺纹线。

```powershell
python subskills/solidworks-threaded-holes/scripts/create_threaded_hole_template.py `
  --thread M6 `
  --output-dir C:\CADAutomationWorkbench\m6_cosmetic
```

显式选择实体切削，建立 M6×1 贯穿孔。

```powershell
python subskills/solidworks-threaded-holes/scripts/create_threaded_hole_template.py `
  --thread M6 --thread-representation modeled --through `
  --output-dir C:\CADAutomationWorkbench\m6_modeled
```

`--visible-thread` 默认为 `never`。旧值 `fallback` 按 `never` 处理。仅实体模式允许调试选项 `always`，它在实体切削通过初检后附加 3D 草图。

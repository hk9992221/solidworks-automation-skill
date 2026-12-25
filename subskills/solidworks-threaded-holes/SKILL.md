---
name: solidworks-threaded-holes
description: 生成 ISO 公制实体内螺纹孔样件，覆盖攻丝底孔、盲孔和贯穿孔、孔口倒角、右旋和左旋、Metric Tap 切削及几何复核。原生异型孔向导、高级孔、外螺纹和管螺纹需分别核对支持范围。
---

# SolidWorks Threaded Holes

默认切削实体螺旋牙型。缺少螺纹轮廓、特征创建失败、重建失败或实体证据不足时停止，不允许改用装饰螺纹、3D 草图或自定义属性交付。

## 选择入口

- 新建单孔样件使用 `scripts/create_threaded_hole_template.py`。内置 M3、M4、M5、M6、M8、M10 和 M12 粗牙规格。表外公制规格要求明确 `--tap-drill` 且本机有匹配的轮廓。
- 当前零件的标准孔按 [ISO 异型孔向导](../../references/native-parametric-modeling.md) 执行。多段孔按 [高级孔说明](../../references/advanced-hole.md) 执行。不要把新建样件当作现有零件改孔的替代方案。
- 外螺纹、英制及管螺纹、多头螺纹、钻尖与退刀槽的支持范围见 [扩展路线图](references/threaded-hole-roadmap.md)。

## 样件工作流

1. 从仓库根目录运行 `python scripts/sw_preflight.py`。检查本机 Thread Profiles 中有 `Metric Tap.SLDLFP`。
2. 核对螺纹规格、公差等级、旋向、盲孔或贯穿、螺纹深度、底孔深度及孔位。
3. 检查底孔直径小于公称直径，螺纹深度不超过底孔深度，孔位留有螺纹大径和倒角边界。
4. 定深盲孔使用 `swEndCondBlind`，贯穿孔使用 `swEndCondThroughAll`。按圆心、半径和入口面定位孔口圆边。
5. 用选择标记 1 选择平面圆边并设置 `IThreadFeatureData.Edge`。切削 `Metric Tap` 实体螺纹，保留原生名称。
6. 重建后核对实体切削体积、原生特征、轮廓、旋向、尺寸、螺距和深度。倒角后再次检查特征和定义。
7. 保存零件、导出 STEP 和审查图，核对下方交付证据。公差等级只写入属性，制造公差和退刀量另行复核。

## 模板用法

默认示例为 M6×1 右旋 6H 盲孔。

```powershell
python subskills/solidworks-threaded-holes/scripts/create_threaded_hole_template.py `
  --thread M6 `
  --output-dir C:\CADAutomationWorkbench\solidworks_threaded_hole_output
```

下面的 M8×1 左旋贯穿孔示例指定了表外细牙底孔。

```powershell
python subskills/solidworks-threaded-holes/scripts/create_threaded_hole_template.py `
  --thread M8x1 `
  --tap-drill 7.0 `
  --through `
  --handedness left `
  --thread-class 6H `
  --output-dir C:\CADAutomationWorkbench\m8x1_lh_output
```

`--visible-thread` 默认为 `never`。仅调试时使用 `always`，在实体螺纹通过初检后附加 3D 草图。旧值 `fallback` 按 `never` 处理。

## 交付与验证

检查以下输出文件。

- `*.SLDPRT`
- `*.step`
- `*_parameters.json`
- `*_review_report.json`
- `*_isometric.bmp` 及三视图
- 仅在创建可见螺旋线时生成 `*_thread_evidence.bmp`

`*_parameters.json` 中必须同时检查 `thread_attempts`、`thread_evidence` 和 `thread_status`。所有条件均满足才可交付。

- `has_tap_drill_cut=true` 且 `has_mouth_chamfer=true`。
- `thread_status=real-thread-verified`，`representation=real-thread`，`has_real_thread=true`，`removed_volume_mm3` 为有限正值。
- review 的 `expected_outputs_exist` 和 `previews_not_blank` 为 `true`。
- 标准预览不显示参考平面，不出现穿透实体的 3D 草图虚线，孔位和倒角正确。

详细实测接口、故障原因和官方文档链接见 [螺纹孔实测经验](references/threaded-hole-lessons.md)。未实现能力和验收门槛见 [扩展路线图](references/threaded-hole-roadmap.md)。

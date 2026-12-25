# SolidWorks Threaded Holes

`solidworks-threaded-holes` 是 `solidworks-automation` 的 ISO 公制内螺纹孔子技能。样件默认切削实体螺旋牙型。脚本检查攻丝底孔、终止条件、螺纹深度、孔位边界和重建后的特征树。

## 当前能力

- M3/M4/M5/M6/M8/M10/M12 粗牙 ISO 公制内螺纹。
- 表外 ISO 公制规格必须显式提供攻丝底孔，并要求本机有匹配的螺纹轮廓。
- 盲孔与真正 `Through All` 贯穿孔。
- `Metric Tap` 实体 Thread 切削，创建或复验失败即停止，禁止自动降级。
- 右旋/左旋、螺纹公差属性、孔口倒角、STEP、多视图与结构化审查证据。

上游历史版本在 SolidWorks 2026 实测了 M6×1 6H 右旋盲孔和贯穿孔，均在重建后识别到真实 Thread 特征并通过交付审查。当前版本增加了几何复核，需在目标环境复验。

## 快速使用

```powershell
python scripts\sw_preflight.py

python subskills\solidworks-threaded-holes\scripts\create_threaded_hole_template.py `
  --thread M6 `
  --output-dir C:\CADAutomationWorkbench\solidworks_threaded_hole_output
```

以下示例建立左旋贯穿孔。

```powershell
python subskills\solidworks-threaded-holes\scripts\create_threaded_hole_template.py `
  --thread M8x1 `
  --tap-drill 7.0 `
  --through `
  --handedness left `
  --thread-class 6H `
  --output-dir C:\CADAutomationWorkbench\m8x1_lh_output
```

## 交付证据

默认输出 `SLDPRT + STEP + parameters.json + review_report.json + 等轴测/三视图`。在参数报告中核对 `thread_status=real-thread-verified` 以及 `thread_evidence.removed_volume_mm3`。切削体积取自底孔创建后和螺纹创建后的两次测量，排除孔口倒角。公差等级只作为属性记录。

默认不创建辅助草图。仅在指定 `--visible-thread always` 且实体螺纹初检通过后，才生成附加的调试螺旋线和 `*_thread_evidence.bmp`。旧命令的 `--visible-thread fallback` 与 `never` 等效。

## 暂未宣称稳定的能力

已有零件的标准孔和多段孔分别使用 [异型孔向导](../../references/native-parametric-modeling.md) 和 [高级孔](../../references/advanced-hole.md)。样件脚本未覆盖外螺纹、UNC/UNF/NPT/BSP、多头螺纹、钻尖、攻丝退刀槽和工程图孔标注自动验收，详见 [threaded-hole-roadmap.md](references/threaded-hole-roadmap.md)。

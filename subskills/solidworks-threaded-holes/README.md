# SolidWorks 螺纹孔样件

新建单孔样件时，助手会在每次涉及螺纹的任务开始前询问一次使用装饰螺纹线还是切出实体牙型。已明确选择时直接执行。命令行默认使用装饰螺纹线。

| 参数 | SLDPRT | STEP 实体 | 验证状态 |
|---|---|---|---|
| `--thread-representation cosmetic`（默认） | 底孔、原生装饰螺纹线和倒角 | 光滑孔壁 | `cosmetic-thread-verified` |
| `--thread-representation modeled` | 底孔、实体螺旋牙型和倒角 | 包含螺旋牙型 | `real-thread-verified` |

## 快速使用

在仓库根目录执行以下命令，输出目录应各自独立。每个样件完成审查并关闭后，再开始下一件。

```powershell
python scripts\sw_preflight.py

python subskills\solidworks-threaded-holes\scripts\create_threaded_hole_template.py `
  --thread M6 --output-dir C:\CADAutomationWorkbench\m6_cosmetic
```

需要实体牙型时显式指定 `modeled`。例如生成贯穿底孔并切出 10 mm 深的内螺纹。

```powershell
python subskills\solidworks-threaded-holes\scripts\create_threaded_hole_template.py `
  --thread M6 --thread-representation modeled --through --thread-depth 10 `
  --output-dir C:\CADAutomationWorkbench\m6_modeled
```

## 使用范围

- 内置 M3、M4、M5、M6、M8、M10、M12 公制粗牙，表外公制规格需显式指定 `--tap-drill`。实体模式还需本机匹配的 `Metric Tap` 轮廓。
- 支持盲孔、贯穿孔、部分螺纹深度、左右旋、孔口倒角和公差属性。装饰模式将螺距和旋向写入标注。此样件脚本采用指定直径和自定义标注，不自动选择标准孔库。
- 参数、底孔和螺纹证据见 `*_parameters.json`。核对 `thread_representation`、`thread_status` 与 `thread_evidence`。两种模式分别验证，失败时停止，不切换模式。
- 修改现有零件请参阅 [异型孔向导](../../references/native-parametric-modeling.md) 或 [高级孔](../../references/advanced-hole.md)。样件未覆盖外螺纹、管螺纹、钻尖和攻丝退刀槽。

详见 [样件工作流](SKILL.md)、[实测经验](references/threaded-hole-lessons.md) 和 [扩展路线图](references/threaded-hole-roadmap.md)。

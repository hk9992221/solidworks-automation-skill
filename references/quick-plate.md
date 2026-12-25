# 一次生成带孔矩形板

先把整件参数准备好，再发送一个建模请求。适用于新建单实体、矩形外形、垂直圆通孔与一组相同规格的公制粗牙孔。输出为可编辑的 SolidWorks 零件。已有文件修改、原生阵列、沉孔、斜孔、工程图、外观审查或多格式导出需要相应的专门工具。

## 一次请求

已配置 MCP 时，在发现模式调用一次 `sw_call_tool`，下面是它的完整参数。完整模式直接把 `arguments` 传给同名工具。选择一个新的绝对路径，已有文件不会被覆盖。交互任务未指定螺纹表达方式时，先问一次。用户已确认默认装饰螺纹线时，可以省略该字段。

```json
{
  "name": "solidworks_create_plate",
  "arguments": {
    "params": {
      "width_mm": 40,
      "height_mm": 40,
      "thickness_mm": 5,
      "corner_holes": {"diameter_mm": 4, "edge_distance_mm": 5},
      "tap": {"size": "M4", "thread_depth_mm": 3},
      "output_path": "D:/SWtools/output/plate_40x40x5.SLDPRT"
    }
  }
}
```

本例为 40 × 40 × 5 mm。四角 R2 通孔按直径 Ø4 传入，圆心位于 (5, 5)、(35, 5)、(35, 35)、(5, 35)。中心孔从 (20, 20, 5) 向下攻丝。左下角为 XY 原点，板厚沿 +Z。孔位用可编辑的驱动尺寸和约束求解。自动尺寸以原点为基准，改变板宽后应重新核对右侧边距。要求边距随外形自动联动时应单独建立与板边的约束。

| 字段 | 用法 |
|---|---|
| `corner_holes` | 可省略。圆心到水平、竖直相邻边的距离均为 `edge_distance_mm` |
| `through_holes` | 可省略。数组中每组含 `diameter_mm` 和 `centers_mm`，如 `[{"diameter_mm": 3, "centers_mm": [[10, 20], [30, 20]]}]` |
| `tap` | 可省略。默认一个中心孔。在该对象内指定 `centers_mm` 可改为一组同规格攻丝孔 |
| `tap.standard` 与 `tap.size` | 默认 ISO，另有 GB、DIN、JIS、ANSI_METRIC 和 KS。仅限 M3、M4、M5、M6、M8、M10、M12 粗牙，规格名须匹配本机孔库 |
| `tap.thread_depth_mm` | 有效螺纹深度。省略时贯穿，同时省略底孔深度 |
| `tap.drill_depth_mm` | 底孔圆柱深度，另有钻尖。盲孔省略时按螺纹深度加一个螺距建模。例中 M4×0.7 默认 Ø3.3 深 3.7 mm。此假设列入结果，制造前应明确钻尖、退刀与底厚要求 |
| `tap.thread_representation` | 默认 `cosmetic`。指定 `modeled` 才切实体右旋牙型，需有匹配的 Metric Tap 轮廓 |

总数最多 100 孔。建模前检查边界、碰撞和深度。相同直径的普通通孔共用一个草图和一次切除。攻丝采用原生孔向导。每张草图求解时验证实际尺寸和约束，全部特征完成后只做一次整件检查，再通过实体面核对外廓、孔位、直径、孔深及盲孔底面。成功时 `status=ok`、`model_audit.status=pass`、`saved=true`、`closed=true`。不重复调用保存、关闭和四视图复查。失败时查看 `stage` 和 `error`，不要重复运行造成重复零件。

## 一次运行本地脚本

需要先计算坐标或串联多个已知操作时，在仓库根目录使用项目 Python。当前环境必须有运行本地 MCP 的权限。可直接运行根目录 [SKILL.md](../SKILL.md) 的首个 Python 示例，或将上面的请求保存到 `request.json` 后使用下列代码。

```python
import json
from pathlib import Path
from scripts.sw_mcp_job import run_job

request = json.loads(Path("request.json").read_text(encoding="utf-8"))
result = run_job([{"name": request["name"], "params": request["arguments"]["params"]}])
print(result)
```

`run_job` 为一段脚本启动一个本地 stdio 会话，逐条提交已准备好的操作。每项含 `name`、`params`，支持绑定的已有文档操作还可传 `document_target`。返回精简的结果列表。多项操作各自保留工具内部的安全检查和审批，不共享回滚机制。对有前后文档依赖的操作应核实文档身份，不能假定上一步关闭零件后活动文档仍是目标。

本地脚本继承当前环境，无法沿用其他客户端的私有配置。使用远程服务、完整模式、客户端专属设置或交互审批时，在原客户端直接提交。脚本遇到首次失败、待审批或待复核即停止，`JobError` 提供 `step`、`name`、`result` 和 `completed`。不要用新会话重试部分完成的任务，也不要降低审批级别。

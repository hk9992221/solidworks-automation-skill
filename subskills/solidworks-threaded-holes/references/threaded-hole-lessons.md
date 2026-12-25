# SolidWorks 螺纹孔实测经验

## 2026-08-29 上游历史实测结论

创建数据不完整时，`CreateFeature(ThreadFeatureData)` 可能返回 `None`。

- `InitializeThreadData()` 后 `Type` 默认为空，内公制螺纹必须设置 `Type="Metric Tap"`。
- Thread Profiles 目录必须存在 `Metric Tap.SLDLFP`。官方文档允许 `Type` 使用不带路径和扩展名的轮廓名。
- 平面圆边使用选择标记 `1`，再设置 `IThreadFeatureData.Edge`。
- 已提供平面圆边时，不要再把同一圆边写入 `StartEntity`。
- `IThreadFeatureData` 没有 `LoadReferences(edge)` 创建步骤，不应调用。
- 底孔圆柱面已决定线程直径；不要用公称大径强制 `DiameterOverride=True`。

上游的 M6×1 右旋内螺纹在 SolidWorks 2026 SP01.1 上实测成功。

| 场景 | 底孔 | Thread 终止 | 结果 |
|---|---|---|---|
| 16 mm 基体、12 mm 螺纹深度的盲孔 | Ø5.0、13 mm 定深 | `BlindDepth=12 mm` | `real-thread-verified`，review `pass/100` |
| 16 mm 基体的贯穿孔 | Ø5.0、`Through All` | `Revolutions=16` | `real-thread-verified`，review `pass/100` |

## 官方 API 依据

- [Thread Features and ThreadFeatureData Objects](https://help.solidworks.com/2026/English/api/sldworksapiprogguide/Overview/Thread_Features_and_ThreadFeatureData_Objects.htm)
- [IThreadFeatureData.Type](https://help.solidworks.com/2026/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IThreadFeatureData~Type.html)
- [IThreadFeatureData.Edge](https://help.solidworks.com/2026/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IThreadFeatureData~Edge.html)
- [swThreadEndCondition_e](https://help.solidworks.com/2026/English/api/swconst/SolidWorks.Interop.swconst~SolidWorks.Interop.swconst.swThreadEndCondition_e.html)
- [BlankSketch](https://help.solidworks.com/2026/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IModelDoc2~BlankSketch.html)

## 正确的终止条件

| 操作 | 终止条件 | 值 |
|---|---|---|
| 底孔 `FeatureCut4` | `swEndCondBlind` | 0 |
| 底孔 `FeatureCut4` | `swEndCondThroughAll` | 1 |
| 实体 `ThreadFeatureData` | `swThreadEndCondition_Blind` | 0 |
| 实体 `ThreadFeatureData` | `swThreadEndCondition_Revolutions` | 1 |

贯穿底孔必须用 `FeatureCut4(..., T1=1, ...)`。使用“厚度 + 1 mm”的盲孔虽然视觉上穿透，但特征语义、后续修改和工程图识别都不正确。

## 参数验证底线

以下情况在 COM 调用前就应拒绝。

- NaN/无穷大、非正的基体尺寸、底孔、深度和倒角。
- 底孔直径大于等于公称直径。
- 螺纹深度大于盲孔底孔深度，或贯穿螺纹深度大于板厚。
- 孔中心越出基体，或没有为螺纹大径和孔口倒角保留边界。
- 表外公制螺距却没有显式 `--tap-drill`。攻丝底孔受切削材料、丝锥类型和螺纹百分比影响，不能只靠 `D-P` 通用估算当作确认值。

## 特征持久化证据

脚本在创建底孔后测量单实体体积，切削原生 `Metric Tap` 螺纹并重建，再测一次体积。倒角安排在两次测量之后。体积没有减少、特征类型错误、定义回读不符或重建失败都应阻断导出。

- `thread_attempts` 记录原生特征创建。
- `thread_evidence` 保存原生特征名、类型、螺纹定义和 `removed_volume_mm3`。脚本在倒角后重新检查螺纹定义与特征树。
- `thread_status` 只有 `real-thread-verified` 可通过。装饰螺纹、草图和自定义属性都不能作为实体牙型凭证。

## 可选调试预览

`--visible-thread always` 仅在实体切削初检通过后附加预览草图。脚本按真实螺距计算小数圈，用每圈 32 段折线生成调试图，输出 `*_thread_evidence.bmp` 后隐藏辅助草图。默认不生成调试图。

## 尚未覆盖的制造细节

当前盲孔底孔仍是平底切除，没有建模标准钻尖、有效全牙深度、不完整牙、攻丝退刀量和排屑空间。因此“底孔 + Thread”是良好的 CAD 和工程图语义，但不能在没有工艺复核的情况下宣称已完成全部攻丝工艺设计。

详细扩展顺序和验收门槛见 [threaded-hole-roadmap.md](threaded-hole-roadmap.md)。

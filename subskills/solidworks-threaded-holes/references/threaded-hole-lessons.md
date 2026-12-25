# SolidWorks 螺纹孔实测经验

## 本版默认设置

默认通过 `InsertCosmeticThread3` 在攻丝底孔入口圆边上添加原生装饰螺纹线。样件使用 `swStandardType_StandardNone`，传入公称直径以及包含规格、公差和旋向的标注。只有明确选择 `--thread-representation modeled` 时才创建 `Metric Tap` 实体切削特征。两种模式均禁止自动切换。

## SolidWorks 2024 SP0.1 样件

M6×1 右旋样件通过了装饰和实体两种模式的创建及重建检查。装饰模式使用原生倒角。实体切牙会打断孔口圆边，直接按边倒角可能失败。实体模式改用入口基准面上的完全定义圆草图，做 45° 内收切除，并复查锥面角和去除体积。

## 2026-08-29 上游实体模式历史实测结论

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

- [InsertCosmeticThread3](https://help.solidworks.com/2026/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IFeatureManager~InsertCosmeticThread3.html)
- [ICosmeticThreadFeatureData](https://help.solidworks.com/2026/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.ICosmeticThreadFeatureData_members.html)
- [swCosmeticEndConditions_e](https://help.solidworks.com/2024/english/api/swconst/SolidWorks.Interop.swconst~SolidWorks.Interop.swconst.swCosmeticEndConditions_e.html)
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
| 装饰螺纹线，盲孔或贯穿孔内的部分深度 | `swEndConditionBlind` | 0 |
| 装饰螺纹线，整个板厚 | `swEndConditionThrough` | 2 |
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

装饰模式检查特征树中的原生 `CosmeticThread`、压缩状态、直径、终止方式和深度。创建装饰螺纹线前后测得的实体体积应保持不变，随后才创建孔口倒角。倒角后再次回读螺纹特征和定义。

实体模式在创建底孔后测量单实体体积，切削原生 `Metric Tap` 螺纹并重建，再测一次体积。倒角安排在两次测量之后。体积没有减少、特征类型错误、定义回读不符或重建失败都应阻断导出。

- `thread_attempts` 记录原生特征创建。
- `thread_evidence` 保存原生特征名、类型、螺纹定义和 `removed_volume_mm3`。脚本在倒角后重新检查螺纹定义与特征树。
- `thread_status` 在装饰模式应为 `cosmetic-thread-verified`，实体模式应为 `real-thread-verified`。装饰螺纹、草图和自定义属性都不能作为实体牙型凭证。

## 可选调试预览

`--visible-thread always` 仅在实体切削初检通过后附加预览草图。脚本按真实螺距计算小数圈，用每圈 32 段折线生成调试图，输出 `*_thread_evidence.bmp` 后隐藏辅助草图。默认不生成调试图。

## 尚未覆盖的制造细节

当前盲孔底孔仍是平底切除，没有建模标准钻尖、有效全牙深度、不完整牙、攻丝退刀量和排屑空间。因此“底孔 + Thread”是良好的 CAD 和工程图语义，但不能在没有工艺复核的情况下宣称已完成全部攻丝工艺设计。

详细扩展顺序和验收门槛见 [threaded-hole-roadmap.md](threaded-hole-roadmap.md)。

# 840 激光器操作计划夹具

本目录保存两份来自上游真实酷原 API 的只读操作计划快照（捕获日期：2026-10-27）：

- `laser.840.start.v1-20261027.json`：`GET /api/v2/operations/laser.840.start.v1/plan?systemId=ultrastable-cavity`
- `laser.840.stop.v1-20261027.json`：`GET /api/v2/operations/laser.840.stop.v1/plan?systemId=ultrastable-cavity`

## 模拟器如何使用这些夹具

- **保留计划骨架**：模拟器读取夹具中的 `data`，保留真实的阶段/动作 ID、名称、顺序、设备、命令、目标值、测点引用及参数字典结构。
- **动态生成运行时信息**：响应信封（`requestId`、`generatedAt`）和设备连接状态均由模拟器实时生成，不复用归档时间戳；传入参数覆盖时会同步更新目标值、名称与策略。
- **模拟执行与边界**：
  - 动作耗时由本地 `actionDurationSec` 控制，回读数值由模拟器本地设备模型生成（仅针对明确关联的测点）。
  - 夹具中的 `estimate` 和 `before` 字段仅作计划预览参考，不保证与实时模拟通道逐项一致。
  - 这两份文件只约束**操作计划**结构，不代表真实服务的 `observation` / `report` 结构与模拟器完全一致。

## 维护说明

当上游 840 启停计划发生变更时，更新对应 JSON 文件并核对 `tests/test_kuyuan_simulator_tasks.py` 中的计划对照与逐动作反馈测试。修改后需重启模拟器，并创建**新任务**进行验证（已保存的历史任务保留旧计划，不会被迁移或重放）。

# 08 架构与验证

[总览](README.md) · [主应用架构](../architecture.md) · [接口速查](09-api.md)

## 代码归属

| 边界 | 入口 | 分工 |
|---|---|---|
| 工作台 | [流程模块](../../../frontend/src/modules/flows/) | Vue 画布、图形连线、版本选择、试运行、归档和结果查看。图像只按需读取 |
| 领域 | [流程定义](../../../twin_app/domain/pipeline.py)、[编译器](../../../twin_app/domain/flow_graph.py)、[内置算子](../../../twin_app/domain/operators.py) | 校验拓扑、端口、单位、标签与写入目标，编译公式，不访问外部资源 |
| 采集命令 | [采集归档](../../../twin_app/application/archive.py) | 校验成员、来源、幂等和二进制内容，事务完成后分发实时事件 |
| 流程命令 | [PipelineCommands](../../../twin_app/application/pipelines.py) | 作为 TwinService 的一部分管理版本、操作意图、运行状态和计算测点发布 |
| 调度与计算 | [执行器](../../../twin_app/application/execution.py)、[选样](../../../twin_app/application/flow_inputs.py)、[逐行计算](../../../twin_app/application/calculation.py) | 取固定版本，读取输入，调用算法，复核后提交。实时和批处理各自排队 |
| 文件与元数据 | [数据集](../../../twin_app/application/datasets.py)、[SQLite 存储](../../../twin_app/persistence/pipelines.py) | 生成 CSV、NPY、清单和逐行依据，保留不可变交付版本 |
| 读取 | [只读接口](../../../twin_app/application/reads.py)、[流程查询](../../../twin_app/queries/flow.py) | 文件库独立短读连接，内存库在已有锁内复制。按追加序号固定输入范围 |
| 外部边界 | [本机算法客户端](../../../connectors/algorithms/client.py)、[光镊连接器](../../../connectors/optical_tweezers/) | 处理外部服务协议和 SDK，领域层无设备厂商依赖 |

## 入口与生命周期

- `.\scripts\start-twin.ps1` 构建前端并启动 `scripts.workbench:app`。设置 `TWIN_ALGORITHM_PORTS` 后才允许访问相应本机端口。普通工作台没有操作回调。未注入推理客户端的 `twin_app.server:app` 仍可单独运行内置计算和导出。
- `.\scripts\start-optical-demo.ps1` 在临时目录创建空库，单独启动仿真 SDK 与示例推理进程。通过普通工作台 API 初始化模型、采集、算法和流程。只有这条启动路径装配演示台与临时仿真接口。
- 演示参数 `-WithTrainingExample` 额外启用外部网络示例。启动器通过管道把导出 ZIP 的临时路径交给另一个进程，该进程只训练一次并提供本机推理。工作台从注册信息中获得模型版本与端口，不读取权重。演示没有向浏览器提供执行训练脚本或上传代码的接口。
- 模块导入不打开数据库、不启动线程或外部服务。FastAPI 生命周期创建服务、只读查询、执行器与监控任务。退出时停止接收运行，在检查点取消计算，等工作线程结束后关闭数据库。
- 业务写入统一通过 TwinService。推理、仿真操作、CSV 构建和大对象暂存均在服务锁外完成。发布计算结果前在锁内重新校验版本、测点定义、来源和静态参数。先提交可追溯的运行记录及操作意图，再发布实时读数。普通历史和告警继续独立订阅，失败不引发设备命令重试。

## 单机规模与运维边界

| 项目 | 当前约束 |
|---|---|
| 部署 | 可信本机，单库单进程。无多用户权限体系，勿绑定公网，勿启动多个 Uvicorn worker 共享一个库 |
| 数组 | 固定形状，最多 8 轴，单数组 16 MiB，同次采集的数组合计 64 MiB。外部推理 HTTP 响应至多 32 MiB |
| 计算 | 每图最多 256 个节点。多行窗口最长 10,000 行。固定时间网格最多 5,000,000 个时间桶。单个需保留所有成员的聚合桶每个输入最多 100,000 条 |
| 外部调用 | 含外部算法的运行最多处理 10,000 个时间点。多算法会逐节点调用。试算最多处理 50 个时间点，超时检查在计算步骤之间生效 |
| 查看与交付 | 运行和数据集详情最多展示前 50 条结果。下载完整表以正式生成的 CSV 或 ZIP 为准 |
| 备份 | 停机后一起备份数据库和同名 `.objects`、`.datasets`。运行、采集与数据集暂无自动保留期，需规划容量并定期[只读检查](03-storage.md) |

## 验收入口

在仓库根目录用项目虚拟环境及 Node.js 24 执行。光镊测试需要 SDK 可用的 NumPy 与 SciPy，缺失依赖时检查跳过项。浏览器端测试使用本机 Chrome 和 Playwright，在测试自己创建的临时库及回环端口运行。

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
node frontend/tests/flows/optical-ui.mjs
```

| 核对目标 | 可复用证据 |
|---|---|
| 独立标量旧链路 | [酷原模拟器、历史与训练 CSV](../../../tests/twin_app/pipeline/test_kuyuan_dataset.py) |
| 保存语义 | [原始采集](../../../tests/twin_app/integration/test_archive.py)、[停机文件核验](../../../tests/twin_app/integration/test_archive_check.py) |
| 算法与计算 | [图编译](../../../tests/twin_app/pipeline/test_plans.py)、[特征复用](../../../tests/twin_app/pipeline/test_feature_reuse.py)、[客户端故障](../../../tests/connectors/algorithms/test_inference_client.py) |
| 样本正确性 | [快慢环与迟到](../../../tests/twin_app/pipeline/test_alignment.py)、[数据集与回放](../../../tests/twin_app/pipeline/test_datasets.py) |
| 调度和故障 | [取消、并发确认、重启、过期与写入故障](../../../tests/twin_app/pipeline/test_execution.py) |
| 光镊 | [四场景、回读和复测](../../../tests/connectors/optical_tweezers/test_optical_workbench.py)、[真实 ZIP 到外部推理](../../../tests/connectors/optical_tweezers/test_optical_training.py) |
| 交互 | [工作台自动验收](../../../frontend/tests/flows/optical-ui.mjs)及[前端开发说明](../../../frontend/README.md) |

这些验收覆盖本地软件行为。真实设备时间同步、主控授权、长期磁盘容量、实验时延以及模型在新实验上的效果仍需单独验证。

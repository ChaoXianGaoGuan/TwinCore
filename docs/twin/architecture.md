# 应用架构

本文记录当前实现。V2.1 的十项需求、模块边界及实施顺序见[后端架构演进设计文档](backend-evolution.md)。

TwinCore 工作台在一个进程内运行。浏览器通过 REST 读取平铺快照，通过 WebSocket 接收带版本的增量帧。FastAPI 生命周期创建数据库、服务、流程执行器和监控任务，退出时先停止调度、等待计算和监控退出，再关数据库。[流程执行与外部边界](pipeline/08-architecture.md)说明独立算法服务与光镊仿真台的装配方式。

下表工作台路径相对于 `twin_app/`。`server.py` 管理应用生命周期，`scripts.workbench:app` 负责标准启动时注入允许的 HTTP 推理客户端。测试位于 `tests/twin_app/`，按职责归档，跨模块流程放在 `integration/` 和 `pipeline/`，连接器联调另见 `tests/connectors/`。

| 修改目标 | 入口 | 约束 |
|---|---|---|
| 实体与关系类型 | domain/ontology.py | 属性归类型所有，能力按策略配置，类型与深度解耦 |
| 组合树、实例与关系校验 | domain/core.py | 不访问外部资源 |
| 能力配置、连接状态与规则索引 | domain/state.py | State 将拓扑和各类索引组成同一份候选状态，按模板能力补齐和校验 |
| 测点类型、观测值 | domain/signals.py | 类型校验区分布尔和数值，波形仅发现 |
| 统一写入 | application/service.py | 持锁读取当前状态、协调校验与提交，维护版本并发布事件 |
| 模板迁移 | application/schema.py | 预览和保存共用迁移算法，确认值绑定结构版本、草稿和原属性值 |
| 实例变更 | application/nodes.py | 手工创建、批量追加、编辑、选择性删除。封存和历史查询由服务提供只读函数 |
| 关系和规则 | application/relations.py、application/rules.py | 只在候选状态上替换关系或更新规则索引 |
| 采集校验 | application/ingestion.py | 检查批次来源、信号类型、迟到读数及连接变化，返回整批结果 |
| 图像和采集归档 | domain/archive.py、application/archive.py、persistence/archive.py | 资源就位和归档提交成功后发布观测。普通历史筛选不影响完整批次 |
| 计算图 | domain/pipeline.py、flow_graph.py、operators.py、feature_reuse.py | 草稿、端口匹配、依赖关系、内置算子和训练特征复用，均不进行 I/O |
| 运行与操作 | application/pipelines.py、execution.py、calculation.py | 命令在服务内校验并保存，外部推理与模拟操作在锁外执行 |
| 输入与导出 | application/flow_inputs.py、datasets.py | 按会话或时间取样，提交文件与数据库索引后再开放下载 |
| 历史筛选 | runtime/history.py | HistoryRecorder 逐实例筛选，成功提交后才更新比较基准，节点编辑或删除时清除对应缓存 |
| 查询契约 | application/reads.py | ReadQueries 汇集监控、告警分页、采集归档、流程输入和两项兼容查询，路由无需持有数据库连接 |
| 只读连接 | queries/base.py | 文件库每次查询独立只读连接，私有内存库在服务锁内复制行 |
| 告警查询 | queries/alarms.py | 以事件身份和触发快照独立筛选和翻页，不咨询实时引擎或当前规则 |
| 监控查询 | queries/monitor.py | 观测区间、活动告警及触发标记。文件库按请求单独打开只读连接，内存库用服务锁复制行。首次升级时统一历史与告警样本中的旧时间格式并建立时间轴索引 |
| 结构变更数据 | domain/changes.py | ChangeSet 只包含本次提交所需的值，属性以键值对元组保存 |
| 结构变更计划 | application/changes.py | 比较关系与规则，按受影响节点生成封存和告警更新，不持有连接或发布事件 |
| 表结构、历史、活动告警 | persistence/store.py | 一个公开写方法对应一次 SQLite 事务 |
| 告警条件 | domain/alerts.py | 按观测、规则、磁盘分级或上游状态计算条件，不依赖事件总线 |
| 告警订阅 | runtime/alerts.py | AlertEngine 跳过迟到值，整批保存条件，成功后发布告警变化 |
| 事件契约 | events/contracts.py | 共享不可变事件定义，存储层只返回事件，不调用总线 |
| 应用装配 | bootstrap.py | 每次启动创建一个 EventBus，组装服务、告警、历史和可选的 WebSocket 网关 |
| 实时推送 | runtime/gateway.py | 每连接独立的有界队列，网络发送在业务锁外 |
| 进程内订阅 | events/bus.py | 按注册顺序同步调用，独立记录每个订阅者的处理结果 |
| 磁盘空间 | runtime/monitor.py | 通过应用生命周期任务检查数据库所在分区，文件系统探测不占服务锁 |
| 上游协议 | connectors/kuyuan/client.py、mapping.py | 仅连接器持有外部标识与地址 |
| 手动导入与持续采集 | connectors/kuyuan/import_model.py、collect.py | 只通过标准 HTTP API 访问工作台 |
| 应用入口 | server.py | 组装路由、生命周期、错误映射、WebSocket 和静态页面 |
| 模板、实例、关系与模型批量导入 | api/model.py | 请求校验与业务服务调用 |
| 采集来源、连接和批量观测 | api/ingestion.py | 校验批次并转交服务 |
| 手工观测、最新值与历史 | api/monitor.py | 采样写入经过服务，实时范围沿用原查询。queries/history.py 负责历史趋势和游标明细，同批次共用只读快照，跨批次独立。SQLite 进度回调以 3 秒为查询预算，超时提示缩小范围 |
| 告警与规则 | api/alarms.py | 查询告警、确认事件、维护规则 |
| 系统状态 | api/system.py | 读取服务状态 |
| 展示 | web/js | app 协调刷新，api 处理网络，其他文件各负责一个页面 |

## 查询与装配

每次应用启动时，server.py 打开数据库并创建网关。bootstrap.build_runtime 创建本次运行独占的服务锁和事件总线，返回服务与只读查询两个入口。应用层和 HTTP 层都不能导入 queries 的具体实现。脚本仍可调用 build_service 取得服务。需要区间或分页查询的 Python 调用方使用 runtime.reads.monitor 和 runtime.reads.alarms，原服务对象上的 monitor_queries 和 alarm_queries 已移除。

| 读取内容 | 数据来源 | 并发和顺序 |
| --- | --- | --- |
| 最新值、规则、模型快照 | TwinService 内存状态 | 在服务锁内读取，最新值不要求已写入历史 |
| 最近样本、最近告警 | 装配时绑定的 service.history 和 service.incidents | 沿用服务锁和写连接。最近样本按写入顺序返回并携带迟到标记 |
| 区间样本、活动告警、区间告警、告警分页 | queries 下的独立查询 | 文件库使用只读连接，内存库复用同一把服务锁复制行。区间样本按 timeline_at 排序 |

## 自动化边界检查

运行完整 pytest 套件会包含 `tests/twin_app/architecture/`。单独检查可用 `.\.venv\Scripts\python.exe -m pytest tests/twin_app/architecture -q -p no:cacheprovider`。

- 静态扫描 `twin_app/` 和 `connectors/` 的 Python 导入，按模块与目录分别检查运行时环。类型检查分支仍须遵守依赖方向，动态加载不在静态扫描范围内。
- 事务测试在临时库注入故障，核对数据库、快照、版本与通知。查询测试核对文件库只读连接，内存库仅在测试中通过 SQLite 授权回调拒绝写入。
- 事件测试使用真实订阅顺序，验证批次回滚、告警恢复、迟到值和诊断事件。同步分发期间的网络探测覆盖示例流程的 DNS 与套接字连接。

## 写入顺序

应用层的计算函数只构造候选结果，不持有服务、数据库连接或事件总线。服务在原锁内调用它们，保持业务校验顺序。例如关闭时序能力时先核对类型、规则和实时值，必要时才读取历史。批次校验全部成功后，服务才更新实时值或提交连接变化。

结构写入在同一把服务锁内完成。TwinService 校验候选状态后调用 `plan_changes`，由应用层决定哪些节点需要封存、哪些告警需要关闭及其原因。TwinStore.commit 只接收 `ChangeSet`，按模板、关系、节点及其告警、规则及其告警的顺序在同一事务内执行。持久化层按数据库中实际活动的记录返回告警变化。提交成功后服务替换状态、清理已删除节点的实时值并发布事件。

节点范围沿用调用方给出的顺序。节点删除时先处理质量和连接告警，再处理规则告警，关闭原因均为 `node_deleted`。单独移除连接能力、修改或停用规则保留各自原因。事务中任何一步失败均不推进版本、不发布事件。新库初始化只提交默认模板。

LatestValue.observed_at 优先使用源测量时间。timeline_at 让异常状态定位到采集发现时刻。服务将最近轮询与用于乱序判断的独立观测分开，连续过期报告不推迟恢复门槛。SQLite 用虚拟生成列和 by_observation 索引支持区间检索，用 by_identity 索引按来源、测点及观测标识判重。旧样本与告警快照中的标准时间字符串在首次启动时转换为秒，无法解析的时间回退到采集时间，既有历史记录保留。

实时采样整批校验后先更新非迟到的最新值，再按注册顺序分发只读 SamplesUpdated。历史订阅者按 SignalConfig.history 从原批次筛选，TwinStore 将选中的观测批量写入 samples，告警引擎按节点查找规则并独立提交质量、阈值事件及首次触发的观测和规则快照。两者共享 SQLite 连接和服务锁，各自拥有局部事务。单个订阅者异常只回滚自己的写入并更新健康记录。慢订阅者会延长本轮处理时间。

同一轮分发中的派生事件追加到队尾。AlertEngine 收到采样、磁盘或上游状态后评估条件，只有事务成功才发布 AlarmChanged。持续命中同一条件不会重复发布产生事件。确认、结构变更导致的告警变化也在提交后发布。诊断处理器自身报错只记账，防止 SubscriberChanged 循环触发。

每轮最后用 Change 封装本轮业务事件，网关按一个版本一帧推送。每个浏览器最多缓存 32 帧，超过上限清除积压并要求重新取快照。版本只在本进程内有效。低频模型编辑继续重取快照，不维护第二套树形编辑逻辑。

```mermaid
flowchart LR
  S[TwinService] -->|采样与模型变更| B[EventBus]
  M[磁盘探测] -->|状态| S
  B --> H[历史存储]
  B --> A[告警引擎]
  A -->|告警事务成功后的变化| B
  B --> G[WebSocket 网关]
  G --> UI[浏览器]
```

SourceReported 向网关传递报告时间与来源状态。首次报告、异常变化或上次来源告警提交失败时，UpstreamStatusChanged 触发当前条件复核。定时检查也复核未能落库的来源条件，避免连接器退出后无人重试。该机制不重放样本。Vue 复用单一 WebSocket，由 useHealth 消费快照、报告、磁盘状态和每帧的订阅者状态。

进程退出或订阅失败可能导致历史与告警不一致，没有重放队列。重启只从已保存的历史恢复最新值，未保存的实时值可能丢失。

## 连接器与模型所有权

工作台新库默认只含监测关系类型。前端和脚本都经 HTTP 与 TwinService 交互。实体允许自由改名、移动、维护属性和删除。采样和连接状态分别按 source_id 校验。ID 是可信本机上的来源约定，不能用于鉴权。模型来源不会限制编辑权限。

- 导入脚本默认预览，--apply 重新读取目录并按本次快照版本追加新类型、组合、实例、监测关系和可选规则。已有类型按 ID 复用，实际配置冲突时整批拒绝。已有实体的名称和归属差异只报告。脚本不恢复被用户删除的节点或规则。
- 连接器私有映射按数据库 model_id 和来源 ID 分文件保存。提交前原子写入待确认 ID，成功后发布映射。如果请求超时或进程中断，再次运行导入会核对已落盘的 ID。不要同时运行同一来源的两个导入进程。数据库和映射文件之间没有分布式事务。
- 采集只写可写目标，禁止创建、删除或移动实体。完整目录中消失的设备报告离线，缺失的标量测点报告 unavailable。网络请求失败仅报告来源故障，下一轮重试。恢复只清除此来源的故障。连接器复用采集结果报告作为心跳。SourceMonitor 每 2 秒让服务在写锁内检查来源的单调时钟期限，超时只改变来源状态，原始质量、设备连接和测点历史不变。后端重启后等待首次报告，不根据上次持久化的观测推断在线。

## 索引和恢复

TwinCore 从组合的 parent_group_id 和实例的 group_id 派生 group_children、group_members。应用层 groups.py 在候选状态中一次移动全部成员，禁止成环。ChangeSet 单独记录组合和纯移动，事务提交后发布 groups_changed，前端重读结构。纯移动保留时序缓存、规则与连接状态。关系图独立维护入边、出边和按目标去重的监测来源，允许业务反馈回路。State.validate 校验监测起点的实际时序能力。

酷原连接器把系统、模块映射为组合。设备另建同名组合收纳本体与测点，设备本体启用连接能力，测点通过监测边指向本体。附加映射 group:device 和 edge:signal 不参与目录增删统计。重复导入跳过已映射项。设备组合解散后，新测点跟随本体当前组合。本体被删除后跳过其新测点。采集始终按实例标识与来源进行。

State 按 node_id 维护 property_values、signals、connections。rules 按 rule_id 保存，rules_by_node 在启动时从规则重建。采样只查当前节点的规则。最新值由服务从 samples 恢复，结构变更无需复制历史。

模板编辑在 State.with_schema 中生成候选状态，预览与提交都重新核对现有实例和关系。属性值按节点整体替换，共享旧字典的候选状态不得原地修改内部字段。删除属性的确认令牌关联结构版本、草稿与受影响的值。实例的静态属性和关系均随结构提交，导入不覆盖本地属性。

SQLite 中 property_values 保存每个实例已填写的属性字典，relations 按关系 ID 保存两端及依据。model_groups 保存组合，instances 保存四字段节点。signal_configs 和 connection_states 按节点标识关联，alarm_rules 以规则标识为主键。incident_samples 和 incident_rules 按事件标识分别保存触发时的观测和规则快照，删除规则不删除快照。删除实例会同时清除关联配置、规则并关闭对应活动事件，保留采样和封存标识。

启动时只读写当前模型格式。开发期契约变更后使用新库，已有文件不会自动转换或清空。

## 部署边界

只在可信本机使用，不提供用户鉴权或多进程协调。同一数据库只启动一个应用进程。不要将不同上游环境指向同一个数据库。数据备份应停止应用后进行。历史采样持续追加，启动时仅为开启历史保存的测点从最后一条非迟到历史恢复最新值，长期采集需规划磁盘容量。

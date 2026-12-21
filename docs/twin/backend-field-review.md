# TwinCore 后端冗余字段与过度设计专项审查

> 后续修订：下文记录审查时的行为。批量采样现已拒绝单条来源冲突，单条创建实例时必须通过 value_type 显式启用可选时序。最新行为与迁移示例见[数据契约](data-model.md#标准写入接口)。

基于 `95d616e` 和本地四页 Vue 工作台。此次只调整 Vue 的关系表单和展示，保留后端接口、原工作台、数据库和模拟器行为。

## 结论

核心模型中，和关系核验信息最像的是实体类型描述和无向关系的反向名称。前者有明确阅读用途，后者在无向模式下没有方向可解释。建议保留描述、按方向收起反向名称。**最值得先改的是批量采样的来源输入**，调用方可以提交一个合法但不起作用的来源，容易误判历史数据归属。独立模拟器里有更明确的闲置存储字段，宜单独处理。

### 证据与范围

检查了 `twin_app`、`connectors`、`elementary` 和 `tools/kuyuan_simulator` 共 34 个 Python 文件（含包入口），沿请求模型、校验、事务、事件、查询和客户端追踪读写，并交叉检查测试、脚本、原工作台、Vue 和接口文档。针对关系、来源和快照做了临时 SQLite 实验。代码检索覆盖显式字段引用，也检查了整对象序列化、相等比较、动态字典和请求指纹。未连接真实上游，无法排除仓库外的 API 客户端、插件或运维脚本依赖现有返回字段。

## 一、优先处理的输入歧义

| 项目 | 当前行为与证据 | 建议与验证条件 |
| --- | --- | --- |
| 批量采样的双重来源 | [Samples](../../twin_app/api/ingestion.py) 复用 [LatestValue](../../twin_app/domain/signals.py#L10)，请求可同时带批次和单条 `source_id`。[ingest](../../twin_app/application/service.py#L263) 对照测点配置检查批次来源，再覆盖单条来源。[采集器](../../connectors/kuyuan/collect.py#L12) 已经只填批次来源。 | 先在请求说明和示例中明确批次为准。兼容期允许单条省略或同值，显式冲突先统计，再考虑整批拒绝。区分省略与默认的 manual，避免误拒外部采集。保留历史和告警样本中的真实来源，切换配置不能改写过去。 |
| 无向关系的 `inverse_name` | [RelationType.accepts](../../twin_app/domain/ontology.py#L90) 由 directed 和两端类型决定能否连线。原工作台 [instances.js](../../twin_app/web/js/instances.js#L198) 仅在有向入边使用反向名。Vue [SchemaEditor](../../frontend/src/SchemaEditor.vue) 对两种方向都允许填写。 | 下一轮只对有向关系展示反向名。切换方向时先保留旧值，验证再次切回有向可以恢复。不要把反向名称解释成第二条关系。 |
| 单条创建隐式开启时序能力 | [create_node](../../twin_app/application/service.py#L151) 收到非空单位、指定数据类型、非默认来源、历史策略中任意一种就创建信号。编辑用独立 signal，批量创建用 [NewNode](../../twin_app/domain/state.py) 的嵌套配置。 | 这些参数都会生效。风险是客户端只想指定来源却意外创建数值测点。短期补齐接口示例与组合测试。以后如统一请求结构，在 HTTP 入口转换，沿用现有服务事务，不为此增加服务或表。 |
| 模拟器任务的 `RunInput.reason` | [tasks.py](../../tools/kuyuan_simulator/tasks.py#L285) 用完整请求计算幂等指纹。原因影响重复请求判定，但创建的运行记录及公开摘要均未单列原因。与 [设备命令的必填原因](../../tools/kuyuan_simulator/partner_policy.py#L163) 是不同接口。 | 若需审计，先明确保留期限及可见范围。否则将任务原因标为可选兼容参数，避免宣称已留痕。保持现有幂等语义，复测同键同内容与同键不同原因。 |

## 二、可精简的存储与接口

| 候选 | 依据 | 处置边界 |
| --- | --- | --- |
| 模拟器运行记录 `startIndex` | [创建任务](../../tools/kuyuan_simulator/tasks.py#L324) 时与 index 同值，随 [整份记录](../../tools/kuyuan_simulator/tasks.py#L120) 落盘。index 随执行推进，仓库内未找到读取 startIndex 的地方。 | 最明确的停写候选。先核对旧任务文件和外部读取方，再仅停写新记录。验证旧档恢复、指定动作、完整执行与续跑。保留实际游标 index。 |
| 模拟器 `mode` 与 `singleAction` | 同一处从 single 同时生成两者。执行分支读取 singleAction，[public](../../tools/kuyuan_simulator/tasks.py#L505) 输出两者。 | 可以只存布尔值，在响应边界派生 single/full。收益有限，随下次存储升级处理。保持外部字段和旧档兼容。 |
| 树快照 `health.revision` | [snapshot](../../twin_app/application/service.py#L104) 在同一把锁内调用 status，两处取同一个 change.revision。原工作台消费顶层版本及健康信息，Vue 使用顶层版本。 | 文档明确顶层为准。独立状态接口仍需要自己的版本号。嵌套值开销小，不值得单独破坏兼容性。 |
| 每帧完整 subscribers | [网关](../../twin_app/runtime/gateway.py#L11) 每次发送订阅者健康摘要，另有失败和恢复事件。原工作台 [app.js](../../twin_app/web/js/app.js#L112) 使用整份状态，包含持续变化的计数和时间。 | 有重复传输成本，但只发状态切换会遗漏计数。先测实际帧大小、频率和客户端数，确有瓶颈再考虑版本化增量及重连补齐。 |
| 核心遍历便利方法 | [ancestors、descendants](../../twin_app/domain/core.py#L112) 在仓库内未见直接调用。parent 被 ancestors 使用，children 和 subtree 仍用于删除。 | 可标记为未使用的 Python 接口。如需缩小公开面，先核对外部脚本。它们不占数据库空间，优先级低。 |

## 三、有明确用途的字段

| 模块 | 应保留的内容和原因 |
| --- | --- |
| 关系和模板 | [Relation](../../twin_app/domain/core.py#L24) 的 evidence、verification 属于人工记录。没有自动核验、审批或按状态筛边。原工作台仍可编辑。Vue 新建交给后端默认，编辑通过 [relationPayload](../../frontend/src/model.ts) 保留原值，sameEdge 检查其他窗口是否修改。EntityType.description 供类型详情阅读。属性单位参与已有值的变更保护，测点单位用于读数展示，不应混为一个字段。 |
| 实例与策略 | allowed_children 的 null 和空数组分别表示不限和禁止下级。关系端点空数组表示不限。类型策略约束实例能否启用能力，实例配置记录实际启用情况。[State](../../twin_app/domain/state.py) 还维护规则反向索引，服务于关闭能力与删除清理。 |
| 来源与时间 | [is_late](../../twin_app/domain/signals.py#L64) 优先比较两条可解析的源时间，否则用采集时间。late 决定实时更新、历史筛选与告警。连接来源和信号来源可分别配置。事件级 source 即使没有非迟到样本仍能标识批次。 |
| 事务与事件 | model_id 区分库。revision 检测消息缺口，structure_revision 保护删除和批量追加。模板确认值还绑定草稿与受影响的旧值。[HistoryRecorder](../../twin_app/runtime/history.py#L15) 用 ModelChanged.keys 清缓存，不能因 Vue 选择重读快照而删掉它。 |
| 存储与告警 | [存储层](../../twin_app/persistence/store.py) 的 retired 防止复用旧身份。事件规则和样本快照保存触发当时的事实。active 与 acknowledged 分别表示条件是否仍成立和人员是否已确认。SQLite 主键与 JSON 内标识分别用于索引和对象还原。 |
| 运维 | [磁盘监控](../../twin_app/runtime/monitor.py) 的阈值用于分级，thresholds_gib 是诊断回显。订阅者失败次数、受影响样本数、上次成功和失败时间均由[原工作台](../../twin_app/web/js/health.js)展示。 |
| 连接器和模拟器 | [来源映射](../../connectors/kuyuan/mapping.py#L58) 校验库、来源和上游地址，pending 用于中断恢复。目录元数据承担协议转换和能力发现。模拟器 fromActionId 与 skipCompleted 在请求层明确拒绝不支持的操作，保留可解释的失败语义。 |

## 四、复现实验与后续顺序

使用 `scripts.studio_demo.populate` 生成独立临时库，经 FastAPI TestClient 操作，未写运行库。

1. 固定 mount1 的类型和两端，依次修改附加信息，覆盖三种核验状态。三次均保存成功，节点、信号、规则保持相同，结构版本依次为 1、2、3。非法核验值返回 422。说明附加信息仍会经过常规写入和版本通知，既有删除预览可能失效。
2. 选择 manual 数值测点，批次来源填 manual，单条来源填 mismatch。返回 200，快照中的实际来源为 manual。将批次来源也改为 mismatch 后返回 409。此处未发现绕过测点来源校验的路径。
3. 上述快照中 health.revision 均等于顶层 revision。两者与结构版本不能互换。当前版本计数在服务启动时初始化，不能充当跨重启的永久审计序号。
4. 本轮回归通过前端 7 项、Python 132 项和生产构建。实验为专项抽查，不能代替未来变更时的接口兼容、模拟器旧档恢复和压力测试。

建议先澄清采样来源和隐式启用规则，再独立清理模拟器内部冗余。关系元数据、已有响应字段和数据库结构暂时维持兼容。涉及接口调整时同步更新数据契约、原工作台、Vue、连接器和相关测试。

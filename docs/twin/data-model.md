# 数据模型与接口

每个数据库使用一套活动模型。为兼容旧请求，实体类型数组沿用 levels，位置不再约束深度。node_id 全局唯一且稳定，type_id、property_id 和 relation_type_id 使用字母开头的 ASCII 标识，最长 64 字符。属性 ID 和属性名只需在本类型内唯一。界面复制类型时分配新类型和属性 ID，独立复制能力、属性与子类型限制，不复制实例。

```json
{"name":"光学平台","levels":[
  {"type_id":"optic","name":"反射镜","properties":[
    {"property_id":"diameter","name":"直径","value_type":"number","unit":"mm"}]},
  {"type_id":"stand","name":"支架","allowed_children":[]},
  {"type_id":"point","name":"测点","capabilities":{"timeseries_signal":"required"}}
],"relation_types":[
  {"relation_type_id":"mount","name":"安装于","inverse_name":"承载",
   "source_types":["optic"],"target_types":["stand"]}
]}
```

- GET 和 PUT /api/schema 读取和提交整份模板。已有实例的类型不能删除或换 ID。allowed_children 缺省或 null 表示不限，空数组表示叶节点，其他数组是可选子类型白名单。允许多个根、同类型嵌套和不同深度，不允许归属循环。
- 静态属性支持 text、number、boolean、date（YYYY-MM-DD）和 enum（choices 非空且不重复）。只有数值可指定 unit。required 默认 false。改名保留原 ID。新增必填属性时已有实例不能缺值，建议先设为可选、补齐再切换。已有值时拒绝直接改单位或数据类型。
- POST /api/schema/validate 接收完整草稿，返回 conflicts、removed 和无冲突时的 confirmation。removed 逐属性列出实例总数 instances 及已填写值的节点 ids。涉及已有实例的属性删除须先向用户确认，再 PUT /api/schema?confirmation=令牌 提交相同草稿。过期或范围变化返回 409，采样刷新不影响确认。
- POST /api/nodes 创建人工节点，可传 properties 字典，如 {"diameter":25.4}。PATCH /api/nodes/{key} 支持 name、parent_id（null 移至根）和 properties（整体替换，缺省保持原值）。外部节点只允许补录本地属性。POST /api/nodes/{key}/property 仍专用于实时观测。
- PUT /api/relations/{rid} 新增或编辑关系，正文包含 relation_id、relation_type_id、source_id、target_id。可选 evidence 记录来源，verification 取 unverified（默认）、observed 或 confirmed。DELETE 同路径只解除关系。GET /api/nodes/{key}/relations?direction=both 查询直接关联，可选 in、out。关系类型的 source_types 和 target_types 各自默认不限，directed 默认 true。无向关系两端可互换，反向不重复建边。
- 酷原按 system、module、device、signal 四个稳定标识识别目录类型。自定义旧模板兼容前四项顺序。外部绑定不能禁用，设备需允许连接，测点需允许时序。新增的外部实例没有本地静态值，给同步类型添加必填项可能阻止新目录同步。波形仅同步目录。
- 观测值保存 value、quality、source_at 和 collected_at。质量可为 good、bad、stale、unavailable。采集时间以 Unix 秒保存，源时间按上游原文保留。未采集和数值零含义不同。
- 删除人工子树前调用 delete-preview，提交 DELETE 时携带返回的 structure_revision 作为 revision 查询参数。结构变化会返回 409。历史保留，旧标识封存。
- 告警确认不代表恢复。设备离线、目录缺失、异常质量、失锁和上游失败可产生告警，持续异常去重。

## 存储与查询

template 保存模板，instances 保存结构，retired 封存已删除的 ID，samples 保存历史，incidents 保存告警。GET /api/tree 返回 template、nodes、latest、revision、structure_revision 和 error。历史按插入顺序返回最近 1 至 1000 条。GET /api/alerts 返回最近 100 条。详细请求契约见运行中的 /docs。

## 节点和能力索引

GET /api/tree 的 nodes 数组和创建、改名响应只包含 node_id、type_id、name、parent_id。以前直接读取节点扩展字段的客户端需要改为按 node_id 查询同一快照的索引。

| 快照字段 | 内容 |
|---|---|
| property_values | 按节点、属性 ID 查询静态值，未填省略，零与假保留 |
| relations | 按关系 ID 保存跨节点关系 |
| signals | 测点的 value_type 和 unit |
| connections | 连接状态 online，null 表示未知 |
| bindings | source 和 external_id，没有绑定的节点由人工管理 |
| missing | 上游目录中缺失的节点标识数组，与离线分开处理 |
| latest | 最新观测值，未采集时没有条目 |
| rules | 按 rule_id 查询的规则，node_id 关联测点 |

capabilities 中 timeseries_signal 和 connection_status 默认 disabled，external_binding 默认 optional。三者均支持 disabled、optional、required。旧数组中的时序和连接转换为 required。旧 run_operation 仅保留为类型上的布尔声明，不下发任务。

必需时序或连接在创建、模板升级时自动补齐（默认 number、空单位、连接未知）。必需外部绑定仅由连接器提供，人工不能伪造。已配置的能力不能直接在模板禁用。人工实例创建时传 value_type 或非空 unit 启用可选时序，connection=true 启用可选连接。PATCH 时通过 signal 对象新增时序配置，signal=false 关闭，存在规则或观测时拒绝关闭。connection 可传布尔值。修改模板为可选不会清除已有配置。

## 告警规则

GET /api/rules 返回规则字典。PUT /api/rules/r1 创建或替换下列规则，路径和正文的 rule_id 必须一致，已有规则不能换节点。DELETE /api/rules/r1 删除规则。

```json
{"rule_id":"r1","node_id":"temp_001","name":"温度过高","operator":"gt","threshold":80,"enabled":true}
```

- 同一测点可配多条规则。数值支持 gt、gte、lt、lte、eq、ne，布尔与文本支持 eq、ne。阈值类型须与测点一致。波形不接受规则。
- 从下一次质量为 good 的采样开始判断。每条规则独立触发和恢复，主题为 rule/规则标识。质量异常单独告警，不能证明已有越限已经恢复。修改、停用或删除规则会关闭该规则的活动事件。历史事件的 rule 字段保留原始触发条件，非规则事件或无快照的旧记录为 null。
- 酷原失锁信号首次发现时生成一条等于 false 的规则。重复同步及目录恢复不会重建用户已删除的规则，也不覆盖手工修改。

## 采样与健康状态

POST /api/nodes/{key}/property 成功表示读数已被实时模型接收，历史和告警订阅者的执行结果需另查 GET /api/status。未通过校验的批次不会发布。订阅失败不撤销实时值，也不自动补写。

GET /api/status 保留 enabled、revision，并返回以下内容。

- storage 每 15 秒更新。checked_at 为 Unix 秒，total_bytes 和 free_bytes 为数据库所在分区的总量和剩余量，database_bytes 仅统计主库文件。thresholds_gib 依次为严重、警告、提醒阈值。level 取 normal、notice、warning、critical、unknown 或 memory。探测失败和内存库不返回容量。
- subscribers 以订阅名称为键。history 表示历史批次，alerts 表示采样告警处理，websocket 表示通知调度成功与否，不保证客户端收到。healthy 初始为 null，之后为最近一次调用成功与否。last_success、last_failure 为 Unix 秒，last_error 为最近失败的错误类别。failure_count 统计失败次数，failed_samples 统计失败批次的总样本数。恢复后保留累计值，进程重启清零。各订阅者独立计数，同一批样本可能在多处受影响。


## 迟到观测

当前读数与上一条实时读数的 source_at 都可解析时，按源时间比较。支持含时区的 ISO 8601 时间、十位 Unix 秒和十三位 Unix 毫秒。任一源时间不可解析时改用两条记录的 collected_at。严格早于上一条的读数才判为迟到，相等时按接收顺序更新。没有可用的源时间就无法可靠判断设备端的乱序。

历史订阅者保存迟到读数，GET /api/signals/{key}/history 按写入顺序返回并附带 late 布尔值。重启恢复、最新值和实时告警均跳过迟到记录。首次启动自动给旧 samples 表增加 late 列，旧行默认为 0，不追溯重算。

## WebSocket 增量协议

连接 /ws/live 后收到 kind 为 resync 的帧，浏览器读取 GET /api/tree。此快照包含 revision、enabled 和 health，前端无需定时查询 /api/status。后续每个版本一帧。示例省略诊断详情。

```json
{"revision":8,"kind":"samples","subscribers":{},"events":[
  {"type":"samples_updated","source":"manual","samples":{"p1":{"value":85,"quality":"good","source_at":null,"collected_at":1000}},"late":[]},
  {"type":"alarm_raised","alarm_id":3,"topic":"rule/high","message":"温度 过高"}
]}
```

- samples_updated 中 samples 只含用于更新实时显示的读数。late 列出本轮迟到的测点标识，历史是否落盘取决于 history 订阅者。
- alarm_raised、alarm_updated、alarm_recovered、alarm_acknowledged 分别表示产生、消息变化、恢复和确认。所有页面接收新告警提示，告警页按需查询记录。
- storage_status 和 upstream_status 更新资源及上游状态。subscriber_failed、subscriber_recovered 表示订阅者故障和恢复。每帧附送订阅诊断信息，websocket 的调度状态反映上一次调用结果。
- schema_changed、nodes_changed、relations_changed、rules_changed 通知浏览器重取模型。版本跳跃、重连或队列溢出也需要重取快照。消息不持久化，重连不会补发历史提醒。

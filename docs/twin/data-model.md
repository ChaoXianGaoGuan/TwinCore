# 数据模型与接口

一个数据库保存一套活动模板。用户按从上到下的顺序编辑 levels。唯一的根层级可拥有任意多个实例。相邻层级决定全部合法父子关系，因此无需保存另一套父类型指针。

```json
{"name":"室内监测","levels":[
  {"type_id":"room","name":"房间"},
  {"type_id":"reading","name":"读数","capabilities":["timeseries_signal"]}
]}
```

- type_id 为字母开头的 ASCII 标识，最长 64 字符。层级可改名，已有实例时禁止改变其父层、删除层级或移除能力。
- timeseries_signal 启用独立的观测值和历史。connection_status 表示支持连接状态。run_operation 仅为声明，当前没有下发操作的接口。
- node_id 是全局唯一标识，手工节点留空自动生成。parent_id 只用于实例关系。人工节点可挂在外部节点下。手工编辑支持改名，身份、来源、数据类型和单位创建后固定。
- 酷原使用 kuyuan:层级:外部标识，external_id 保留原始标识。目录按四级位置映射，第三级需连接状态，第四级需时序能力。波形仅同步目录。
- 观测值保存 value、quality、source_at 和 collected_at。质量可为 good、bad、stale、unavailable。采集时间以 Unix 秒保存，源时间按上游原文保留。未采集和数值零含义不同。
- 删除人工子树前调用 delete-preview，提交 DELETE 时携带返回的 structure_revision 作为 revision 查询参数。结构变化会返回 409。历史保留，旧标识封存。
- 告警确认不代表恢复。设备离线、目录缺失、异常质量、失锁和上游失败可产生告警，持续异常去重。

## 存储与查询

template 保存模板，instances 保存结构，retired 封存已删除的 ID，samples 保存历史，incidents 保存告警。GET /api/tree 返回 template、nodes、latest、revision、structure_revision 和 error。历史按插入顺序返回最近 1 至 1000 条。GET /api/alerts 返回最近 100 条。详细请求契约见运行中的 /docs。

## 节点和能力索引

GET /api/tree 的 nodes 数组和创建、改名响应只包含 node_id、type_id、name、parent_id。以前直接读取节点扩展字段的客户端需要改为按 node_id 查询同一快照的索引。

| 快照字段 | 内容 |
|---|---|
| signals | 测点的 value_type 和 unit |
| connections | 连接状态 online，null 表示未知 |
| bindings | source 和 external_id，没有绑定的节点由人工管理 |
| missing | 上游目录中缺失的节点标识数组，与离线分开处理 |
| latest | 最新观测值，未采集时没有条目 |
| rules | 按 rule_id 查询的规则，node_id 关联测点 |

层级能力对所有实例生效。创建节点或给已有层级增加能力时，系统在同一事务补齐对应配置。时序默认 number 和空单位，连接状态默认未知。POST /api/nodes 仍接受 unit、value_type，仅时序层级可指定测点配置。非时序层级请省略这两个字段。run_operation 仍为能力声明。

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
- schema_changed、nodes_changed、rules_changed 通知浏览器重取模型。版本跳跃、重连或队列溢出也需要重取快照。消息不持久化，重连不会补发历史提醒。

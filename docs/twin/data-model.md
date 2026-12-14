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

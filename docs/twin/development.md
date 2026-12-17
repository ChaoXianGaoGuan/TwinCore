# 开发指南

1. 在 tests/twin_app 中写出最小复现场景。保持模拟器测试与孪生测试可独立运行。
2. 层级相关改动先验证 ontology 和 core，再在 service 测试数据库失败时的状态。新字段需要同时考虑已有 JSON 的默认值和保存后的恢复。
3. 新增外部数据源时先写纯转换函数，返回完整的 Discovery 列表（节点、外部绑定、能力数据和首次发现规则）和按节点标识索引的 LatestValue。使用独立来源和标识前缀，区分目录请求失败与合法空目录。通过 sync 和 ingest 提交，避免直接修改核心或 SQL。
4. 新增 UI 功能时使用 api.js 的请求函数和文本节点工具。模板草稿不能被后台采样覆盖。监控页面按实例 signals 索引选择测点。
5. 新增告警时为不同故障设计可区分的 topic，验证持续故障、确认、恢复后再次异常以及进程重启。

## 调试

运行 `.\scripts\start-twin.ps1 -Database ':memory:' -Port 8001` 可临时试验，关闭后丢弃数据。浏览器访问 http://127.0.0.1:8001/docs 检查 API。接口参数错误通常返回 422，节点不存在返回 404，结构冲突返回 409，数据库错误返回 503。

## 注册订阅者

使用 `bootstrap.build_service(store, default, gateway)` 组装完整应用。单独构造 `TwinService(store, default, bus)` 时只具备核心业务逻辑，不自动注册采样历史与告警处理器。

在 bootstrap.py 中通过 `bus.subscribe(SamplesUpdated, "统计", handle_samples)` 添加同步处理器。名称在总线内唯一。SamplesUpdated 提供 source、只读 samples 和迟到标识集合 late。用于实时判断的处理器必须跳过 late。处理器可通过同一个 bus 发布派生事件。事件按先进先出顺序分发，避免同步回调相互递归。禁止形成循环依赖。

回调运行在服务锁内，禁止网络请求、再次写入服务或注册其他订阅者。外部线程通过服务入口提交数据，磁盘探测完成后调用 update_storage。网络发送交给 gateway 在锁外完成。订阅者要让异常传播到总线，以便记录故障。

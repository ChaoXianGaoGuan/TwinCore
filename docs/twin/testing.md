# 验收与回归

在项目根目录运行下列命令。禁用 pytest 缓存可避免 Windows 隔离账户写入共享缓存。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/twin_app -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
Get-ChildItem twin_app/web/js/*.js | ForEach-Object { node --check $_.FullName }
```

核心用例覆盖重复标识、跨层添加、模板冲突、目录缺失、事务回滚、并发创建、历史恢复、告警、删除预览及 WebSocket 通知。test_connector 读取归档目录的超稳腔分支。test_runtime 在临时目录启动模拟器的 ASGI 应用，使用 TestClient 检查批量采集，无需本地端口。

## 手工验收

- 使用独立临时库启动。修改模板为园区、楼栋、楼层、房间、温度，最后一级勾选时序数据。逐层添加，录入 0 和 23.8，查看监控与历史。
- 在已有实例时尝试移除父层，应该收到冲突提示。预览删除房间，检查影响范围并取消。
- 用同一临时文件库重启后检查树和最后读数。内存库不适用于重启测试。
- 另用空白库和默认四级结构开启酷原。模拟器中断后应看到错误状态，重新启动后应恢复采集，重复同步不能产生重复节点。

- 在实例管理中选中数值测点，添加大于 60、大于 80 两条规则。录入 90 应产生两条活动告警，录入 70 只恢复后一条。修改第一条阈值并核对旧事件仍显示原条件。删除规则后重启，确认已删规则不再出现。
- test_components 使用临时库验证新增能力时的事务回滚、规则索引重建、采样与事件快照原子提交、旧版数据库转换和外部重同步。

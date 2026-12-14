# TwinCore 项目协作约定

## 从哪里开始

先读 README.md 和 docs/twin/architecture.md。当前产品范围是一套活动的线性层级模板，允许多个根实例。测点具有独立身份。术语与数据契约见 docs/twin/data-model.md。

## 修改边界

- ontology.py 管理层级，core.py 管理节点不变量。二者不导入 FastAPI、数据库或厂商模块。
- 所有业务写入经过 TwinService。持有服务锁时禁止进行网络请求。新状态通过校验且事务提交后才可对读者可见。
- 外部协议字段只在 connectors 下转换。上游目录消失时保留节点，不级联删除人工数据。
- server.py 管理 HTTP、WebSocket 和生命周期。导入应用模块不能打开数据库或连接上游。
- 网页使用原生 ES 模块。用户输入和外部目录名称用 textContent 渲染。
- 中文注释重点说明不变量、失败语义和设计原因。变更契约时同步更新文档与测试。

## 验证

使用项目虚拟环境执行 `.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`。
测试使用 tmp_path 或内存库，禁止把运行库、上游凭据或本地日志加入版本控制。
修改模拟器时另行核对 docs/api 下的模拟器文档。开发与手工验收步骤见 docs/twin/。

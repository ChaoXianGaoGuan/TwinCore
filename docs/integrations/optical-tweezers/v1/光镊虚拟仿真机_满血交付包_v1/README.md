# 光镊阵列满血版虚拟仿真机（独立交付包 v1）

本交付包为 **100% 独立可运行版本**，无需原项目仓库的任何外部文件，只需安装 `numpy` 与 `scipy` 即可在本地启动**图形化操作界面**，并同步暴露 **Python 原生 SDK** 与 **本地 HTTP REST API**，方便硬件数字孪生与闭环数据采集程序直接联调。

## 快速上手（3 步）

1. **安装轻量依赖**（Python 3.10+）：
   ```bash
   pip install -r requirements.txt
   ```
2. **启动图形操作界面**：
   - Windows 直接双击 `启动图形仿真机.bat`；
   - 或命令行运行：`python gui_server.py --port 8765`。
3. **打开离线图文说明**（直接双击浏览器查看）：
   - [`操作使用说明.html`](./操作使用说明.html) —— 图形操作台 4 块区域图解 + 8 套实验室预设玩法 + 数据导出说明；
   - [`数据接口与二次开发说明.html`](./数据接口与二次开发说明.html) —— Python SDK、HTTP REST API 全端点、快/慢环数据格式与坐标系约定。

## 示例代码与自检测试

- 运行 Python SDK 演示：`python examples/demo_python_sdk.py`
- 运行数字孪生 HTTP 拉流演示（需先启动 `gui_server.py`）：`python examples/demo_digital_twin_client.py`
- 运行全套独立物理与接口自检：`python tests/test_standalone_sim.py`

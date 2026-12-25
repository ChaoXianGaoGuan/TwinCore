"""装配标准工作台。导入时只注入本地 HTTP 推理函数，网络访问严格晚于用户发起运行。"""

from connectors.algorithms.client import infer
from twin_app.server import create_app

app = create_app(infer=infer)

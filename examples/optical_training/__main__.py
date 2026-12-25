"""示例网络在工作台外训练、测试和提供本机推理服务。"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from zipfile import BadZipFile

from . import predict


def make_server(port):
    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_POST(self):
            if self.path != "/predict":
                return self.send_error(404)
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 64 * 1024:
                    return self.send_error(413)
                response = predict(self.server.model, json.loads(self.rfile.read(n)))
                raw = json.dumps(response, allow_nan=False).encode()
            except (KeyError, ValueError, TypeError, ArithmeticError, RecursionError):
                return self.send_error(422, "Invalid input")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fit = commands.add_parser("train", help="从光镊训练数据集生成权重及对接样例")
    fit.add_argument("dataset", type=Path)
    fit.add_argument("--out", type=Path, default=Path("runtime_data/optical-model"))
    fit.add_argument("--port", type=int, default=9022, help="生成注册文件时指定本机推理端口")
    run = commands.add_parser("predict", help="离线预测，默认使用留出的最后一行")
    run.add_argument("directory", type=Path)
    run.add_argument("request", type=Path, nargs="?")
    serve = commands.add_parser("serve", help="在登记的本机端口显式启动模型接口")
    serve.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "train":
            from .training import train
            if not 1 <= args.port <= 65535:
                parser.error("本机推理端口范围为 1 至 65535")
            result = train(args.dataset, args.out, args.port)
        else:
            model = json.loads((args.directory / "model.json").read_text("utf-8"))
            if args.command == "serve":
                if type(model["port"]) is not int or not 1 <= model["port"] <= 65535:
                    parser.error("模型文件中的本机推理端口无效")
                with make_server(model["port"]) as server:
                    server.model = model
                    print(f"仅推理 http://127.0.0.1:{server.server_port}/predict", flush=True)
                    server.serve_forever()
                    return
            path = args.request or args.directory / "request.json"
            result = predict(model, json.loads(path.read_text("utf-8-sig")))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except KeyboardInterrupt:
        return
    except FileExistsError:
        parser.error("输出目录已存在，请通过 --out 选择一个新目录")
    except ModuleNotFoundError as exc:
        parser.error(f"请用装有 NumPy 的 Python 训练，{exc}")
    except (OSError, KeyError, ValueError, BadZipFile, TypeError, ArithmeticError) as exc:
        parser.error(f"光镊示例无法完成，{exc}")


if __name__ == "__main__":
    main()

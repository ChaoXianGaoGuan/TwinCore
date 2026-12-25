"""通过私有管道持有自建 SDK 和算法进程，不连接任何已经运行的仿真服务。"""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

WORKER = Path(__file__).resolve().parents[2] / "scripts/optical_worker.py"


class MissingSDK(RuntimeError):
    """缺少演示依赖时，普通工作台和纯标量测试仍须能够使用。"""


@contextmanager
def _process(command, role):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    with subprocess.Popen([command, "-I", "-B", "-u", str(WORKER), role], creationflags=flags,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        lock = Lock()

        def exchange(method, kwargs):
            if method is not None:
                raw = json.dumps(dict(method=method, arguments=kwargs), allow_nan=False)
                proc.stdin.write((raw + "\n").encode("ascii"))
                proc.stdin.flush()
            answer = proc.stdout.readline()
            if not answer:
                raise RuntimeError(f"光镊 {role} 子进程已退出")
            response = json.loads(answer)
            if "error" in response:
                if method is None and response.get("missing_sdk"):
                    raise MissingSDK(response["error"])
                if method is None or response.get("uncertain"):
                    raise RuntimeError(response["error"])
                raise ValueError(response["error"])
            return response["data"]

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="optical-rpc") as pool:
            def invoke(method=None, **kwargs):
                with lock:
                    try:
                        return pool.submit(exchange, method, kwargs).result(timeout=15)
                    except TimeoutError:
                        # 管道超时后不能确认命令是否生效。只终止自己创建的进程，禁止重试控制请求。
                        proc.kill()
                        raise RuntimeError(f"光镊 {role} 响应超时，请重新启动隔离演示") from None

            try:
                ready = invoke()
                yield ready, invoke
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


@contextmanager
def algorithm_service():
    with _process(sys.executable, "algorithms") as (port, _):
        yield port


def sdk_interpreters(sdk_python=None):
    """优先使用当前环境，再尝试创建此虚拟环境的基准 Python。绝不运行安装脚本。"""
    base = Path(sys.base_prefix) / ("python.exe" if sys.platform == "win32" else "bin/python3")
    choices = [sdk_python] if sdk_python else [sys.executable, str(base)]
    return [candidate for candidate in dict.fromkeys(choices) if Path(candidate).is_file()]


@contextmanager
def _scientific_process(role, sdk_python):
    cause = ""
    for candidate in sdk_interpreters(sdk_python):
        with ExitStack() as stack:
            try:
                ready = stack.enter_context(_process(candidate, role))
            except MissingSDK as exc:
                cause = str(exc)
                continue
            yield ready
            return
    raise MissingSDK("光镊 SDK 需要 numpy 和 scipy，请用 --sdk-python 指定科学计算环境的 Python 完整路径。"
                     + cause)


@contextmanager
def instrument(sdk_python=None):
    with _scientific_process("rig", sdk_python) as (_, invoke):
        yield invoke


@contextmanager
def training_service(sdk_python=None):
    """独立样例只拿到导出的 ZIP。平台不读取模型文件，也不提供上传或训练代码接口。"""
    with _scientific_process("training", sdk_python) as (port, invoke):
        def fit(bundle):
            with TemporaryDirectory(prefix="twincore-ml-") as folder:
                path = Path(folder) / "training.zip"
                path.write_bytes(bundle)
                return invoke("train", path=str(path))
        yield port, fit

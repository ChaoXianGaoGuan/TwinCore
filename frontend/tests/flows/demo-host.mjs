import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

// 同一进程树里的临时库、仿真 SDK、算法和工作台。用系统分配的回环端口，绝不访问已有服务。
const root = fileURLToPath(new URL('../../../', import.meta.url))
const python = process.platform === 'win32' ? '.\\.venv\\Scripts\\python.exe' : './.venv/bin/python'
const script = String.raw`
import socket
import sys
import threading
import asyncio
import uvicorn
from contextlib import contextmanager

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

class Server(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print("READY", sockets[0].getsockname()[1], flush=True)

def shutdown(server):
    sys.stdin.readline()
    server.should_exit = True

@contextmanager
def workbench():
    if "--generic" in sys.argv[1:]:
        # 普通仿真仅回显参数，不装配光镊路由，也不接入任何设备。
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from twin_app.config import Settings
        from twin_app.server import create_app

        def record(operation, params, key, context):
            check = dict(readback_matches=True, valid=operation != "invalid_verification")
            return dict(applied=True, readback=params, verification=check)

        def infer(*args):
            raise AssertionError("仅验证草稿派生，不应调用算法")

        with TemporaryDirectory() as tmp:
            settings = Settings(db=str(Path(tmp) / "test.db"), algorithm_ports=(19023,))
            yield create_app(settings, simulate=record, infer=infer)
    else:
        from scripts.optical_demo import demo_app
        with demo_app(with_training_example="--train" in sys.argv[1:]) as demo:
            yield demo

with workbench() as app, socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    server = Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=3))
    threading.Thread(target=shutdown, args=(server,), daemon=True).start()
    server.run(sockets=[sock])
`

export async function withDemo(test, { training = false, generic = false } = {}) {
  if (!existsSync(new URL('../../../twin_app/web/studio/index.html', import.meta.url)))
    throw new Error('请先执行 npm --prefix frontend run build')
  const flags = generic ? ['--generic'] : training ? ['--train'] : []
  const { chromium } = createRequire(import.meta.url)('playwright')
  const channel = process.env.TWIN_TEST_BROWSER || 'chrome'
  const host = spawn(python, ['-u', '-c', script, ...flags], {
    cwd: root,
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(host, 'exit')
  const output = createInterface({ input: host.stdout })
  try {
    for await (const line of output) {
      if (!/^READY [0-9]+$/.test(line)) continue
      const browser = await chromium.launch({
        headless: true,
        ...(channel === 'chromium' ? {} : { channel }),
      })
      try {
        return await test('http://127.0.0.1:' + line.slice(6) + '/', browser)
      } finally {
        await browser.close()
      }
    }
    throw new Error('演示启动失败，检查 Python 虚拟环境和 SDK。')
  } finally {
    host.stdin.end('\n')
    await exit
  }
}

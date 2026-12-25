import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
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
from scripts.optical_demo import demo_app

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

with demo_app(with_training_example="--train" in sys.argv[1:]) as app, socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    server = Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=3))
    threading.Thread(target=shutdown, args=(server,), daemon=True).start()
    server.run(sockets=[sock])
`

export async function withDemo(test, { training = false } = {}) {
  if (!existsSync(new URL('../../../twin_app/web/studio/index.html', import.meta.url)))
    throw new Error('请先执行 npm --prefix frontend run build')
  const host = spawn(python, ['-u', '-c', script, ...(training ? ['--train'] : [])], {
    cwd: root,
    windowsHide: true,
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(host, 'exit')
  const output = createInterface({ input: host.stdout })
  try {
    for await (const line of output) {
      if (!/^READY [0-9]+$/.test(line)) continue
      return await test('http://127.0.0.1:' + line.slice(6) + '/')
    }
    throw new Error('演示启动失败，检查 Python 虚拟环境和 SDK。')
  } finally {
    host.stdin.end('\n')
    await exit
  }
}

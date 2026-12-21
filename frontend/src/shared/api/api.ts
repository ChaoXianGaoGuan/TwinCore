export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch('/api/' + path, {
    method,
    cache: 'no-store',
    signal: signal
      ? AbortSignal.any([signal, AbortSignal.timeout(12000)])
      : AbortSignal.timeout(12000),
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: JSON.stringify(body),
  })
  if (!res.headers.get('Content-Type')?.includes('json'))
    throw Error('服务暂不可用，请检查后端连接。')
  const data = await res.json()
  if (!res.ok) {
    const reason = data.detail
    throw Error(Array.isArray(reason) ? reason.map((e) => e.msg).join('；') : reason || '请求失败')
  }
  return data
}

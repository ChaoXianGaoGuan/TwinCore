export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
  timeoutMs = 12000,
): Promise<T> {
  const res = await fetch('/api/' + path, {
    method,
    cache: 'no-store',
    signal: signal
      ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)])
      : AbortSignal.timeout(timeoutMs),
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: JSON.stringify(body),
  })
  if (!res.headers.get('Content-Type')?.includes('json'))
    throw Error('服务暂不可用，请检查后端连接。')
  const data = await res.json()
  if (!res.ok) {
    const reason = data.detail
    throw Error(
      Array.isArray(reason)
        ? reason
            .map((e) => [e.loc?.slice(1).join('.'), e.msg].filter(Boolean).join(' · '))
            .join('；')
        : typeof reason === 'object' && reason
          ? JSON.stringify(reason)
          : reason || '请求失败',
    )
  }
  return data
}

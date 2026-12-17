import { apiFetch } from '../api/http'
import { useEffect, useRef, useState } from 'react'

type Platform = 'weibo' | 'xueqiu'
type LoginState = {
  id?: string
  state: string
  message: string
  image?: boolean
  revision?: number
  scan_saved_at?: number
  challenge_visible?: boolean
  window_notice?: string
  session?: {
    state: string
    checked_at?: string | number | null
    retry_at?: number
    retry_reason?: string
    source?: string
    pause_reason?: string | null
    pause_reason_code?: string | null
    verification_pending?: boolean
  }
}
type LoginFrame = { jobId: string; revision?: number; url: string }
const platforms = ['weibo', 'xueqiu'] as const
const label = (platform: Platform) => (platform === 'weibo' ? '微博' : '雪球')
const active = (state?: LoginState) =>
  !!state &&
  ['starting', 'waiting', 'verification', 'cancelling', 'awaiting_collection'].includes(state.state)
const normal = (state?: LoginState) => state?.session?.state === 'normal'
const officialSite = { weibo: 'https://weibo.com/', xueqiu: 'https://xueqiu.com/' } as const

const scanMessage = (state?: LoginState) => {
  if (!state) return '正在读取登录状态…'
  if (state.state === 'awaiting_collection') return '扫码登录成功，官方窗口仍打开'
  if (state.scan_saved_at && state.session?.state !== 'logged_out') return '扫码登录成功'
  if (active(state) || ['error', 'blocked', 'expired', 'cancelled'].includes(state.state))
    return state.message
  if (state.session?.state === 'logged_out') return '未登录'
  if (state.state === 'success') return '扫码登录成功'
  if (normal(state)) return '已有登录凭据'
  if (state.session?.state === 'expired') return '登录已失效，请重新扫码'
  if (state.session?.state === 'unknown' || state.session?.state === 'restricted')
    return '已有登录凭据'
  return '未登录'
}

const collectionMessage = (state?: LoginState) => {
  const session = state?.session
  if (!session) return '尚未读取'
  if (session.state === 'expired') return '登录已失效，请重新扫码'
  if (session.pause_reason_code === 'captcha_required') return '已暂停，平台要求人工安全验证'
  if (session.state === 'restricted') return session.pause_reason || '已暂停，平台访问受限'
  if (session.state === 'logged_out') return '未登录，尚未验证'
  if (session.retry_at)
    return `退避中（${session.retry_reason ?? '等待重试'}；最早重试：${new Date(session.retry_at * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })}）`
  if (session.verification_pending || session.source === 'scan' || session.state === 'unknown')
    return '等待抓取验证'
  if (session.state === 'normal' && session.source === 'monitor') return '登录凭据已通过抓取验证'
  return '尚未验证'
}

export function SocialBrowserLogin({
  available,
  onSaved,
}: {
  available: boolean
  onSaved: () => void
}) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [opening, setOpening] = useState<Platform>()
  const [states, setStates] = useState<Partial<Record<Platform, LoginState>>>({})
  const [images, setImages] = useState<Partial<Record<Platform, LoginFrame>>>({})
  const frames = useRef<Partial<Record<Platform, LoginFrame>>>({})
  const pendingRef = useRef(false)
  const refresh = useRef<() => void>(() => {})
  const priorityPlatform = useRef<Platform>('weibo')
  const epoch = useRef(0)
  const saved = useRef(new Set<string>())
  const onSavedRef = useRef(onSaved)
  onSavedRef.current = onSaved

  function setFrame(platform: Platform, next?: LoginFrame) {
    const previous = frames.current[platform]
    if (previous === next) return
    frames.current[platform] = next
    setImages((current) => ({ ...current, [platform]: next }))
    if (previous) URL.revokeObjectURL(previous.url)
  }
  async function request(platform: Platform, path: string, body?: unknown, signal?: AbortSignal) {
    const response = await apiFetch(`/api/v1/social-monitor/browser/${platform}${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      cache: 'no-store',
      signal,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    })
    if (!response.ok) {
      const result = await response.json().catch(() => null)
      throw new Error(typeof result?.detail === 'string' ? result.detail : '平台登录请求失败')
    }
    return response
  }

  useEffect(() => {
    if (!available) return
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    let polling = false
    let refreshRequested = false
    const poll = async () => {
      polling = true
      refreshRequested = false
      const version = epoch.current
      const stale = () => abort.signal.aborted || version !== epoch.current || pendingRef.current
      let scanning = false
      try {
        if (!document.hidden && !pendingRef.current) {
          const first = priorityPlatform.current
          const order: Platform[] = [first, first === 'weibo' ? 'xueqiu' : 'weibo']
          for (const platform of order) {
            const state: LoginState = await (
              await request(platform, '/status', undefined, abort.signal)
            ).json()
            if (stale()) return
            scanning ||= active(state)
            setStates((current) => ({ ...current, [platform]: state }))
            if (state.state === 'success' && state.id && !saved.current.has(state.id)) {
              saved.current.add(state.id)
              onSavedRef.current()
            }
            const previous = frames.current[platform]
            if (!active(state) || state.state === 'cancelling' || previous?.jobId !== state.id) {
              setFrame(platform)
            }
            if (
              state.image &&
              active(state) &&
              state.id &&
              !(
                previous?.jobId === state.id &&
                state.revision != null &&
                previous.revision === state.revision
              )
            ) {
              try {
                const response = await request(
                  platform,
                  `/image/${state.id}`,
                  undefined,
                  abort.signal,
                )
                const blob = await response.blob()
                if (stale()) return
                const url = URL.createObjectURL(blob)
                // Decode before swapping so a slow image cannot leave an empty viewport.
                const preview = new Image()
                preview.src = url
                try {
                  await preview.decode()
                  if (stale()) return
                  setFrame(platform, { jobId: state.id, revision: state.revision, url })
                } finally {
                  if (frames.current[platform]?.url !== url) URL.revokeObjectURL(url)
                }
              } catch {
                // A transition can expire this image between the status and image reads.
                // Keep the last frame of this job and let the next status poll settle it.
              }
            }
          }
          setError('')
        }
      } catch (err) {
        if (!stale()) setError(err instanceof Error ? err.message : '无法读取登录状态')
      } finally {
        polling = false
        if (!abort.signal.aborted) {
          const interval = scanning || pendingRef.current ? 600 : 4000
          timer = setTimeout(() => void poll(), refreshRequested ? 0 : interval)
        }
      }
    }
    const refreshNow = () => {
      clearTimeout(timer)
      if (polling) refreshRequested = true
      else void poll()
    }
    refresh.current = refreshNow
    document.addEventListener('visibilitychange', refreshNow)
    void poll()
    return () => {
      refresh.current = () => {}
      document.removeEventListener('visibilitychange', refreshNow)
      abort.abort()
      clearTimeout(timer)
      Object.values(frames.current).forEach((frame) => URL.revokeObjectURL(frame.url))
      frames.current = {}
    }
  }, [available])

  async function run(
    platform: Platform,
    action: 'start' | 'cancel' | 'logout' | 'click' | 'scroll_up' | 'scroll_down' | 'check',
    position?: { x: number; y: number },
  ) {
    if (pendingRef.current) return
    if (action === 'logout' && !window.confirm(`退出${label(platform)}登录并暂停该平台监控？`))
      return
    pendingRef.current = true
    priorityPlatform.current = platform
    if (action === 'start') setOpening(platform)
    epoch.current++
    setPending(true)
    setError('')
    try {
      const direct = action === 'start' || action === 'logout'
      const state: LoginState = await (
        await request(
          platform,
          direct ? `/${action}` : '/action',
          direct ? {} : { id: states[platform]?.id, action, ...position },
        )
      ).json()
      setStates((current) => ({ ...current, [platform]: state }))
      if (!active(state) || state.state === 'cancelling') setFrame(platform)
      if (action === 'logout') onSavedRef.current()
    } catch (err) {
      setError(err instanceof Error ? err.message : '登录操作失败')
    } finally {
      pendingRef.current = false
      setOpening(undefined)
      setPending(false)
      refresh.current()
    }
  }

  const scanning = !!opening || platforms.some((platform) => active(states[platform]))
  return (
    <div className="social-browser-login">
      {!available ? (
        <p className="social-muted">平台登录暂不可用，请检查服务状态。</p>
      ) : (
        <>
          {error && (
            <p role="alert" className="social-error">
              {error}
            </p>
          )}
          <div className="social-browser-cards">
            {platforms.map((platform) => {
              const state = states[platform]
              const frame = images[platform]
              const holding = state?.state === 'awaiting_collection'
              const interactive =
                !pending &&
                state?.image &&
                state.state !== 'cancelling' &&
                (state.revision == null || state.revision === frame?.revision)
              return (
                <article className="social-browser-card" key={platform}>
                  <h4>{label(platform)}</h4>
                  <p>
                    <strong>扫码登录：</strong>
                    <span role="status">
                      {opening === platform ? '正在打开官方登录页…' : scanMessage(state)}
                    </span>
                  </p>
                  <p aria-live="polite">
                    <strong>采集验证：</strong>
                    {collectionMessage(state)}
                  </p>
                  {state?.session?.pause_reason_code === 'captcha_required' &&
                    state.state !== 'verification' &&
                    !state.challenge_visible && (
                      <p>
                        采集没有提供可直接打开的验证页。如果下方官方画面没有验证提示，请在
                        <a href={officialSite[platform]} target="_blank" rel="noopener noreferrer">
                          {label(platform)}官方页面
                        </a>
                        或 App 查看安全提示；验证完成后再恢复监控。没有验证提示时请保持暂停。
                      </p>
                    )}
                  {state?.window_notice && <p>{state.window_notice}</p>}
                  {state?.scan_saved_at && ['blocked', 'error'].includes(state.state) && (
                    <p>官方窗口已关闭：{state.message}</p>
                  )}
                  <div className="social-actions">
                    {active(state) ? (
                      <button
                        className="button"
                        type="button"
                        disabled={pending || state?.state === 'cancelling'}
                        onClick={() => void run(platform, 'cancel')}
                      >
                        {state?.state === 'cancelling'
                          ? '正在关闭…'
                          : holding
                            ? '关闭窗口'
                            : '取消扫码'}
                      </button>
                    ) : normal(state) ? (
                      <button
                        className="button"
                        type="button"
                        disabled={pending}
                        onClick={() => void run(platform, 'logout')}
                      >
                        退出登录
                      </button>
                    ) : (
                      <button
                        className="button"
                        type="button"
                        disabled={pending || scanning || !state}
                        onClick={() => void run(platform, 'start')}
                      >
                        扫码登录
                      </button>
                    )}
                  </div>
                  {(opening === platform || (active(state) && state?.state !== 'cancelling')) &&
                    (!frame || frame.jobId !== state?.id) && (
                      <div className="social-browser-placeholder">正在准备登录画面…</div>
                    )}
                  {frame &&
                    frame.jobId === state?.id &&
                    active(state) &&
                    state.state !== 'cancelling' && (
                      <>
                        <p className="social-muted">
                          {holding
                            ? '若雪球在下方显示安全验证，请手动完成。窗口在采集成功后关闭，最长保留 20 分钟。'
                            : '使用手机扫码并确认。可点击画面中的官方入口，或用上下滚动查看其余内容。'}
                        </p>
                        <button
                          type="button"
                          className="social-browser-screen"
                          disabled={!interactive}
                          aria-label={`操作${label(platform)}官方登录画面`}
                          onClick={(event) => {
                            const rect = event.currentTarget
                              .querySelector('img')
                              ?.getBoundingClientRect()
                            if (!rect?.width || !rect.height || event.detail === 0) return
                            const x = Math.floor(((event.clientX - rect.left) * 1100) / rect.width)
                            const y = Math.floor(((event.clientY - rect.top) * 800) / rect.height)
                            if (x >= 0 && x < 1100 && y >= 0 && y < 800) {
                              void run(platform, 'click', { x, y })
                            }
                          }}
                        >
                          <img
                            src={frame.url}
                            alt={`${label(platform)}官方登录画面`}
                            draggable={false}
                          />
                        </button>
                        <div className="social-actions social-browser-scroll">
                          {holding && !state.challenge_visible && (
                            <button
                              type="button"
                              className="button"
                              disabled={!interactive}
                              onClick={() => void run(platform, 'check')}
                            >
                              验证完成，检查登录状态
                            </button>
                          )}
                          <button
                            type="button"
                            className="button"
                            disabled={!interactive}
                            onClick={() => void run(platform, 'scroll_up')}
                          >
                            向上滚动
                          </button>
                          <button
                            type="button"
                            className="button"
                            disabled={!interactive}
                            onClick={() => void run(platform, 'scroll_down')}
                          >
                            向下滚动
                          </button>
                        </div>
                      </>
                    )}
                </article>
              )
            })}
          </div>
        </>
      )}
    </div>
  )
}

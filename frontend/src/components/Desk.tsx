import { createContext, useContext, useState, useEffect, type ReactNode } from 'react'
import { useLocation, Link } from 'react-router-dom'
import { Star, ArrowUp } from 'lucide-react'
import { destinations } from '../lib/directory'
import { navigationModules } from '../lib/modules'
import { useAuth } from './AccountAccess'

type Preferences = {
  pins: string[]
  onlyPinned: boolean
  rankings: boolean
  brief: boolean
  compact: boolean
  mask: boolean
  recent: boolean
}
const defaults: Preferences = {
  pins: [],
  onlyPinned: false,
  rankings: true,
  brief: false,
  compact: false,
  mask: false,
  recent: true,
}
const routes = [...destinations, ...navigationModules]
const names = new Map(routes.map((r) => [r.path, r.name]))
export function parseDesk(value: string | null): Preferences {
  try {
    const v = JSON.parse(value ?? '{}')
    const pins = Array.isArray(v.pins)
      ? v.pins.filter((p: unknown): p is string => typeof p === 'string' && names.has(p))
      : []
    return {
      pins: [...new Set<string>(pins)],
      onlyPinned: v.onlyPinned === true,
      rankings: v.rankings !== false,
      brief: v.brief === true,
      compact: v.compact === true,
      mask: v.mask === true,
      recent: v.recent !== false,
    }
  } catch {
    return defaults
  }
}
function read(key: string) {
  try {
    return parseDesk(localStorage.getItem(key))
  } catch {
    return defaults
  }
}
type Desk = {
  prefs: Preferences
  recent: string[]
  save: (p: Partial<Preferences>) => void
  toggle: (p: string) => void
  forget: () => void
}
const Context = createContext<Desk>({
  prefs: defaults,
  recent: [],
  save: () => {},
  toggle: () => {},
  forget: () => {},
})
export const useDesk = () => useContext(Context)
export function DeskProvider({ children }: { children: ReactNode }) {
  const id = useAuth().session?.user?.id
  const key = 'showallopts.desk.v1.' + id
  const [prefs, setPrefs] = useState(() => read(key))
  const [recent, setRecent] = useState<string[]>([])
  const { pathname, search } = useLocation()
  useEffect(() => {
    if (!prefs.recent) {
      setRecent([])
      return
    }
    // Only canonical, non-personal research routes, never arbitrary query strings.
    const dest = destinations.find((d) => d.path === pathname + search)?.path ?? pathname
    if (names.has(dest)) setRecent((old) => [dest, ...old.filter((p) => p !== dest)].slice(0, 5))
  }, [pathname, search, prefs.recent])
  function save(p: Partial<Preferences>) {
    const next = { ...prefs, ...p }
    setPrefs(next)
    try {
      localStorage.setItem(key, JSON.stringify(next))
    } catch {
      /* storage may be disabled */
    }
  }
  function toggle(path: string) {
    if (names.has(path))
      save({
        pins: prefs.pins.includes(path)
          ? prefs.pins.filter((p) => p !== path)
          : [...prefs.pins, path],
      })
  }
  return (
    <Context.Provider value={{ prefs, save, toggle, recent, forget: () => setRecent([]) }}>
      {children}
    </Context.Provider>
  )
}
export function DeskShortcuts() {
  const { prefs, recent, save, forget, toggle } = useDesk()
  return (
    <section className="desk-tools" aria-label="我的首页">
      <div className="shortcut-row">
        <strong>我的常用</strong>
        {prefs.pins.length === 0 && <span>在搜索中点星标，固定常用指标</span>}
        {prefs.pins.map((p, i) => (
          <div key={p}>
            <Link to={p}>{names.get(p)}</Link>
            {i > 0 && (
              <button
                aria-label={'置顶' + names.get(p)}
                onClick={() => save({ pins: [p, ...prefs.pins.filter((x) => x !== p)] })}
              >
                <ArrowUp size={15} />
              </button>
            )}
            <button aria-label={'取消收藏' + names.get(p)} onClick={() => toggle(p)}>
              <Star size={15} fill="currentColor" />
            </button>
          </div>
        ))}
        <details className="desk-config">
          <summary>首页设置</summary>
          <label>
            <input
              type="checkbox"
              checked={prefs.brief}
              onChange={(e) => save({ brief: e.target.checked })}
            />{' '}
            显示每日研究摘要
          </label>
          <label>
            <input
              type="checkbox"
              checked={prefs.recent}
              onChange={(e) => save({ recent: e.target.checked })}
            />{' '}
            显示本次登录最近访问
          </label>
          <small>偏好保存在本机，最近访问在退出后清空。</small>
        </details>
      </div>
      {prefs.recent && recent.length > 0 && (
        <div className="shortcut-row">
          <strong>最近访问</strong>
          {recent.map((p) => (
            <Link key={p} to={p}>
              {names.get(p)}
            </Link>
          ))}
          <button onClick={forget}>清空记录</button>
        </div>
      )}
    </section>
  )
}

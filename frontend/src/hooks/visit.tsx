import { createContext, useContext, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useNavigationType } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'

type Visit = {
  values: Map<string, string>
  y: number
  href?: string
  control?: string
  offset?: number
  left?: number
}
const Visits = createContext<Map<string, Visit> | null>(null)
function visit(map: Map<string, Visit>, key: string) {
  let record = map.get(key)
  if (!record) {
    record = { values: new Map(), y: 0 }
    map.set(key, record)
    if (map.size > 40) map.delete(map.keys().next().value!)
  }
  return record
}
// In-memory only. The authenticated layout unmounts on logout.
export function VisitProvider({ children }: { children: ReactNode }) {
  const [map] = useState(() => new Map<string, Visit>())
  const { key, pathname } = useLocation()
  const previous = useRef('')
  const type = useNavigationType()
  useLayoutEffect(() => {
    const old = history.scrollRestoration
    history.scrollRestoration = 'manual'
    return () => {
      history.scrollRestoration = old
    }
  }, [])
  useLayoutEffect(() => {
    const record = visit(map, key)
    const from = previous.current
    previous.current = pathname
    let observer: MutationObserver | undefined
    function stop() {
      observer?.disconnect()
    }
    function restore() {
      const el = record.control
        ? [...document.querySelectorAll<HTMLElement>('main [data-visit]')].find(
            (x) => x.dataset.visit === record.control,
          )
        : record.href
          ? [...document.querySelectorAll<HTMLAnchorElement>('main a[href]')].find(
              (a) => a.href === record.href,
            )
          : null
      if ((record.href || record.control) && !el) return
      const details = el?.closest('details')
      if (details) details.open = true
      if (!el && document.documentElement.scrollHeight < record.y + innerHeight) return
      stop()
      const box = el?.closest('.rs-scroll,.ownership-social-results,.scrollable-table-region')
      if (box) {
        box.scrollTop = record.offset ?? 0
        box.scrollLeft = record.left ?? 0
      }
      window.scrollTo(0, record.y)
      el?.focus({ preventScroll: true })
    }
    if (type === 'POP' && (record.href || record.control || record.y)) {
      observer = new MutationObserver(restore)
      observer.observe(document.body, { childList: true, subtree: true })
      restore()
    } else if (from !== pathname) window.scrollTo(0, 0)
    const timer = setTimeout(stop, 5000)
    function save(e: MouseEvent) {
      if (!(e.target instanceof Element) || e.ctrlKey || e.metaKey || e.shiftKey) return
      const el = e.target.closest<HTMLElement>('a[href],[data-visit]')
      if (!el) return
      const box = el.closest('.rs-scroll,.ownership-social-results,.scrollable-table-region')
      record.y = scrollY
      record.href = el instanceof HTMLAnchorElement && el.closest('main') ? el.href : undefined
      record.control = el.dataset.visit
      record.offset = box?.scrollTop
      record.left = box?.scrollLeft
    }
    document.addEventListener('click', save, true)
    window.addEventListener('wheel', stop)
    window.addEventListener('touchstart', stop)
    return () => {
      stop()
      clearTimeout(timer)
      document.removeEventListener('click', save, true)
      window.removeEventListener('wheel', stop)
      window.removeEventListener('touchstart', stop)
    }
  }, [key, map, type, pathname])
  return <Visits.Provider value={map}>{children}</Visits.Provider>
}
export function useVisitFilter(name: string, initial = '') {
  const map = useContext(Visits)
  const { key } = useLocation()
  const [current, set] = useState(() => ({
    key,
    value: map?.get(key)?.values.get(name) ?? initial,
  }))
  const value = current.key === key ? current.value : (map?.get(key)?.values.get(name) ?? initial)
  return [
    value,
    (value: string) => {
      if (map) visit(map, key).values.set(name, value)
      set({ key, value })
    },
  ] as const
}
export function ReturnLink({ fallback, label }: { fallback: string; label: string }) {
  const { state } = useLocation()
  const navigate = useNavigate()
  const from = state?.from
  const board = from === '/research' || from?.startsWith?.('/research?')
  const back = board || from === fallback || from?.startsWith?.(fallback + '?')
  return (
    <Link
      to={back ? from : fallback}
      className="back-link"
      onClick={(e) => {
        if (
          back &&
          history.state?.idx > 0 &&
          !e.metaKey &&
          !e.ctrlKey &&
          !e.shiftKey &&
          !e.altKey &&
          e.button === 0
        ) {
          e.preventDefault()
          navigate(-1)
        }
      }}
    >
      <ArrowLeft size={15} />
      {board ? '返回研究看板' : label}
    </Link>
  )
}

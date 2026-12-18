import { useEffect, useRef, useState } from 'react'
import { Search, Star, X, LayoutGrid, UserRound, House, ChartNoAxesCombined } from 'lucide-react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { searchDirectory } from '../lib/directory'
import { groupForPath, navigationModules } from '../lib/modules'
import { useDesk } from './Desk'
import { useAuth } from './AccountAccess'

export function Finder() {
  const { prefs, toggle } = useDesk()
  const admin = useAuth().session?.user?.role === 'admin'
  const dialog = useRef<HTMLDialogElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const [shown, setShown] = useState(false)
  const [query, setQuery] = useState('')
  const { pathname, key } = useLocation()
  const go = useNavigate()
  const results = searchDirectory(query)
  function open() {
    if (!dialog.current || dialog.current.open) return
    setQuery('')
    setShown(true)
    dialog.current.showModal()
    input.current?.focus()
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (
        (e.metaKey || e.ctrlKey) &&
        e.key.toLowerCase() === 'k' &&
        !document.querySelector('dialog[open]')
      ) {
        e.preventDefault()
        open()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
  useEffect(() => {
    dialog.current?.close()
  }, [key])
  return (
    <>
      <button
        className="finder-trigger"
        aria-label="全局搜索"
        aria-keyshortcuts="Control+K Meta+K"
        onClick={open}
      >
        <Search size={17} />
        <span>搜索</span>
        <kbd>⌘ / Ctrl K</kbd>
      </button>
      <nav className="mobile-rail" aria-label="主导航">
        <NavLink end to="/" aria-label="总览">
          <House />
          首页
        </NavLink>
        <NavLink to="/research">
          <ChartNoAxesCombined />
          看板
        </NavLink>
        <button
          onClick={open}
          aria-haspopup="dialog"
          className={
            ![
              '/',
              '/account',
              '/research',
              '/manage',
              '/system-configuration',
              '/personal-holdings',
            ].includes(pathname)
              ? 'active'
              : ''
          }
        >
          <LayoutGrid />
          研究
        </button>
        <NavLink
          to="/account"
          className={({ isActive }) =>
            isActive ||
            ['/manage', '/personal-holdings', '/system-configuration'].includes(pathname)
              ? 'active'
              : ''
          }
        >
          <UserRound />
          我的
        </NavLink>
      </nav>
      <dialog
        className="finder-box"
        ref={dialog}
        onClose={() => setShown(false)}
        aria-label="研究目录"
        onClick={(e) => {
          if (e.target instanceof Element && e.target.closest('a')) dialog.current?.close()
        }}
      >
        <div className="finder-line">
          <Search size={19} />
          <input
            ref={input}
            value={query}
            placeholder="搜索指标、品种或模块"
            aria-label="查找研究页面"
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.nativeEvent.isComposing && results[0]) {
                go(results[0].path)
                dialog.current?.close()
              }
            }}
          />
          <button aria-label="关闭搜索" onClick={() => dialog.current?.close()}>
            <X size={20} />
          </button>
        </div>
        {shown && !query && (
          <nav aria-label="模块目录" className="finder-categories">
            {navigationModules.map((m) => (
              <Link
                key={m.id}
                to={m.path}
                aria-current={
                  pathname === m.path || groupForPath(pathname)?.ids[0] === m.id
                    ? 'page'
                    : undefined
                }
              >
                {m.name}
              </Link>
            ))}
            {admin && (
              <>
                <Link to="/personal-holdings">个人持仓</Link>
                <Link to="/manage">管理中心</Link>
                <Link to="/system-configuration">系统配置</Link>
              </>
            )}
          </nav>
        )}
        <div className="finder-list">
          {results.length === 0 && <p role="status">未找到该模块，请尝试指标名称或缩写。</p>}
          {shown &&
            results.map((d) => (
              <div key={d.path}>
                <Link to={d.path}>
                  {d.name}
                  <small>{d.group}</small>
                </Link>
                <button
                  aria-label={'收藏' + d.name}
                  aria-pressed={prefs.pins.includes(d.path)}
                  onClick={() => toggle(d.path)}
                >
                  <Star size={17} fill={prefs.pins.includes(d.path) ? 'currentColor' : 'none'} />
                </button>
              </div>
            ))}
        </div>
      </dialog>
    </>
  )
}

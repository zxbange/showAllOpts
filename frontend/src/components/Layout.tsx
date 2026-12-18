import { VisitProvider } from '../hooks/visit'
import { DeskProvider, useDesk } from './Desk'
import { Finder } from './Finder'
import { lazy, Suspense, useLayoutEffect, useRef } from 'react'
import {
  ChartNoAxesCombined,
  ChevronRight,
  House,
  Layers3,
  PanelLeft,
  PanelsTopLeft,
  Settings,
} from 'lucide-react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { PageHeaderActionsProvider } from './PageHeaderActions'
import { CollectionOutcomesProvider, CollectionOutcomeLight } from './CollectionOutcome'

import { useAuth } from './AccountAccess'
import { accountRequest } from '../api/http'
import { individualModules, researchModules, navigationModules, groupForPath } from '../lib/modules'

const PageCollectionHistory = lazy(() =>
  import('./CollectionHistory').then((m) => ({ default: m.PageCollectionHistory })),
)
const CacheControl = lazy(() => import('./CacheControl').then((m) => ({ default: m.CacheControl })))
export function Layout() {
  const { pathname } = useLocation()
  return (
    <CollectionOutcomesProvider enabled={pathname !== '/'}>
      <VisitProvider>
        <DeskProvider>
          <LayoutContent />
        </DeskProvider>
      </VisitProvider>
    </CollectionOutcomesProvider>
  )
}

function LayoutContent() {
  const { session, signedOut } = useAuth()
  const location = useLocation()
  const navigation = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const nav = navigation.current
    const active = nav?.querySelector<HTMLElement>('[aria-current="page"]')
    if (nav && active && nav.scrollWidth > nav.clientWidth) {
      nav.scrollLeft +=
        active.getBoundingClientRect().left -
        nav.getBoundingClientRect().left -
        (nav.clientWidth - active.clientWidth) / 2
    }
  }, [location.pathname])
  const group = groupForPath(location.pathname)
  const { prefs, save } = useDesk()
  const title =
    individualModules.find((m) => m.path === location.pathname)?.name ??
    (
      {
        '/': '总览',
        '/research': '研究看板',
        '/account': session?.user?.role === 'admin' ? '用户管理' : '我的账号',
        '/manage': '管理中心',
        '/personal-holdings': '个人持仓',
        '/system-configuration': '系统配置',
        '/stock': '个股研究',
      } as Record<string, string>
    )[location.pathname] ??
    group?.name ??
    '研究工作台'
  useLayoutEffect(() => {
    document.title = title + ' · 发奋墙'
  }, [title])
  const isHome = location.pathname === '/'
  return (
    <div className={'app-shell' + (prefs.compact ? ' compact-desk' : '')}>
      <a className="skip-link" href="#main-content">
        跳到主要内容
      </a>
      <aside className="sidebar">
        <Link className="brand" to="/" aria-label="发奋墙 首页">
          <span className="brand-mark">
            <ChartNoAxesCombined size={22} strokeWidth={2.4} />
          </span>
          <span className="brand-title">发奋墙</span>
        </Link>
        <NavLink
          className="board-link"
          to="/research?tab=summary"
          title="研究看板"
          aria-label="打开研究看板"
        >
          <PanelsTopLeft size={18} />
          <span>研究看板</span>
        </NavLink>
        <nav ref={navigation} className="main-nav" aria-label="主导航">
          <NavLink to="/" end aria-label="总览" title="总览">
            <House size={18} />
            <span>总览</span>
            <span className="nav-key">01</span>
          </NavLink>
          {navigationModules.map((module, index) => {
            const Icon = module.icon
            return (
              <Link
                key={module.id}
                to={module.path}
                aria-label={module.name}
                title={module.name}
                className={
                  location.pathname.startsWith(module.path) || group?.ids[0] === module.id
                    ? 'active'
                    : ''
                }
                aria-current={
                  location.pathname.startsWith(module.path) || group?.ids[0] === module.id
                    ? 'page'
                    : undefined
                }
              >
                <Icon size={18} />
                <span>{module.name}</span>
                <span className="nav-key">{String(index + 2).padStart(2, '0')}</span>
              </Link>
            )
          })}
          {session?.user?.role === 'admin' && (
            <NavLink to="/personal-holdings" aria-label="个人持仓" title="个人持仓">
              <Layers3 size={18} />
              <span>
                个人持仓
                <CollectionOutcomeLight moduleKey="personal-holdings" />
              </span>
              <span className="nav-key">私</span>
            </NavLink>
          )}
          {session?.user?.role === 'admin' && (
            <NavLink to="/system-configuration" aria-label="系统配置">
              <Layers3 size={18} />
              <span>系统配置</span>
            </NavLink>
          )}
        </nav>
        {session?.user?.role === 'admin' && (
          <NavLink className="board-link admin-link" to="/manage" title="管理中心">
            <Settings size={18} />
            <span>管理中心</span>
          </NavLink>
        )}
        <button
          className="collapse-nav"
          aria-label="折叠侧栏"
          aria-pressed={prefs.compact}
          onClick={() => save({ compact: !prefs.compact })}
        >
          <PanelLeft size={18} />
          <span>收起侧栏</span>
        </button>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <div className="breadcrumb">
            <Layers3 size={16} />
            <Link to="/">研究工作台</Link>
            <ChevronRight size={13} />
            <span>
              {['/account', '/manage', '/stock'].includes(location.pathname)
                ? title
                : isHome
                  ? '总览'
                  : location.pathname === '/research'
                    ? '研究看板'
                    : location.pathname === '/personal-holdings'
                      ? '个人持仓'
                      : location.pathname === '/system-configuration'
                        ? '系统配置'
                        : (group?.name ??
                          researchModules.find((module) =>
                            location.pathname.startsWith(module.path),
                          )?.name ??
                          '研究模块')}
              {location.pathname.includes('/industries/') || location.pathname.includes('/funds/')
                ? ' / 趋势详情'
                : group && title !== group.name
                  ? ' / ' + title
                  : ''}
            </span>
          </div>
          <div className="topbar-right">
            <Finder />
            {session?.user?.role === 'admin' && (
              <Suspense fallback={null}>
                <CacheControl />
              </Suspense>
            )}
            <div className="account-menu">
              <span className="account-name">{session?.user?.username}</span>
              <Link to="/account">{session?.user?.role === 'admin' ? '用户管理' : '我的账号'}</Link>
              <button
                className="button button-quiet"
                onClick={async () => {
                  try {
                    await accountRequest('/logout', {})
                    signedOut()
                  } catch {
                    window.alert('退出失败，请重试')
                  }
                }}
              >
                退出
              </button>
            </div>
          </div>
        </header>
        <main id="main-content" className="main-content">
          <PageHeaderActionsProvider key={location.pathname}>
            <Outlet />
            {!isHome && !(prefs.mask && location.pathname === '/personal-holdings') && (
              <Suspense fallback={null}>
                <PageCollectionHistory admin={session?.user?.role === 'admin'} />
              </Suspense>
            )}
          </PageHeaderActionsProvider>
        </main>
      </div>
    </div>
  )
}

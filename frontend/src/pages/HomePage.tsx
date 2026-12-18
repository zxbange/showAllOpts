import { lazy, Suspense } from 'react'
import { useDesk, DeskShortcuts } from '../components/Desk'
import { useVisitFilter } from '../hooks/visit'
import { ArrowUpRight, Search, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import { searchDirectory } from '../lib/directory'
import { navigationModules as researchModules } from '../lib/modules'
import '../styles/page-header.css'
import '../styles/overview.css'

const Summary = lazy(() => import('./ResearchPage').then((m) => ({ default: m.Summary })))
export function HomePage() {
  const { prefs } = useDesk()
  const [search, setSearch] = useVisitFilter('directory')
  const [category, setCategory] = useVisitFilter('category', '全部模块')
  const categories = ['全部模块', ...new Set(researchModules.map((module) => module.category))]
  const matches = search.trim() ? searchDirectory(search) : []
  const visible = researchModules.filter(
    (module) =>
      (category === '全部模块' || module.category === category) &&
      (matches.some((m) => m.group === module.name) ||
        [module.name, module.description, ...module.tags, ...(module.searchTerms ?? [])]
          .join(' ')
          .toLowerCase()
          .includes(search.trim().toLowerCase())),
  )
  return (
    <div className="overview-page page-enter">
      <section
        className="research-directory"
        id="research-modules"
        aria-labelledby="directory-title"
      >
        <header className="page-header">
          <div className="page-heading">
            <div>
              <h1 id="directory-title">
                全部研究模块
                <span>{researchModules.length.toString().padStart(2, '0')}</span>
              </h1>
            </div>
            <Link className="button button-primary" to="/research">
              研究看板 <ArrowUpRight size={15} />
            </Link>
            <label className="directory-search">
              <Search size={17} />
              <input
                aria-label="搜索研究模块"
                placeholder="搜索模块、指标或关键词"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              {search && (
                <button aria-label="清空模块搜索" onClick={() => setSearch('')}>
                  <X size={15} />
                </button>
              )}
            </label>
          </div>
        </header>
        <DeskShortcuts />
        {prefs.brief && !search && (
          <Suspense fallback={<p role="status">正在加载研究摘要…</p>}>
            <Summary brief />
          </Suspense>
        )}
        <div className="directory-tools">
          <div className="directory-filters" aria-label="模块分类">
            {categories.map((item) => (
              <button
                key={item}
                className={category === item ? 'active' : ''}
                aria-pressed={category === item}
                onClick={() => setCategory(item)}
              >
                {item}
                <span>
                  {item === '全部模块'
                    ? researchModules.length
                    : researchModules.filter((module) => module.category === item).length}
                </span>
              </button>
            ))}
          </div>
          <span className="directory-count" role="status">
            找到 {visible.length} 个模块
          </span>
        </div>
        {matches.some((m) => visible.some((g) => g.name === m.group)) && (
          <nav className="direct-results" aria-label="直达研究页面">
            {matches
              .filter((m) => visible.some((g) => g.name === m.group))
              .map((m) => (
                <Link key={m.path} to={m.path}>
                  <strong>{m.name}</strong>
                  <small>{m.group} ↗</small>
                </Link>
              ))}
          </nav>
        )}
        <div className="research-grid">
          {visible.map((module) => {
            const Icon = module.icon
            return (
              <Link
                key={module.id}
                to={
                  matches.length === 1 && matches[0].group === module.name
                    ? matches[0].path
                    : module.path
                }
                className={`research-card tone-${module.tone}`}
                aria-label={`进入${module.name}`}
              >
                <div className="research-card-top">
                  <span className="research-icon">
                    <Icon size={24} strokeWidth={1.7} />
                  </span>
                  <span className="research-category">{module.category}</span>
                  <ArrowUpRight className="research-arrow" size={21} />
                </div>

                <h3>{module.name}</h3>
                <p>{module.description}</p>
                <div className="research-tags">
                  {module.tags.map((tag) => (
                    <span key={tag}>{tag}</span>
                  ))}
                </div>
              </Link>
            )
          })}
        </div>
        {!visible.length && (
          <div className="directory-empty">
            <Search size={28} />
            <h3>没有找到匹配的模块</h3>
            <p>更换关键词或重置筛选。</p>
            <button
              className="button button-quiet"
              onClick={() => {
                setSearch('')
                setCategory('全部模块')
              }}
            >
              查看全部模块
            </button>
          </div>
        )}
      </section>
    </div>
  )
}

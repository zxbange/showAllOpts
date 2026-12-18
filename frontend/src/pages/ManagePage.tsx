import { Link } from 'react-router-dom'
import { useAuth } from '../components/AccountAccess'
import { useContext } from 'react'
import { CollectionOutcomeContext } from '../components/CollectionOutcome'
export function ManagePage() {
  const { session } = useAuth()
  const { data, unavailable } = useContext(CollectionOutcomeContext)
  if (session?.user?.role !== 'admin') return <h1>仅管理员可访问</h1>
  const tasks = Object.values(data.items)
  return (
    <div className="manage-page">
      <h1>管理中心</h1>
      <p role="status">
        {unavailable
          ? '暂时无法检查采集结果'
          : tasks.length
            ? '采集中 ' +
              tasks.filter((t) => t.running).length +
              ' 项 · 最近失败或部分完成 ' +
              tasks.filter((t) => ['failed', 'partial'].includes(t.outcome)).length +
              ' 项'
            : '等待任务状态'}
      </p>
      <div className="tool-grid">
        {[
          ['/research?tab=audit', '数据健康', '快照日期、交易日缺口与最近任务'],
          ['/research?tab=alerts', '指标预警', '全站阈值与通知渠道'],
          ['/system-configuration', '系统配置', '采集计划、数据源和通知设置'],
          ['/account', '成员管理', '创建、停用账号与重置密码'],
          ['/social-monitor?view=settings', '平台登录', '处理监控授权与平台验证'],
        ].map(([path, label, note]) => (
          <Link key={path} to={path}>
            <strong>{label} ↗</strong>
            <span>{note}</span>
          </Link>
        ))}
        <button
          onClick={() =>
            document
              .querySelector<HTMLButtonElement>('.topbar [aria-label="数据同步状态"]')
              ?.click()
          }
        >
          <strong>同步管理</strong>
          <span>检查快照、同步范围及运行状态</span>
        </button>
      </div>
      <p>重新读取只获取已发布数据。各研究页的“更新数据”会发起采集，同步管理会更新本地快照。</p>
    </div>
  )
}

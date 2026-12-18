import { Link, useSearchParams } from 'react-router-dom'
export function SameDay<T extends { date: string }>({
  points,
  latest,
  to,
  label,
  render,
}: {
  points: T[]
  latest: string
  to: string
  label: string
  render: (row: T) => string
}) {
  const [params, set] = useSearchParams()
  const day = params.get('day') ?? ''
  const requested = /^\d{4}-\d{2}-\d{2}$/.test(day)
  const found = requested ? points.find((r) => r.date === day) : null
  return (
    <div className="same-day">
      {requested && (
        <>
          <span role="status">
            {day} · {found ? render(found) : '当前区间无该日记录'}。下方为最新读数。
          </span>
          <button
            type="button"
            className="button button-quiet"
            onClick={() => {
              const next = new URLSearchParams(params)
              next.delete('day')
              set(next, { replace: true })
            }}
          >
            取消日期对照
          </button>
        </>
      )}
      <span>最新 {latest}</span>
      <Link className="study-link" to={to + '?day=' + (requested ? day : latest)}>
        同日查看{label} →
      </Link>
    </div>
  )
}

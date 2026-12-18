import { Link, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'

export function StockLink({
  code,
  exchange,
  children,
}: {
  code: string
  exchange?: string
  children: ReactNode
}) {
  const location = useLocation()
  const market = ({ SH: 'XSHG', SZ: 'XSHE', BJ: 'XBSE' } as Record<string, string>)[exchange ?? '']
  const symbol = market && /^\d{6}$/.test(code) ? code + '.' + market : code
  return /^\d{6}(\.(XSHE|XSHG|XBSE))?$/.test(symbol) ? (
    <Link
      className="study-link"
      to={'/institution-ownership?tab=stock&code=' + encodeURIComponent(symbol)}
      state={{ from: location.pathname + location.search }}
    >
      {children}
    </Link>
  ) : (
    <>{children}</>
  )
}
export function ChangesLink({ group }: { group: string | number }) {
  return (
    <Link className="study-link" to={'/research?tab=selection&group=' + group}>
      名单变化 →
    </Link>
  )
}

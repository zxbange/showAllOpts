import { Link } from 'react-router-dom'
import { api } from '../api/research'
import { useResource } from '../hooks/useResource'
type Calendar = {
  remaining: number | null
  unknown_from: string | null
  warning: number | null
  years: number[]
}
const calendar = (signal: AbortSignal) => api<Calendar>('calendar', signal)
export function CalendarNotice() {
  const { data, error } = useResource(calendar)
  if (!data?.years) return error ? <p role="status">无法读取交易日历覆盖范围</p> : null
  return (
    <p className={data.warning == null ? '' : 'system-settings-error'}>
      交易日历覆盖 {data.years.join('、')} 年。
      {data.warning != null &&
        (data.warning === 0
          ? '今天的交易日历尚未核验，相关自动任务已暂停。'
          : `距未覆盖日期 ${data.unknown_from} 还有 ${data.remaining} 天，请核验交易所公告。`)}{' '}
      <Link to="/research?tab=alerts">配置到期提醒</Link>
    </p>
  )
}

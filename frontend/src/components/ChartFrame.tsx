import { useEffect, useRef, useState, type ReactNode } from 'react'
import { getInstanceByDom } from 'echarts/core'
import '../styles/chartFrame.css'

export function ChartFrame({ children, title }: { children: ReactNode; title: string }) {
  const frame = useRef<HTMLDivElement>(null)
  const [full, setFull] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    function sync() {
      setFull(document.fullscreenElement === frame.current)
    }
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  async function expand() {
    setError('')
    try {
      if (full) await document.exitFullscreen()
      else await frame.current?.requestFullscreen()
    } catch {
      setError('当前浏览器无法切换全屏。')
    }
  }
  function save() {
    setError('')
    try {
      const target = frame.current?.querySelector<HTMLElement>('[role="img"]')
      const chart = target && getInstanceByDom(target)
      if (!chart || chart.isDisposed()) throw new Error()
      const link = document.createElement('a')
      link.href = chart.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#fff' })
      link.download = title.replace(/[^\p{L}\d.-]+/gu, '-') + '.png'
      link.click()
    } catch {
      setError('图表暂时无法导出，请稍后重试。')
    }
  }
  return (
    <div className="chart-frame" ref={frame}>
      {full && <strong>{title}</strong>}
      {children}
      <div className="chart-tools">
        {error && <span role="status">{error}</span>}
        {typeof document !== 'undefined' && document.fullscreenEnabled && (
          <button
            type="button"
            onClick={expand}
            aria-label={(full ? '退出全屏' : '全屏查看') + title}
          >
            {full ? '退出全屏' : '全屏'}
          </button>
        )}
        <button type="button" aria-label={'导出' + title + '图片'} onClick={save}>
          导出 PNG
        </button>
      </div>
    </div>
  )
}

export function NearViewport({ children }: { children: ReactNode }) {
  const host = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(() => typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    if (visible || !host.current) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) setVisible(true)
      },
      { rootMargin: '360px' },
    )
    observer.observe(host.current)
    return () => observer.disconnect()
  }, [visible])
  return (
    <div ref={host}>
      {visible ? children : <div className="trend-chart skeleton" aria-hidden="true" />}
    </div>
  )
}

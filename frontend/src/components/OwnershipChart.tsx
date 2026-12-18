import { ChartFrame } from './ChartFrame'
import { createChartInstance } from '../lib/chartLifecycle'
import { useEffect, useRef } from 'react'
import { use as registerChartComponents } from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AriaComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { chartColors } from '../lib/chartTheme'
registerChartComponents([
  BarChart,
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AriaComponent,
  CanvasRenderer,
])

export function OwnershipChart({
  dates,
  values,
  counts,
  title,
  metric,
}: {
  dates: string[]
  values: (number | null)[]
  counts?: (number | null)[]
  title: string
  metric: 'holders' | 'shares' | 'market_value'
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!ref.current) return
    const mounted = createChartInstance(ref.current)
    const chart = mounted.chart
    const holders = metric === 'holders'
    const unit = holders ? '户' : metric === 'shares' ? '万股' : '亿元'
    const valueName = holders ? 'A股股东户数' : metric === 'shares' ? '披露持股数' : '披露市值'
    const formatValue = (value: unknown, valueUnit: string) =>
      value == null
        ? '未披露'
        : `${Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 3 })} ${valueUnit}`
    chart.setOption({
      textStyle: { color: chartColors.text, fontSize: 13 },
      animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      aria: { enabled: true, description: title },
      color: ['#c94835', '#31867a'],
      tooltip: {
        trigger: 'axis',
        renderMode: 'richText',
        confine: true,
        valueFormatter: (v: unknown) =>
          v == null ? '未披露' : Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 3 }),
      },
      legend: { top: 0, type: 'scroll', textStyle: { color: chartColors.muted, fontSize: 12 } },
      grid: { left: 20, right: 25, top: 55, bottom: 65, containLabel: true },
      xAxis: {
        type: 'category',
        data: dates,
        axisLabel: { color: chartColors.muted, hideOverlap: true },
      },
      yAxis: [
        {
          type: 'value',
          name: `${valueName}（${unit}）`,
          scale: holders,
          axisLabel: { color: chartColors.muted },
          nameTextStyle: { color: chartColors.muted },
        },
        ...(counts
          ? [
              {
                type: 'value',
                name: '产品/账户数',
                minInterval: 1,
                axisLabel: { color: chartColors.muted },
                nameTextStyle: { color: chartColors.muted },
              },
            ]
          : []),
      ],
      dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 8 }],
      series: [
        {
          name: valueName,
          type: holders ? 'line' : 'bar',
          data: values,
          tooltip: { valueFormatter: (value: unknown) => formatValue(value, unit) },
          connectNulls: false,
          barMaxWidth: 28,
          itemStyle: { borderRadius: [4, 4, 0, 0] },
        },
        ...(counts
          ? [
              {
                name: '产品 / 账户数',
                type: 'line',
                yAxisIndex: 1,
                data: counts,
                tooltip: { valueFormatter: (value: unknown) => formatValue(value, '个') },
                connectNulls: false,
              },
            ]
          : []),
      ],
    })
    mounted.observe()
    return () => mounted.dispose()
  }, [dates, values, counts, title, metric])
  return (
    <ChartFrame title={title}>
      <div ref={ref} className="ownership-chart" role="img" aria-label={title} />
    </ChartFrame>
  )
}

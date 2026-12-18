import { ChartFrame } from './ChartFrame'
import { useEChart } from '../hooks/useEChart'
import { useEffect } from 'react'
import { use as registerChartComponents } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  DataZoomComponent,
  LegendComponent,
  AriaComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { chartColors } from '../lib/chartTheme'
import { chartSeries, marketValueSeries, showETFSymbols } from '../lib/etf'
import type { ETFHistory } from '../types/etf'

registerChartComponents([
  LineChart,
  GridComponent,
  TooltipComponent,
  DataZoomComponent,
  LegendComponent,
  AriaComponent,
  CanvasRenderer,
])

export function ETFChart({
  data,
  marketValue,
  selected,
  peer,
}: {
  data: ETFHistory
  marketValue: boolean
  selected: string | null
  peer?: string
}) {
  const { element, chart } = useEChart()
  useEffect(() => {
    const { dates, series } = marketValue
      ? marketValueSeries(data)
      : chartSeries(data, false, selected, peer)
    chart.current?.setOption(
      {
        animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
        animationDuration: 650,
        aria: { enabled: true, description: marketValue ? 'ETF合计流通市值曲线' : 'ETF总份额曲线' },
        grid: { left: 16, right: 24, top: 70, bottom: 80, containLabel: true },
        legend: {
          type: 'scroll',
          top: 4,
          selectedMode: false,
          textStyle: { color: chartColors.muted },
          pageTextStyle: { color: chartColors.muted },
        },
        tooltip: {
          trigger: 'axis',
          renderMode: 'richText',
          backgroundColor: chartColors.background,
          borderColor: chartColors.border,
          textStyle: { color: chartColors.text },
          valueFormatter: (value: unknown) =>
            value == null
              ? '暂无记录'
              : Number(value).toFixed(2) + (marketValue ? ' 亿元' : ' 亿份'),
        },
        xAxis: {
          type: 'category',
          data: dates,
          boundaryGap: false,
          axisLine: { lineStyle: { color: chartColors.border } },
          axisLabel: { color: chartColors.muted, hideOverlap: true },
          axisTick: { show: false },
        },
        yAxis: {
          type: 'value',
          name: marketValue ? '合计流通市值（亿元）' : '总份额（亿份）',
          nameTextStyle: { color: chartColors.muted },
          axisLabel: { color: chartColors.muted },
          splitLine: { lineStyle: { color: chartColors.grid } },
        },
        dataZoom: [
          { type: 'inside', zoomOnMouseWheel: 'ctrl' },
          {
            type: 'slider',
            bottom: 12,
            height: 24,
            borderColor: chartColors.border,
            backgroundColor: chartColors.surface,
            fillerColor: chartColors.coralFill,
            textStyle: { color: chartColors.muted },
            handleStyle: { color: chartColors.coral },
            dataBackground: {
              lineStyle: { color: chartColors.muted },
              areaStyle: { color: chartColors.surface },
            },
          },
        ],
        series: series.map((item, i) => ({
          name: item.name,
          type: 'line',
          data: item.values,
          connectNulls: false,
          smooth: false,
          // Sparse verified history can contain a single point across a long date axis.
          showSymbol: showETFSymbols(item.values),
          symbolSize: 5,
          lineStyle: { width: 2.5, type: peer && i === 1 ? 'dashed' : 'solid' },
          itemStyle: { color: item.color },
          emphasis: { focus: 'series' },
        })),
      },
      true,
    )
  }, [data, marketValue, selected, peer, chart])
  return (
    <ChartFrame title={marketValue ? 'ETF流通市值' : 'ETF份额'}>
      <div
        ref={element}
        className="etf-chart"
        role="img"
        aria-label={marketValue ? 'ETF合计流通市值曲线' : 'ETF总份额曲线'}
      />
    </ChartFrame>
  )
}

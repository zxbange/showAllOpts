import { useEffect } from 'react'
import { use as register } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  DataZoomComponent,
  TooltipComponent,
  LegendComponent,
  AriaComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { ChartFrame } from './ChartFrame'
import { useEChart } from '../hooks/useEChart'
import { chartColors } from '../lib/chartTheme'
import type { align } from '../lib/researchViews'
register([
  LineChart,
  GridComponent,
  DataZoomComponent,
  TooltipComponent,
  LegendComponent,
  AriaComponent,
  CanvasRenderer,
])
export default function ComparisonChart({
  rows,
  headings,
}: {
  rows: ReturnType<typeof align>
  headings: string[]
}) {
  const { chart, element } = useEChart()
  const title = headings.join(' 与 ')
  useEffect(() => {
    const colors = [chartColors.jade, chartColors.coral]
    chart.current?.setOption(
      {
        animation: false,
        aria: { enabled: true },
        color: colors,
        legend: { type: 'scroll', top: 4 },
        tooltip: {
          trigger: 'axis',
          renderMode: 'richText',
          confine: true,
          valueFormatter: (value: unknown) =>
            typeof value === 'number' ? value.toFixed(4) : '缺失',
        },
        grid: { left: 4, top: 54, right: 4, bottom: 65, containLabel: true },
        xAxis: {
          type: 'category',
          data: rows.map((r) => r.day),
          boundaryGap: false,
          axisLabel: { hideOverlap: true },
        },
        yAxis: colors.map((color, i) => ({
          type: 'value',
          scale: true,
          axisLabel: { color, hideOverlap: true },
          splitLine: { show: i === 0 },
        })),
        dataZoom: [
          { type: 'inside', zoomOnMouseWheel: false, moveOnMouseWheel: false },
          { type: 'slider', bottom: 12, height: 22 },
        ],
        series: headings.map((name, i) => ({
          name,
          type: 'line',
          yAxisIndex: i,
          showSymbol: true,
          symbolSize: 4,
          connectNulls: false,
          lineStyle: { type: i ? 'dashed' : 'solid' },
          data: rows.map((row) => (i ? row.right : row.left)),
        })),
      },
      { notMerge: true },
    )
  }, [chart, rows, headings])
  return (
    <ChartFrame title={title}>
      <div
        ref={element}
        role="img"
        className="trend-chart"
        aria-label={title + '同日对照，左轴实线，右轴虚线'}
      />
    </ChartFrame>
  )
}

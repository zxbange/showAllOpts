import { lazy, Suspense } from 'react'
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { HomePage } from './pages/HomePage'

import { LoadingState } from './components/States'
import { AccountAccess } from './components/AccountAccess'

const MomentumPage = lazy(() =>
  import('./pages/MomentumPage').then((m) => ({ default: m.MomentumPage })),
)
const SystemConfigurationPage = lazy(() =>
  import('./pages/SystemConfigurationPage').then((m) => ({ default: m.SystemConfigurationPage })),
)
const UsersPage = lazy(() => import('./pages/UsersPage').then((m) => ({ default: m.UsersPage })))
const PersonalHoldingsPage = lazy(() =>
  import('./pages/PersonalHoldingsPage').then((m) => ({ default: m.PersonalHoldingsPage })),
)
const ManagePage = lazy(() => import('./pages/ManagePage').then((m) => ({ default: m.ManagePage })))
const ResearchPage = lazy(() =>
  import('./pages/ResearchPage').then((m) => ({ default: m.ResearchPage })),
)
const CashCowPage = lazy(() =>
  import('./pages/CashCowPage').then((m) => ({ default: m.CashCowPage })),
)

const CommoditiesPage = lazy(() =>
  import('./pages/CommoditiesPage').then((m) => ({ default: m.CommoditiesPage })),
)

const SocialMonitorPage = lazy(() =>
  import('./pages/SocialMonitorPage').then((m) => ({ default: m.SocialMonitorPage })),
)

const OwnershipPage = lazy(() =>
  import('./pages/OwnershipPage').then((m) => ({ default: m.OwnershipPage })),
)

const ETFHeatPage = lazy(() =>
  import('./pages/ETFHeatPage').then((m) => ({ default: m.ETFHeatPage })),
)
const ETFHeatDetailPage = lazy(() =>
  import('./pages/ETFHeatPage').then((m) => ({ default: m.ETFHeatDetailPage })),
)

const DividendPage = lazy(() =>
  import('./pages/DividendPage').then((m) => ({ default: m.DividendPage })),
)

const IndustryPage = lazy(() =>
  import('./pages/IndustryPage').then((module) => ({ default: module.IndustryPage })),
)

const SentimentPage = lazy(() =>
  import('./pages/SentimentPage').then((module) => ({ default: module.SentimentPage })),
)

const RedBondSpreadPage = lazy(() =>
  import('./pages/RedBondSpreadPage').then((module) => ({ default: module.RedBondSpreadPage })),
)
const GrowthDividendPage = lazy(() =>
  import('./pages/GrowthDividendPage').then((module) => ({ default: module.GrowthDividendPage })),
)

const MarginPage = lazy(() =>
  import('./pages/MarginPage').then((module) => ({ default: module.MarginPage })),
)

const CrowdingPage = lazy(() =>
  import('./pages/CrowdingPage').then((module) => ({ default: module.CrowdingPage })),
)

const BreadthPage = lazy(() =>
  import('./pages/BreadthPage').then((m) => ({ default: m.BreadthPage })),
)

const MicrocapPage = lazy(() =>
  import('./pages/MicrocapPage').then((module) => ({ default: module.MicrocapPage })),
)

const ETFPage = lazy(() =>
  import('./pages/ETFPage').then((module) => ({ default: module.ETFPage })),
)

const ValuationRulerPage = lazy(() =>
  import('./pages/ValuationRulerPage').then((m) => ({ default: m.ValuationRulerPage })),
)

export default function App() {
  return (
    <AccountAccess>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route
              path="valuation-ruler"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ValuationRulerPage />
                </Suspense>
              }
            />
            <Route
              path="system-configuration"
              element={
                <Suspense fallback={<LoadingState />}>
                  <SystemConfigurationPage />
                </Suspense>
              }
            />
            <Route
              path="account"
              element={
                <Suspense fallback={<LoadingState />}>
                  <UsersPage />
                </Suspense>
              }
            />
            <Route
              path="manage"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ManagePage />
                </Suspense>
              }
            />
            <Route index element={<HomePage />} />
            <Route
              path="research"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ResearchPage />
                </Suspense>
              }
            />
            <Route
              path="commodities"
              element={
                <Suspense fallback={<LoadingState />}>
                  <CommoditiesPage />
                </Suspense>
              }
            />
            <Route
              path="cash-cow"
              element={
                <Suspense fallback={<LoadingState />}>
                  <CashCowPage />
                </Suspense>
              }
            />
            <Route
              path="personal-holdings"
              element={
                <Suspense fallback={<LoadingState />}>
                  <PersonalHoldingsPage />
                </Suspense>
              }
            />
            <Route
              path="social-monitor"
              element={
                <Suspense fallback={<LoadingState />}>
                  <SocialMonitorPage />
                </Suspense>
              }
            />
            <Route
              path="institution-ownership"
              element={
                <Suspense fallback={<LoadingState />}>
                  <OwnershipPage />
                </Suspense>
              }
            />
            <Route
              path="etf-momentum"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ETFHeatPage />
                </Suspense>
              }
            />
            <Route
              path="etf-momentum/funds/:code"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ETFHeatDetailPage />
                </Suspense>
              }
            />
            <Route
              path="dividend-selection"
              element={
                <Suspense fallback={<LoadingState />}>
                  <DividendPage />
                </Suspense>
              }
            />
            <Route
              path="etf-shares"
              element={
                <Suspense fallback={<LoadingState />}>
                  <ETFPage />
                </Suspense>
              }
            />
            <Route
              path="microcap-breadth"
              element={
                <Suspense fallback={<LoadingState />}>
                  <BreadthPage />
                </Suspense>
              }
            />
            <Route
              path="industry-momentum"
              element={
                <Suspense fallback={<LoadingState />}>
                  <MomentumPage />
                </Suspense>
              }
            />
            <Route
              path="microcap-temperature"
              element={
                <Suspense fallback={<LoadingState />}>
                  <MicrocapPage />
                </Suspense>
              }
            />
            <Route
              path="market-sentiment"
              element={
                <Suspense fallback={<LoadingState />}>
                  <SentimentPage />
                </Suspense>
              }
            />
            <Route
              path="red-bond-spread"
              element={
                <Suspense fallback={<LoadingState />}>
                  <RedBondSpreadPage />
                </Suspense>
              }
            />
            <Route
              path="growth-dividend"
              element={
                <Suspense fallback={<LoadingState />}>
                  <GrowthDividendPage />
                </Suspense>
              }
            />
            <Route
              path="margin-guarantee"
              element={
                <Suspense fallback={<LoadingState />}>
                  <MarginPage />
                </Suspense>
              }
            />
            <Route
              path="market-crowding"
              element={
                <Suspense fallback={<LoadingState />}>
                  <CrowdingPage />
                </Suspense>
              }
            />
            <Route
              path="industry-momentum/industries/:code"
              element={
                <Suspense fallback={<LoadingState />}>
                  <IndustryPage />
                </Suspense>
              }
            />
            <Route
              path="*"
              element={
                <div className="state-panel">
                  <h1>页面没有找到</h1>
                  <p>这个地址暂时没有对应的研究内容。</p>
                  <Link className="button button-primary" to="/">
                    返回首页
                  </Link>
                  <button
                    className="button button-quiet"
                    onClick={() =>
                      document.querySelector<HTMLButtonElement>('.finder-trigger')?.click()
                    }
                  >
                    搜索研究模块
                  </button>
                </div>
              }
            />
          </Route>
        </Routes>
      </BrowserRouter>
    </AccountAccess>
  )
}

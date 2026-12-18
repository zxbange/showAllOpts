import { useEffect, useRef, useState } from 'react'
import { Database, RefreshCw, X } from 'lucide-react'
import { cancelCache, getCacheStatus, refreshCache } from '../api/client'
import type { CacheStatus } from '../types/cache'
import { usePolling } from '../hooks/usePolling'
import '../styles/cache.css'

function formatTime(value: string | null) {
  return value
    ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
    : '尚未同步'
}

export function CacheControl() {
  const [status, setStatus] = useState<CacheStatus | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [open, setOpen] = useState(false)
  const [module, setModule] = useState('')
  const [full, setFull] = useState(false)
  const [stopping, setStopping] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const signature = useRef<Map<string, string> | null>(null)
  const mounted = useRef(false)
  const { refresh: load } = usePolling(
    getCacheStatus,
    (result) => {
      setStatus(result)
      setError('')
      const next = new Map(
        result.modules.map((m) => [m.id, JSON.stringify([m.updated_at, m.ready])]),
      )
      const before = signature.current
      if (before) {
        const changed = [...new Set([...next.keys(), ...before.keys()])].filter(
          (id) => before.get(id) !== next.get(id),
        )
        if (changed.length)
          window.dispatchEvent(new CustomEvent('data-cache-updated', { detail: changed }))
      }
      signature.current = next
    },
    (reason) => setError(reason instanceof Error ? reason.message : '暂时无法读取同步状态。'),
    status?.refreshing || open ? 3000 : 30000,
  )
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(() => {
    if (open) dialog.current?.showModal()
    else dialog.current?.close()
  }, [open])
  const busy = submitting || status?.refreshing
  const issues = status?.modules.filter((m) => !m.ready || m.error).length ?? 0
  async function sync() {
    if (busy) return
    setSubmitting(true)
    setMessage('')
    try {
      await refreshCache(module || null, full)
      setMessage(
        full ? '完整重新同步已启动，完成后自动更新页面。' : '同步已启动，完成后自动更新页面。',
      )
      setFull(false)
      await load()
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : '无法启动同步。')
    } finally {
      if (mounted.current) setSubmitting(false)
    }
  }
  async function cancel(moduleId: string) {
    if (!status?.run_id || stopping || status.cancelling) return
    setStopping(moduleId)
    try {
      await cancelCache(status.run_id, moduleId)
      setMessage('已请求停止该模块，保留成功数据和断点；其余模块继续。')
      await load()
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : '无法停止同步。')
      await load()
    } finally {
      if (mounted.current) setStopping(null)
    }
  }
  return (
    <>
      <button
        className={`cache-trigger ${issues || error ? 'cache-attention' : ''}`}
        onClick={() => setOpen(true)}
        aria-label="数据同步状态"
      >
        {status?.refreshing ? (
          <RefreshCw size={16} className="cache-spin" />
        ) : (
          <Database size={16} />
        )}
        <span>{status?.refreshing ? '同步中' : status?.enabled ? '本地数据' : '数据同步'}</span>
        {issues > 0 && <b>{issues}</b>}
      </button>
      <dialog
        ref={dialog}
        className="cache-dialog"
        aria-labelledby="cache-title"
        onClose={() => setOpen(false)}
      >
        <div className="cache-heading">
          <div>
            <h2 id="cache-title">数据同步</h2>
          </div>
          <button className="cache-close" onClick={() => setOpen(false)} aria-label="关闭数据同步">
            <X size={20} />
          </button>
        </div>
        <p className="cache-intro">
          {status?.enabled
            ? `页面读取本地快照，启动时不自动同步。${status.auto_refresh ? '自动同步已启用，时间在系统配置中设置' : '自动同步已关闭'}，同步失败时保留上次成功数据。`
            : status
              ? '当前使用数据库直连，尚未启用本地缓存。'
              : '正在读取同步状态…'}
        </p>
        {error && (
          <p className="cache-message" role="alert">
            {error}
          </p>
        )}
        {status?.enabled && (
          <>
            <div className="cache-list">
              {status.modules.map((item) => (
                <div key={item.id} className="cache-row">
                  <div>
                    <strong>{item.name}</strong>
                    <small>上次成功同步 · {formatTime(item.updated_at)}</small>
                    {item.progress && item.progress.status !== 'idle' && (
                      <div>
                        <progress
                          className="cache-progress"
                          aria-label={`${item.name}同步进度`}
                          max={100}
                          value={
                            item.progress.status === 'complete' ? 100 : (item.progress.percent ?? 0)
                          }
                        />
                        <small>
                          阶段进度{' '}
                          {item.progress.status === 'complete' ? 100 : (item.progress.percent ?? 0)}
                          % ·
                          {item.progress.status === 'interrupted'
                            ? '任务已中断，可手动同步'
                            : item.progress.stage}
                          {item.progress.processed
                            ? ` · 已处理 ${item.progress.processed.toLocaleString()} 行（含对比与重试）`
                            : ''}
                          {item.progress.elapsed_seconds
                            ? ` · ${Math.round(item.progress.elapsed_seconds)} 秒`
                            : ''}
                        </small>
                      </div>
                    )}
                    {item.sync_note &&
                      !['waiting', 'running'].includes(item.progress?.status ?? '') && (
                        <p className="cache-row-note">{item.sync_note}</p>
                      )}
                    {item.error &&
                      !['waiting', 'running'].includes(item.progress?.status ?? '') && (
                        <p className="cache-row-error">{item.error}</p>
                      )}
                  </div>
                  <div className="cache-row-actions">
                    <span
                      className={`cache-badge ${!['waiting', 'running'].includes(item.progress?.status ?? '') && (item.error || !item.ready) ? 'cache-badge-warn' : ''}`}
                    >
                      {item.progress?.status === 'running'
                        ? '同步中'
                        : item.progress?.status === 'waiting'
                          ? '等待同步'
                          : item.ready
                            ? item.error
                              ? '保留旧快照'
                              : '已就绪'
                            : '待同步'}
                    </span>
                    {status.refreshing &&
                      ['running', 'waiting'].includes(item.progress?.status ?? '') && (
                        <button
                          type="button"
                          className="cache-stop"
                          aria-label={`停止${item.name}同步`}
                          onClick={() => void cancel(item.id)}
                          disabled={
                            !status.refreshing ||
                            !status.run_id ||
                            !!stopping ||
                            status.cancelling ||
                            item.cancelling ||
                            !['running', 'waiting'].includes(item.progress?.status ?? '')
                          }
                        >
                          {item.cancelling || stopping === item.id ? '正在停止…' : '停止'}
                        </button>
                      )}
                    {item.cancelling && <small>等待当前操作结束</small>}
                  </div>
                </div>
              ))}
            </div>
            <form
              className="cache-form"
              onSubmit={(event) => {
                event.preventDefault()
                void sync()
              }}
            >
              <div className="cache-form-title">
                <Database size={17} />
                <strong>从数据库同步</strong>
              </div>
              <div className="cache-fields">
                <label>
                  同步范围
                  <select
                    aria-label="同步范围"
                    value={module}
                    onChange={(e) => setModule(e.target.value)}
                    disabled={busy}
                  >
                    <option value="">全部模块</option>
                    {status.modules.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  同步方式
                  <select
                    aria-label="同步方式"
                    aria-describedby="cache-sync-mode-help"
                    value={full ? 'full' : 'incremental'}
                    onChange={(e) => setFull(e.target.value === 'full')}
                    disabled={busy}
                  >
                    <option value="incremental">日常同步（默认）</option>
                    <option value="full">完整重新同步（修复历史）</option>
                  </select>
                </label>
              </div>
              <p id="cache-sync-mode-help">
                {full ? '重建本地缓存，源数据库不变。' : '同步新增与变更；旧采集器自动兼容对账。'}
              </p>
              <button type="submit" className="cache-submit" disabled={busy}>
                <RefreshCw size={15} className={busy ? 'cache-spin' : ''} />
                {busy ? '同步进行中…' : '立即同步'}
              </button>
              {status.cancelling && (
                <p role="status">正在等待当前数据库操作结束；保留成功快照和续传断点。</p>
              )}
              {message && (
                <p role="status" className="cache-message">
                  {message}
                </p>
              )}
            </form>
            <p className="cache-footnote">刷新读取本地，同步更新数据库数据。百分比为阶段进度。</p>
          </>
        )}
      </dialog>
    </>
  )
}

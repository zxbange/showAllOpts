import { useState } from 'react'
import { Send } from 'lucide-react'
import { apiFetch } from '../api/http'
import { ConfigurationErrorDialog } from './ConfigurationErrorDialog'

export function SystemNotificationConfiguration({
  telegramConfigured = false,
  feishuConfigured = false,
}: {
  telegramConfigured?: boolean
  feishuConfigured?: boolean
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  async function test(channel: 'telegram' | 'feishu') {
    if (busy) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await apiFetch(`/api/v1/system-configuration/notification-test/${channel}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || '通知测试失败')
      setNotice(result.message)
    } catch (e) {
      setError(e instanceof Error ? e.message : '通知测试失败')
    } finally {
      setBusy(false)
    }
  }
  return (
    <section id="settings-notifications" className="panel system-settings-section">
      <h2>通知测试</h2>
      <ConfigurationErrorDialog message={error} onDismiss={() => setError('')} />
      <p className="system-settings-muted">
        在接口凭证中保存 Telegram 或飞书凭证后测试。采集结果和研究提醒使用各自的通知开关。
      </p>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <div className="system-settings-actions">
        <button
          type="button"
          className="button"
          disabled={busy || !telegramConfigured}
          onClick={() => void test('telegram')}
        >
          <Send size={15} /> 发送 Telegram 测试消息
        </button>
        <button
          type="button"
          className="button"
          disabled={busy || !feishuConfigured}
          onClick={() => void test('feishu')}
        >
          <Send size={15} /> 发送飞书测试消息
        </button>
      </div>
    </section>
  )
}

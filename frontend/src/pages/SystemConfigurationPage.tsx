import { CalendarNotice } from '../components/CalendarNotice'
import { PageHeader } from '../components/PageHeader'
import { SystemTaskConfiguration } from '../components/SystemTaskConfiguration'
import { SystemRuntimeConfiguration } from '../components/SystemRuntimeConfiguration'
import { useEffect, useRef, useState } from 'react'
import { ConfigurationErrorDialog } from '../components/ConfigurationErrorDialog'
import { useAuth } from '../components/AccountAccess'
import { SystemNotificationConfiguration } from '../components/SystemNotificationConfiguration'
import { systemConfigurationRequest } from '../api/systemConfiguration'
import type { SystemConfiguration, TaskConfiguration } from '../api/systemConfiguration'
import '../styles/system-configuration.css'
export function SystemConfigurationPage() {
  return useAuth().session?.user?.role === 'admin' ? (
    <Editor />
  ) : (
    <section className="empty-state">
      <h1>系统配置</h1>
      <p>仅管理员可访问</p>
    </section>
  )
}
function Editor() {
  const [config, setConfig] = useState<SystemConfiguration | null>(null),
    [password, setPassword] = useState(''),
    [passwordEdited, setPasswordEdited] = useState(false),
    [integrationDraft, setIntegrationDraft] = useState<Record<string, string>>({}),
    [busy, setBusy] = useState(''),
    [error, setError] = useState(''),
    [notice, setNotice] = useState(''),
    [reload, setReload] = useState(0)
  const saved = useRef<SystemConfiguration | null>(null)
  const dirty =
    !!config &&
    (passwordEdited ||
      Object.keys(integrationDraft).length > 0 ||
      (['database', 'schedules', 'runtime'] as const).some(
        (k) => JSON.stringify(config[k]) !== JSON.stringify(saved.current?.[k]),
      ))
  useEffect(() => {
    if (!dirty) return
    function before(e: BeforeUnloadEvent) {
      e.preventDefault()
      e.returnValue = true
    }
    function leave(e: MouseEvent) {
      if (e.ctrlKey || e.metaKey || e.shiftKey || !(e.target instanceof Element)) return
      const link = e.target.closest<HTMLAnchorElement>('a[href]')
      if (
        link &&
        link.pathname !== window.location.pathname &&
        !window.confirm('系统配置尚未保存，放弃修改并离开？')
      ) {
        e.preventDefault()
        e.stopPropagation()
      }
    }
    window.addEventListener('beforeunload', before)
    document.addEventListener('click', leave, true)
    return () => {
      window.removeEventListener('beforeunload', before)
      document.removeEventListener('click', leave, true)
    }
  }, [dirty])
  const switchBusy = useRef(false)
  useEffect(() => {
    const c = new AbortController()
    systemConfigurationRequest<SystemConfiguration>('GET', undefined, false, c.signal)
      .then((value) => {
        saved.current = value
        setConfig(value)
      })
      .catch((e) => {
        if (!c.signal.aborted) setError(e.message)
      })
    return () => c.abort()
  }, [reload])
  function updateTask(key: string, patch: Partial<TaskConfiguration>) {
    if (
      Object.keys(patch).every((field) =>
        ['enabled', 'telegram_notify', 'feishu_notify'].includes(field),
      )
    ) {
      void saveSwitch(key, patch)
      return
    }
    setConfig((value) =>
      value
        ? {
            ...value,
            schedules: { ...value.schedules, [key]: { ...value.schedules[key], ...patch } },
          }
        : value,
    )
  }
  async function saveSwitch(key: string, patch: Partial<TaskConfiguration>) {
    const baseline = saved.current
    if (!baseline || busy || switchBusy.current) return
    switchBusy.current = true
    setBusy('switch')
    setError('')
    setNotice('')
    // Persist only the selected switch against the last server revision. Never
    // include unsaved time, database, runtime or credential edits.
    const { password_set: _passwordSet, ...database } = baseline.database
    const schedules = { ...baseline.schedules, [key]: { ...baseline.schedules[key], ...patch } }
    try {
      const value = await systemConfigurationRequest<SystemConfiguration>('PUT', {
        revision: baseline.revision,
        database: { ...database, password: null },
        schedules,
        ...(baseline.runtime ? { runtime: baseline.runtime } : {}),
      })
      saved.current = value
      setConfig((draft) =>
        draft
          ? {
              ...draft,
              revision: value.revision,
              database_revision: value.database_revision,
              schedules: { ...draft.schedules, [key]: { ...draft.schedules[key], ...patch } },
            }
          : value,
      )
      setNotice('开关已保存并生效')
    } catch (e) {
      setError(e instanceof Error ? e.message : '开关保存失败')
    } finally {
      switchBusy.current = false
      setBusy('')
    }
  }
  async function submit(test = false) {
    if (!config || busy) return
    const clearing = Object.entries(integrationDraft)
      .filter(([, v]) => v === '')
      .map(([k]) => k)
    if (passwordEdited && !password) clearing.push('数据库密码')
    if (!test && clearing.length && !window.confirm('确认清除以下配置？ ' + clearing.join('、')))
      return
    setBusy(test ? 'test' : 'save')
    setError('')
    setNotice('')
    const { password_set: _passwordSet, ...database } = config.database
    const body = {
      revision: config.revision,
      database: { ...database, password: passwordEdited ? password : null },
      schedules: config.schedules,
      ...(config.runtime ? { runtime: config.runtime } : {}),
      integrations: {
        asharehub: { token: integrationDraft.asharehub_token ?? null },
        tushare: { token: integrationDraft.tushare_token ?? null },
        telegram: {
          token: integrationDraft.telegram_token ?? null,
          chat_id: integrationDraft.telegram_chat_id ?? null,
        },
      },
    }
    try {
      if (test) {
        const value = await systemConfigurationRequest<{ message: string }>('POST', body, true)
        setNotice(value.message)
      } else {
        const value = await systemConfigurationRequest<SystemConfiguration>('PUT', body)
        saved.current = value
        setConfig(value)
        setPassword('')
        setPasswordEdited(false)
        setIntegrationDraft({})
        setNotice('系统配置已保存')
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败')
    } finally {
      setBusy('')
    }
  }
  return (
    <div className="system-settings">
      <ConfigurationErrorDialog message={error} onDismiss={() => setError('')} />
      <PageHeader>
        <div>
          <h1>系统配置</h1>
        </div>
        <nav className="system-settings-nav" aria-label="配置分区">
          <a href="#settings-tasks">自动任务</a>
          <a href="#settings-runtime">运行参数</a>
          <a href="#settings-credentials">接口凭证</a>
          <a href="#settings-database">数据库</a>
          <a href="#settings-notifications">社交通知</a>
        </nav>
      </PageHeader>
      <CalendarNotice />
      <p className="settings-mode">
        任务开关立即生效，时间、运行参数及连接配置需保存。
        {dirty && <strong> · 有未保存更改</strong>}
      </p>
      {error && (
        <p role="alert" className="system-settings-error">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {config?.migration_warnings?.map((w) => (
        <p key={w} role="alert" className="system-settings-error">
          {w}
        </p>
      ))}
      {!config ? (
        <button className="button" onClick={() => setReload((n) => n + 1)}>
          重新读取配置
        </button>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
        >
          <fieldset disabled={!!busy}>
            <SystemTaskConfiguration schedules={config.schedules} onChange={updateTask} />
            {config.runtime && (
              <SystemRuntimeConfiguration
                value={config.runtime}
                statuses={config.data_sources ?? []}
                onChange={(runtime) => setConfig({ ...config, runtime })}
              />
            )}
            <section
              id="settings-credentials"
              className="panel system-settings-section system-credentials"
            >
              <h2>数据接口与消息凭证</h2>
              <div className="system-database-fields">
                {[
                  {
                    key: 'asharehub_token',
                    label: 'AShareHub Token',
                    saved: config.integrations?.asharehub.token_set,
                  },
                  {
                    key: 'tushare_token',
                    label: 'Tushare Token',
                    saved: config.integrations?.tushare?.token_set,
                  },
                  {
                    key: 'telegram_token',
                    label: 'Telegram 机器人密钥',
                    saved: config.integrations?.telegram.token_set,
                  },
                  {
                    key: 'telegram_chat_id',
                    label: 'Telegram 接收会话编号',
                    saved: config.integrations?.telegram.chat_id_set,
                  },
                ].map((item) => (
                  <label key={item.key}>
                    {item.label}
                    <input
                      aria-label={item.label}
                      type="password"
                      autoComplete="new-password"
                      value={integrationDraft[item.key] ?? ''}
                      placeholder={
                        item.saved && integrationDraft[item.key] === undefined ? '********' : ''
                      }
                      onChange={(e) =>
                        setIntegrationDraft((d) => ({ ...d, [item.key]: e.target.value }))
                      }
                    />
                    <button
                      type="button"
                      className="button button-quiet"
                      onClick={() => setIntegrationDraft((d) => ({ ...d, [item.key]: '' }))}
                    >
                      清除{item.label}
                    </button>
                    {integrationDraft[item.key] === '' && <small>保存后清除</small>}
                  </label>
                ))}
              </div>
              <p className="system-settings-muted">
                与数据库配置一起写入服务器配置文件；未修改的密钥保留，清除需点击保存。
              </p>
            </section>
            <section id="settings-database" className="panel system-settings-section">
              <h2>统一数据库</h2>
              <div className="system-database-fields">
                {(
                  [
                    ['host', '主机'],
                    ['port', '端口'],
                    ['database', '数据库'],
                    ['username', '账号'],
                  ] as const
                ).map(([key, label]) => (
                  <label key={key}>
                    {label}
                    <input
                      required
                      type={key === 'port' ? 'number' : 'text'}
                      min={key === 'port' ? 1 : undefined}
                      max={key === 'port' ? 65535 : undefined}
                      autoComplete="off"
                      value={config.database[key]}
                      onChange={(e) =>
                        setConfig({
                          ...config,
                          database: {
                            ...config.database,
                            [key]: key === 'port' ? Number(e.target.value) : e.target.value,
                          },
                        })
                      }
                    />
                  </label>
                ))}
                <label>
                  密码
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={password}
                    placeholder={config.database.password_set && !passwordEdited ? '********' : ''}
                    onChange={(e) => {
                      setPassword(e.target.value)
                      setPasswordEdited(true)
                    }}
                  />
                </label>
                <button
                  type="button"
                  className="button button-quiet"
                  onClick={() => {
                    setPassword('')
                    setPasswordEdited(true)
                  }}
                >
                  清除密码
                </button>
              </div>
              <p className="system-settings-muted">
                修改数据库目标或账号时，请重新输入密码。不会搬迁或删除旧库数据。
              </p>
              <button
                type="button"
                className="button button-quiet"
                onClick={() => void submit(true)}
              >
                {busy === 'test' ? '测试中…' : '测试数据库连接'}
              </button>
            </section>
            <div className="system-settings-actions">
              <button
                type="button"
                className="button button-quiet"
                onClick={() => {
                  if (dirty && !window.confirm('重新读取将放弃尚未保存的修改，继续？')) return
                  setPassword('')
                  setPasswordEdited(false)
                  setIntegrationDraft({})
                  setNotice('')
                  setError('')
                  setConfig(null)
                  setReload((n) => n + 1)
                }}
              >
                重新读取配置
              </button>
              <button className="button button-primary" type="submit">
                {busy === 'save' ? '保存中…' : '保存系统配置'}
              </button>
            </div>
          </fieldset>
        </form>
      )}
      <SystemNotificationConfiguration
        telegramConfigured={
          !!config?.integrations?.telegram.token_set && !!config?.integrations?.telegram.chat_id_set
        }
      />
    </div>
  )
}

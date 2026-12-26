import {collector} from './collect.mjs'
import {openCompanyPanel} from './cli.mjs'
import {stopWorker, handoffWorker, switchBotAgent, switchAllBots, stopBotWorks, pauseTask, stopTask, resumeTask, notifyCloseTask, handoffBatch, pruneWorktrees, openChat} from './actions.mjs'
import {DEFAULT_FAILOVER_CONFIG, normalizeFailoverConfig, evaluateAutoFailover} from './failover.mjs'

let stop
export default function activate(orca) {
  const control = new AbortController()
  const collect = collector(orca, control.signal)
  let current = {loading: true}, lastSeen = 0, timer, active = false, queued = false, event = false, manual = false, revision = 0
  let failoverConfig = {...DEFAULT_FAILOVER_CONFIG}
  let failoverHistory = {items: {}, lastGlobalSwitchAt: 0, recentEvents: []}
  let failoverLoaded = false
  let failoverRunning = false

  const open = () => Date.now() - lastSeen < 18000
  const schedule = delay => {
    clearTimeout(timer)
    if (!control.signal.aborted) timer = setTimeout(() => void update(), delay)
  }
  function request(force = false, hostEvent = false) {
    manual ||= force
    event ||= hostEvent
    if (active) { queued = true; return }
    schedule(force ? 0 : 250)
  }

  async function ensureFailoverLoaded() {
    if (failoverLoaded) return
    failoverLoaded = true
    try {
      const cfg = await orca.host.call('storage.get', {key: 'autoFailover'}, {signal: AbortSignal.timeout(2000)})
      if (cfg?.value) failoverConfig = normalizeFailoverConfig(cfg.value)
    } catch {}
    try {
      const hist = await orca.host.call('storage.get', {key: 'autoFailoverHistory'}, {signal: AbortSignal.timeout(2000)})
      if (hist?.value && typeof hist.value === 'object') {
        failoverHistory = {
          items: hist.value.items && typeof hist.value.items === 'object' ? hist.value.items : {},
          lastGlobalSwitchAt: Number(hist.value.lastGlobalSwitchAt) || 0,
          recentEvents: Array.isArray(hist.value.recentEvents) ? hist.value.recentEvents.slice(-10) : []
        }
      }
    } catch {}
  }

  async function persistFailover() {
    try {
      await orca.host.call('storage.set', {key: 'autoFailover', value: failoverConfig}, {signal: AbortSignal.timeout(2000)})
      await orca.host.call('storage.set', {key: 'autoFailoverHistory', value: failoverHistory}, {signal: AbortSignal.timeout(2000)})
    } catch {}
  }

  async function executeAutoFailover(decision) {
    if (failoverRunning || control.signal.aborted) return
    failoverRunning = true
    const now = Date.now()
    try {
      for (const w of decision.worksToHandoff) {
        if (control.signal.aborted) break
        const prev = failoverHistory.items[w.key] || {count: 0, lastAt: 0, lastDispatch: ''}
        // Record attempt before dispatch to strictly prevent loops on repeated ticks
        failoverHistory.items[w.key] = {count: prev.count + 1, lastAt: now, lastDispatch: w.id}
        await persistFailover()
        try {
          const res = await handoffWorker({
            bot: w.bot, item: w.item, dispatchId: w.id,
            targetAgent: 'antigravity', effort: 'high', switchBot: true, worktree: w.worktree
          })
          failoverHistory.recentEvents.push({
            at: now, ok: true, kind: 'handoff', item: w.item, bot: w.bot,
            detail: res.detail || `已自动转交 #${w.item || w.id} 至 AGY`
          })
        } catch (err) {
          failoverHistory.recentEvents.push({
            at: now, ok: false, kind: 'handoff', item: w.item, bot: w.bot,
            detail: `自动转交失败：${String(err?.message || err).slice(0, 140)}`
          })
        }
      }
      if (decision.shouldRestoreDefault && !control.signal.aborted) {
        failoverHistory.lastGlobalSwitchAt = 0
        await persistFailover()
        try {
          await switchAllBots({agent: 'default'})
          failoverHistory.recentEvents.push({
            at: now, ok: true, kind: 'restoreDefault', detail: 'Codex 额度已恢复，已自动回切全员双池均衡默认路由'
          })
        } catch (err) {
          failoverHistory.recentEvents.push({
            at: now, ok: false, kind: 'restoreDefault', detail: `自动回切失败：${String(err?.message || err).slice(0, 140)}`
          })
        }
      } else if (decision.shouldSwitchAllBots && !control.signal.aborted) {
        failoverHistory.lastGlobalSwitchAt = now
        await persistFailover()
        try {
          await switchAllBots({agent: 'antigravity'})
          failoverHistory.recentEvents.push({
            at: now, ok: true, kind: 'switchAll', detail: 'Codex 归零，已自动切换全员默认引擎至 AGY'
          })
        } catch (err) {
          failoverHistory.recentEvents.push({
            at: now, ok: false, kind: 'switchAll', detail: `自动切全员失败：${String(err?.message || err).slice(0, 140)}`
          })
        }
      }
      failoverHistory.recentEvents = failoverHistory.recentEvents.slice(-10)
      await persistFailover()
    } finally {
      failoverRunning = false
      request(true, true)
    }
  }

  async function update() {
    if (active || control.signal.aborted) return
    active = true
    await ensureFailoverLoaded()
    const options = {open: open(), force: manual, hostEvent: event}
    manual = event = queued = false
    try {
      const model = await collect(options)
      if (!model) return
      current = model
    } catch {
      current = {error: '公司配置或角色绑定不可用，请检查 V5.1 文件及对应权限。', at: Date.now()}
    }
    if (control.signal.aborted) return
    const decision = evaluateAutoFailover(current, failoverConfig, failoverHistory)
    current.autoFailover = {
      enabled: failoverConfig.enabled,
      switchAllBotsOnZero: failoverConfig.switchAllBotsOnZero,
      running: failoverRunning,
      recentEvents: failoverHistory.recentEvents.slice(-5),
      pausedMainChats: decision.pausedMainChats
    }
    if (decision.shouldRun && !failoverRunning) {
      void executeAutoFailover(decision)
    }
    current.revision = ++revision
    const m = current
    const permCount = m.live?.waitingPermissions?.length || 0
    const short = m.error ? '公司 · 状态未知' :
      permCount
        ? `待允许 ${permCount} · 运行 ${m.live?.works?.length ?? m.running} Work`
        : '运行 ' + (m.live?.bots?.length ?? m.botsRunning) + ' Bot' +
          ' · ' + (m.live?.works?.length ?? m.running) + ' Work' +
          (m.decisions?.length ? ' · 等我 ' + m.decisions.length : '')
    try {
      orca.panels.post('changed', {revision})
      await orca.host.call('statusBar.update', {
        id: 'summary',
        icon: permCount ? 'bell' : 'gauge',
        text: short,
        tone: permCount ? 'danger' : m.error || m.decisions?.length || m.live?.bots?.some(b => b.failed) ? 'warning' : 'neutral',
        tooltip: permCount ? `有 ${permCount} 个后台 Worker/Bot 等待你点「允许」，点击打开公司运行查看并直达对话` : '点击打开公司运行面板 · 实时运行 / 已完成目标 / 公司架构'
      }, {signal: AbortSignal.timeout(2500)})
    } catch {}
    active = false
    schedule(queued ? 250 : open() ? (m.remaining ? 900 : 4500) : 11000)
  }
  orca.panels.handle('overview', () => {
    const wasOpen = open()
    lastSeen = Date.now()
    if (!wasOpen) request(false, true)
    return current
  })
  orca.panels.handle('refresh', () => { lastSeen = Date.now(); request(true); return {queued: true} })

  async function runAction(fn, payload) {
    const result = await fn(payload || {})
    lastSeen = Date.now()
    request(true, true)
    return result
  }
  orca.panels.handle('action:stopWorker', p => runAction(stopWorker, p))
  orca.panels.handle('action:handoffWorker', p => runAction(handoffWorker, p))
  orca.panels.handle('action:switchBot', p => runAction(switchBotAgent, p))
  orca.panels.handle('action:switchAllBots', p => runAction(switchAllBots, p))
  orca.panels.handle('action:stopBotWorks', p => runAction(stopBotWorks, p))
  orca.panels.handle('action:pauseTask', p => runAction(pauseTask, p))
  orca.panels.handle('action:stopTask', p => runAction(stopTask, p))
  orca.panels.handle('action:resumeTask', p => runAction(resumeTask, p))
  orca.panels.handle('action:notifyCloseTask', p => runAction(notifyCloseTask, p))
  orca.panels.handle('action:handoffBatch', p => runAction(handoffBatch, p))
  orca.panels.handle('action:pruneWorktrees', p => runAction(pruneWorktrees, p))
  orca.panels.handle('action:openChat', p => runAction(openChat, p))
  orca.panels.handle('action:setAutoFailover', async p => {
    await ensureFailoverLoaded()
    failoverConfig = normalizeFailoverConfig({...failoverConfig, ...(p || {})})
    await persistFailover()
    request(true, true)
    return {
      ok: true,
      config: failoverConfig,
      detail: failoverConfig.enabled ? '已开启自动容灾切换（Codex 耗尽自动带摘要转交 AGY）' : '已关闭自动容灾切换'
    }
  })

  orca.commands.register('open', async () => {
    await openCompanyPanel()
    lastSeen = Date.now()
    request(true)
    return '已打开公司运行'
  })
  orca.commands.register('refresh', () => { request(true); return '已请求刷新公司运行状态' })
  const subs = ['agent.status.changed', 'workspace.created', 'workspace.removed', 'workspace.changed']
    .map(name => orca.events.on(name, () => request(false, true)))
  stop = () => { control.abort(); clearTimeout(timer); subs.forEach(s => s?.dispose()) }
  schedule(0)
}

export function deactivate() { stop?.(); stop = undefined }

import {loadConfig, loadSnapshot, loadApprovalRefs, loadPlanBindings, loadModelState, loadPausedTasks, loadWorkerReceipts, loadStrategicGoals} from './company.mjs'
import {query, botRunsOf, rosterOf, itemsOf, workersOf, plansOf, quotaFromAccounts} from './cli.mjs'
import {readHost} from './host.mjs'
import {messagesOf, messageView, mailboxLimit} from './messages.mjs'
import {projectView, stallDetector, unclosedDetector} from './domain.mjs'
import {candidates, historyStore, retryEvidence, retryRecord} from './resolution.mjs'
import {readLocalTelemetry} from './telemetry.mjs'

const failure = {at: 0, failed: true}
const deferred = new Error('poll budget exhausted')
export function collector(orca, signal, deps = {}) {
  const cli = deps.query || query
  const detect = stallDetector()
  const detectUnclosed = unclosedDetector()
  let archive = historyStore(orca.storage)
  const cache = new Map(), requests = []
  let signature = '', index = 0, stalled = new Set(), confirmedUnclosed = new Set()
  const get = key => cache.get(key) || failure
  async function fetch(key, ms, run, force = false) {
    const old = get(key)
    if (!force && old.checked && Date.now() - old.checked < ms) return false
    try {
      const value = await run()
      cache.set(key, {checked: Date.now(), at: Date.now(), value, failed: false})
    } catch (error) {
      if (error === deferred) return false
      cache.set(key, {...old, checked: Date.now(), failed: true})
    }
    return true
  }
  function available(reserve = 0) {
    const now = Date.now()
    while (requests.length && (now - requests[0] >= 60000 || now < requests[0])) requests.shift()
    return requests.length < 30 - reserve && !signal.aborted
  }
  function call(kind, name, cursor) {
    if (!available()) throw deferred
    requests.push(Date.now())
    return cli(kind, name, cursor, signal)
  }
  async function itemPage(role) {
    const all = [], seen = new Set()
    let cursor, partial = false
    for (let page = 0; page < 3; page++) {
      const data = itemsOf(await call('items', role.name, cursor), role)
      for (const item of data.list) {
        if (seen.has(item.uid)) throw new Error('inconsistent_page')
        seen.add(item.uid)
        all.push(item)
      }
      partial = data.partial
      cursor = data.next
      if (!cursor || !available(5)) break
    }
    return {list: all, partial}
  }
  return async function collect({open = true, force = false, hostEvent = false} = {}) {
    const config = await (deps.config || loadConfig)()
    const sig = JSON.stringify(config)
    if (signature !== sig) { cache.clear(); signature = sig; index = 0; stalled.clear(); archive = historyStore(orca.storage) }
    const ttl = open ? 12000 : 60000
    await Promise.all([
      fetch('snapshot', 15000, deps.snapshot || loadSnapshot, force),
      fetch('approvals', 15000, deps.approvals || loadApprovalRefs, force),
      fetch('bindings', 60000, deps.bindings || loadPlanBindings, force),
      fetch('modelState', 12000, deps.modelState || loadModelState, force),
      fetch('receipts', 15000, deps.receipts || loadWorkerReceipts, force),
      fetch('strategicGoals', 15000, deps.strategicGoals || loadStrategicGoals, force),
      fetch('pausedTasks', 5000, deps.pausedTasks || loadPausedTasks, force),
      fetch('telemetry', 12000, async () => (deps.telemetry || readLocalTelemetry)(), force),
      fetch('accounts', 30000, async () => quotaFromAccounts(await call('accounts')), force && available(6)),
      fetch('roster', 60000, async () => rosterOf(await call('roster'), config), force && available(4)),
      fetch('workers', ttl, async () => workersOf(await call('workers')), force && available(2))
    ])
    const roster = get('roster').failed ? [] : get('roster').value
    const verified = config.roles.filter(r => roster.some(b => b.id === r.id))
    const refreshed = get('workers')
    if (refreshed.checked !== get('stall').at) {
      stalled = detect(refreshed.value?.list || [], refreshed.checked, !refreshed.failed && !refreshed.value.partial)
      cache.set('stall', {at: refreshed.checked})
    }
    const botTTL = open ? 20000 : 30000
    const timeout = AbortSignal.any([signal, AbortSignal.timeout(6000)])
    await Promise.all([
      fetch('botRuns', botTTL, async () => botRunsOf(await call('botRuns'), config), force && available(4)),
      fetch('host', Math.min(ttl, 30000), () => (deps.host || readHost)(orca, config, roster, timeout), force || hostEvent),
      fetch('plans', 60000, async () => {
        try { return plansOf(await orca.host.call('automation.list', {}, {signal: timeout})) }
        catch { return plansOf(await call('plans')) }
      }, force),
      fetch('sessions', 30000, async () => {
        if (!orca.host?.has?.('agent.listSessions')) return []
        const res = await orca.host.call('agent.listSessions', {limit: 200}, {signal: timeout})
        return Array.isArray(res?.sessions) ? res.sessions : []
      }, force)
    ])
    const mailTTL = open ? botTTL : 60000
    await fetch('messages', mailTTL, async () => messagesOf(await call('messages')), force && available(3))
    const batch = []
    if (open || force || available(8)) {
      for (let i = 0; i < verified.length && batch.length < 2 && available(4 + batch.length); i++) {
        const role = verified[index++ % verified.length]
        const entry = get('role/' + role.id)
        if (force || !entry.checked || Date.now() - entry.checked >= 75000) batch.push(role)
      }
    }
    await Promise.all(batch.map(role => fetch('role/' + role.id, 0, () => itemPage(role), true)))
    if (signal.aborted) return null
    const workerAge = ttl * 2 + 5000
    const pairs = !refreshed.failed && !refreshed.value.partial && Date.now() - refreshed.at <= workerAge ?
      candidates(refreshed.value.list) : []
    const proofKey = p => 'retry/' + p.failed.id + '/' + p.success.id
    const active = new Set(pairs.map(proofKey))
    for (const k of cache.keys()) if (k.startsWith('retry/') && !active.has(k)) cache.delete(k)
    for (const pair of pairs) {
      if (!available(5)) break
      if (await fetch(proofKey(pair), 90000, async () => {
        const [dispatch, tasks] = await Promise.all([call('attempt', pair.success.id), call('tasks', pair.success.run)])
        return retryEvidence(pair, dispatch, tasks)
      }, force)) break
    }
    if (signal.aborted) return null
    const now = Date.now()
    const fresh = (key, age) => {
      const r = get(key)
      return !r.failed && r.at <= now && now - r.at <= age
    }
    const health = []
    function report(name, key, ok, detail = '') {
      const r = get(key)
      health.push({name, ok, at: r.at, detail: r.failed ? '未能读取' : detail})
    }
    const rows = []
    const itemCoverage = new Set()
    let oldest = now
    for (const role of verified) {
      const key = 'role/' + role.id, r = get(key)
      const valid = fresh(key, 150000)
      if (valid && !r.value.partial) { itemCoverage.add(role.id); oldest = Math.min(oldest, r.at) }
      for (const item of r.value?.list || []) rows.push({...item, stale: !valid})
    }
    const count = itemCoverage.size
    const botRuns = fresh('botRuns', botTTL * 2 + 5000) ? get('botRuns').value : null
    const workerOk = fresh('workers', workerAge)
    const plansOk = fresh('plans', 125000)
    const offices = fresh('host', 65000) ? get('host').value : null
    const snap = get('snapshot').value
    report('岗位绑定', 'roster', verified.length === config.roles.length, verified.length + ' / ' + config.roles.length + ' 已核实')
    health.push({
      name: '工单', ok: count === config.roles.length, at: count ? oldest : 0,
      detail: count + ' / ' + config.roles.length + ' 个岗位完整，轮询读取'
    })
    report('派发', 'workers', workerOk && !refreshed.value.partial, refreshed.value?.partial ? '部分可见' : '当前 CLI 可见范围')
    report('工作区', 'host', !!offices && !offices.partial, (offices?.sessions.length || 0) + ' 个岗位可见')
    report('计划', 'plans', plansOk && !get('plans').value.partial, get('plans').value?.partial ? '结果截断' : '自动化清单')
    report('计划归属', 'bindings', !get('bindings').failed)
    report('审批关联', 'approvals', !get('approvals').failed)
    health.push({name: '总部快照', ok: !get('snapshot').failed, at: snap?.at || 0, detail: '仅作历史参考'})
    const recovered = new Set(), resolved = []
    if (workerOk && count === config.roles.length) for (const pair of pairs) {
      if (!fresh(proofKey(pair), 150000)) continue
      if (rows.some(i => i.links.some(d => [d.id, d.latest].includes(pair.failed.id) ||
          ([d.id, d.latest].includes(pair.success.id) && i.status !== 'done')))) continue
      recovered.add(pair.failed.id)
      resolved.push(retryRecord(pair, get(proofKey(pair)).value))
    }
    const model = projectView({
      config, snapshot: snap, roster, botRuns, host: offices, items: rows, stalled, confirmedUnclosed, recovered,
      approvals: get('approvals').failed ? [] : get('approvals').value,
      workers: workerOk ? refreshed.value.list : [],
      plans: plansOk ? get('plans').value.list : [],
      bindings: get('bindings').value || [],
      telemetry: get('telemetry').failed ? null : get('telemetry').value,
      modelState: get('modelState').failed ? null : get('modelState').value,
      liveQuota: get('accounts').failed ? null : get('accounts').value,
      sessions: get('sessions').failed ? [] : (get('sessions').value || []),
      receipts: get('receipts').failed ? null : get('receipts').value,
      strategicGoals: get('strategicGoals').failed ? [] : get('strategicGoals').value,
      pausedTasks: get('pausedTasks').failed ? {tasks: {}} : (get('pausedTasks').value || {tasks: {}})
    }, now)
    confirmedUnclosed = detectUnclosed(model.unclosedCandidates || [], now,
      Boolean(workerOk && !botRuns?.partial && count === config.roles.length))
    report('Bot 会话', 'botRuns', model.botCoverage === config.roles.length,
      model.botCoverage + ' / ' + config.roles.length + ' 个岗位已核实' + (botRuns?.partial ? ' · 清单截断' : ''))
    const mail = fresh('messages', mailTTL * 2 + 5000) ? get('messages').value : null
    const messages = messageView(mail, botRuns, verified, workerOk && !refreshed.value.partial ? refreshed.value.list : [],
      rows, now, get('messages').at, itemCoverage, resolved)
    const history = await archive(resolved, config)
    if (signal.aborted) return null
    if (!history.ok) health.push({name: '闭环历史', ok: false, at: now, detail: '本机存储不可用，暂存于内存'})
    messages.partial ||= model.botCoverage !== config.roles.length
    report('消息协作', 'messages', messages.available && !messages.partial,
      messages.available ? '最近 ' + mailboxLimit + ' 条本机消息内 · ' + messages.rows.length + ' 条协作' +
        (messages.unresolved ? ' · ' + messages.unresolved + ' 条待核实' : '') + (mail.partial ? ' · 范围有限' : '') : '消息或会话不可用')
    const workerPartial = !workerOk || refreshed.value.partial ||
      model.unassigned.some(d => !d.role && d.status === '执行中')
    const partial = health.some(r => !r.ok)
    const needsReview = !!(model.unassigned.length || messages.rows.some(r => r.state === '未见直接回复') ||
      model.goals.some(g => g.issues))
    const remaining = verified.filter(r => {
      const entry = get('role/' + r.id)
      return !entry.checked || now - entry.checked >= 150000
    }).length
    return {...model, messages, resolved: history.rows, health, partial, needsReview, workerOk, workerPartial, itemCoverage: count, remaining}
  }
}

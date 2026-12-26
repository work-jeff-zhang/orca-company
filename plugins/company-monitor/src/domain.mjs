
const states = {
  done: '已关单', canceled: '已取消', cancelled: '已取消', planned: '计划中',
  waiting: '等待回执', in_progress: '处理中', working: '处理中', needs_you: '等我决定'
}
const closed = s => ['done', 'canceled', 'cancelled'].includes(s)
const live = d => d.status === '执行中'
const target = s => s.replace(/^\[[^\]]+\]\s*/, '') || s

function execution(d) {
  if (d.lost || d.stale || d.conflict) return '待核对'
  if (['failed', 'abandoned'].includes(d.state) || d.outcome === 'failed') return '执行失败'
  if (d.end || ['completed', 'settled', 'succeeded', 'stopped', 'cancelled', 'canceled'].includes(d.state)) return '已结束'
  if (d.attention || ['blocked', 'waiting'].includes(d.state)) return '等待输入'
  if (['working', 'running', 'in_progress', 'active'].includes(d.state)) return '执行中'
  if (['starting', 'ready', 'pending', 'queued', 'planned'].includes(d.state)) return '已派发'
  return '待核对'
}

function identity(row, team, snapshot) {
  const isolated = {key: 'item/' + row.owner + '/' + row.uid, stage: '', issue: false}
  const m = /^\[([A-Z0-9-]+)(?:\/([A-Z0-9-]+))?\]/.exec(row.title)
  if (!m) return isolated
  const [, raw, stage = ''] = m
  if (/^GOAL-[A-Z0-9-]+$/.test(raw)) return {key: raw, stage: '', strategic: true}
  const prefix = team.code + '-'
  if (team.code !== 'HQ' && !raw.startsWith(prefix)) return isolated
  if (!stage && row.role !== team.lead) return {...isolated, issue: true}
  const base = stage.replace(/-R\d+$/, '')
  if (stage && team.code !== 'HQ' && (team.stages[base] !== row.role || row.madeBy !== team.leadId))
    return {...isolated, issue: true}
  const crossKey = team.code === 'HQ' ? raw : raw.slice(prefix.length)
  if (/^CROSS-\d{8}-\d+$/.test(crossKey)) {
    const cross = snapshot?.cross.find(c => c.key === crossKey)
    const slot = team.code + (stage ? '/' + stage : '')
    if (cross?.items[slot] && cross.items[slot] !== row.n) return {...isolated, issue: true}
    return {key: crossKey, stage, cross}
  }
  return team.code === 'HQ' ? isolated : {key: raw, stage}
}

function ownTurns(home, dispatched, partial) {
  if (!home) return null
  const turns = home.chats.filter(a => !dispatched.has(a.id) && a.state !== 'done')
  const working = turns.filter(a => a.state === 'working').length
  const dates = turns.map(a => a.at).filter(Boolean)
  const failed = home.chats.some(a => a.failed)
  const out = {
    working, waiting: turns.length - working, since: dates.length ? Math.min(...dates) : 0,
    uncertain: home.uncertain || partial
  }
  if (failed) { out.failed = true; out.failedReason = home.failedReason || '最近执行失败' }
  return out
}

function activeChatIdOf(home, dispatched) {
  if (!home?.chats?.length) return ''
  const nonDispatched = home.chats.filter(a => !dispatched.has(a.id))
  const rank = a => (a.state === 'blocked' || a.state === 'waiting') ? 3 : a.state === 'working' ? 2 : a.failed ? 1 : 0
  const best = [...nonDispatched].sort((a, b) => rank(b) - rank(a) || (b.at || 0) - (a.at || 0))[0]
  return best?.id ? best.id.replace(/^orca_session_id:/, '') : ''
}

function session(home, knownTerminals) {
  if (!home) return '未核实'
  const agents = home.agents.filter(a => !knownTerminals.has(a.terminal))
  if (agents.some(a => ['waiting', 'blocked'].includes(a.state))) return '需人工操作'
  if (agents.some(a => a.state === 'working')) return '会话活跃'
  if (home.state === 'permission') return '需人工操作'
  if (home.state === 'working') return '工作区活跃'
  return home.state ? '未见活动' : '未核实'
}

function addPlans(triggers, bindings, plans, members, now) {
  const known = new Map(bindings.map(p => [p.id, p]))
  const rows = new Map(plans.map(p => [p.id, p]))
  for (const id of new Set([...rows.keys(), ...known.keys()])) {
    const p = rows.get(id), b = known.get(id)
    const mismatch = p?.botId && b && p.botId !== b.botId
    const member = !mismatch && members.get(p?.botId || b?.botId)
    if (p?.botId && !member && !b) continue
    const kind = !p || mismatch || p.enabled == null ? '未核实' : !p.enabled ? '已暂停' : p.next || p.scheduled ? '定时计划' : '条件触发'
    const why = mismatch ? '计划归属有冲突' : !p ? '管理清单有记录，实时来源未确认' :
      kind === '已暂停' ? '仅此计划暂停' : kind === '未核实' ? '开关未知' :
      p.next && p.next <= now ? '预定时间已到，待运行记录' : p.next ? '预计运行' : '暂无确定时间'
    triggers.push({
      kind, role: member?.name || '归属未知', project: member?.project || '',
      title: member ? (p?.name || b?.name || '未命名计划') : '未归属计划 · ' + id.slice(0, 8),
      why, next: kind === '定时计划' ? p.next : 0, zone: p?.zone || '', last: p?.last || 0
    })
  }
}

export function stallDetector() {
  let previous = new Map(), last = 0
  return (rows, now, healthy) => {
    const next = new Map(), stalled = new Set()
    const baseline = !last || now < last || now - last > 120000
    if (healthy) for (const row of rows) {
      if (!liveState(row) || !row.progress || now - row.progress < 900000) continue
      const prev = previous.get(row.id)
      const since = !baseline && prev?.progress === row.progress ? prev.since : now
      if (now - since >= 10000) stalled.add(row.id)
      next.set(row.id, {progress: row.progress, since})
    }
    previous = next
    last = healthy ? now : 0
    return stalled
  }
}

export function unclosedDetector() {
  let previous = new Set(), last = 0
  return (candidates, now, healthy) => {
    const next = new Set(), confirmed = new Set()
    const reset = !last || now < last || now - last > 300000
    if (healthy) {
      for (const key of candidates || []) {
        next.add(key)
        if (!reset && previous.has(key)) confirmed.add(key)
      }
    }
    previous = next
    last = healthy ? now : 0
    return confirmed
  }
}

function inferAgent(agent, model) {
  if (agent) return agent
  if (model && (model.startsWith('gemini-') || model.startsWith('claude-'))) return 'antigravity'
  if (model && model.startsWith('gpt-')) return 'codex'
  return ''
}

const DRILL_RE = /演练|DRILL|EXERCISE|^【(?:审批演练|接入演练|会议演练|纸面协作)】/i
const APPROVAL_RE = /^【(?:跨项目审批|项目接入|经营审批)】/
const FORMAL_KEY_RE = /^(?:GOAL-|CROSS-|[A-Z][A-Z0-9]*-(?:MEETING-|CROSS-|[A-Z0-9]+-))/

function classifyGoal(g) {
  const titles = [g.title, ...g.items.map(i => i.title || '')]
  if (titles.some(t => DRILL_RE.test(t))) return 'drill'
  if (g.items.length === 1 && APPROVAL_RE.test(g.items[0].title || '')) return 'approval'
  const hasFormalKey = FORMAL_KEY_RE.test(g.key) && !g.key.startsWith('item/')
  if (hasFormalKey || g.workerCount > 0) return 'goal'
  return 'admin'
}

export function projectView(input, now = Date.now()) {
  const {
    config, snapshot, roster = [], host, items = [], workers = [], plans = [], bindings = [],
    stalled = new Set(), confirmedUnclosed = null, telemetry = null, modelState = null, liveQuota = null, sessions = [],
    receipts = null, strategicGoals = [], pausedTasks = {tasks: {}}
  } = input
  const telBots = telemetry?.bots || new Map()
  const telDispatches = telemetry?.dispatches || new Map()
  const receiptByDispatch = receipts?.byDispatch || new Map()
  const receiptByItem = receipts?.byItem || new Map()
  const modelEvents = modelState?.events || []
  const mergedQuota = {...(modelState?.quota || {}), ...(liveQuota || {})}
  const sessionHistoryById = new Map()
  const sessionHistoryByWorkspace = new Map()
  for (const s of Array.isArray(sessions) ? sessions : []) {
    if (!s?.sessionId) continue
    sessionHistoryById.set(s.sessionId, s)
    if (s.workspaceId && s.totalTokens > 0) {
      const prev = sessionHistoryByWorkspace.get(s.workspaceId)
      if (!prev || (s.updatedAt || 0) > (prev.updatedAt || 0)) sessionHistoryByWorkspace.set(s.workspaceId, s)
    }
  }

  const members = new Map(config.roles.map(r => {
    const tb = telBots.get(r.id)
    return [r.id, {
      id: r.id, name: r.name, project: r.project, lead: !!r.lead, roleLabel: r.roleLabel || '',
      verified: false, session: '未核实', bot: null, paused: null,
      agent: tb?.agent || '', model: tb?.model || '', effort: tb?.effort || '',
      goals: [], running: 0, open: 0, needs: 0, issues: 0
    }]
  }))
  const teams = config.teams.map(t => ({...t, leadId: config.roles.find(r => r.name === t.lead)?.id}))
  const hq = teams.find(t => t.code === 'HQ')
  const roots = new Map()
  for (const row of items) {
    if (!hq || row.project !== 'HQ' || row.stale || row.owner !== hq.leadId) continue
    const {key, stage} = identity(row, hq, snapshot)
    if (!stage && key.startsWith('CROSS-')) roots.set(key, (roots.get(key) || 0) + 1)
  }
  const knownTerminals = new Set(workers.map(d => d.terminal).filter(Boolean))
  const workingChatBot = new Map()
  const triggers = [], decisions = [], events = [], goals = new Map(), byDispatch = new Map()
  for (const bot of roster) {
    const member = members.get(bot.id)
    if (!member) continue
    member.verified = true
    member.paused = bot.paused
    if (bot.agent) member.agent = bot.agent
    member.session = session(host?.sessions.find(h => h.id === bot.id), knownTerminals)
    const runs = input.botRuns
    const homeRun = runs?.list.find(h => h.id === bot.id)
    member.bot = ownTurns(homeRun, knownTerminals, runs?.partial)
    member.activeChatId = activeChatIdOf(homeRun, knownTerminals)
    for (const c of homeRun?.chats || []) {
      if (c?.state === 'working' && typeof c.id === 'string' && c.id) {
        const bare = c.id.replace(/^orca_session_id:/, '')
        workingChatBot.set(c.id, member.name)
        if (bare) workingChatBot.set(bare, member.name)
      }
    }
  }
  for (const row of items) {
    const team = teams.find(t => t.code === row.project)
    const member = members.get(row.owner)
    if (!member || !team) continue
    const approval = row.project === 'HQ' && !row.stale && row.owner === team.leadId &&
      row.title.startsWith('【跨项目审批】') && input.approvals?.find(a =>
        a.n === row.n && a.uid === row.uid && a.bot === row.owner && roots.get(a.key) === 1)
    const {key, stage, cross, issue, strategic} = approval ?
      {...approval, cross: snapshot?.cross.find(c => c.key === approval.key)} : identity(row, team, snapshot)
    let goal = goals.get(key)
    if (!goal) {
      goal = {
        key, title: target(row.title), projects: [], items: [], running: 0, decisions: 0, issues: 0,
        at: 0, closedAt: 0, closed: true, strategic: !!strategic, phase: cross?.phase || '', asOf: cross ? snapshot.at : 0
      }
      goals.set(key, goal)
    }
    if (!goal.projects.includes(row.project)) goal.projects.push(row.project)
    if (!member.goals.includes(key)) member.goals.push(key)
    if (!stage && (!goal.root || row.project === 'HQ')) {
      goal.title = target(row.title)
      goal.root = row.n
      goal.owner = row.role
    }
    if (issue || row.stale) goal.issues++
    const item = {
      n: row.n, role: row.role, project: row.project, stage, title: target(row.title),
      status: row.stale ? '上次 · ' + (states[row.status] || '未知') : states[row.status] || '待核对',
      rawStatus: row.status, at: row.updated, closedAt: row.closedAt || 0, chatId: row.chatId || '',
      hasAutomation: !!row.hasAutomation,
      stale: !!row.stale, dispatches: [], needs: !row.stale && row.needsOwner
    }
    goal.items.push(item)
    goal.at = Math.max(goal.at, row.updated)
    if (row.closedAt) goal.closedAt = Math.max(goal.closedAt, row.closedAt)
    if (!closed(row.status) || row.stale) { goal.closed = false; member.open++ }
    if (item.needs) {
      goal.decisions++; member.needs++
      decisions.push({n: row.n, role: row.role, title: target(row.title), project: row.project, key})
    }
    if (row.updated) events.push({at: row.updated, project: row.project, role: row.role, key, n: row.n, text: '工单更新 · ' + item.status})
    for (const d of row.links) {
      const prev = byDispatch.get(d.id)
      if (prev) { prev.conflict = true; goal.issues++; continue }
      byDispatch.set(d.id, {...d, stale: row.stale, owner: row.owner, item, goal, member})
    }
  }
  const native = new Map(), unassigned = []
  for (const row of workers) {
    const prev = native.get(row.id)
    native.set(row.id, prev && prev.state !== row.state ? {...row, conflict: true} : row)
  }
  for (const [root, info] of [...byDispatch]) {
    const id = info.latest
    if (!id || id === root) continue
    const existing = byDispatch.get(id)
    if (existing) {
      if (existing.item !== info.item) { existing.conflict = true; info.goal.issues++ }
      else existing.follow ||= root
      continue
    }
    const {item, goal, member, owner} = info
    byDispatch.set(id, {id, item, goal, member, owner, follow: root, start: 0, end: 0, run: '', task: '', agent: '', model: '', worktree: ''})
  }
  let running = 0
  for (const [id, info] of byDispatch) {
    const w = native.get(id)
    const td = telDispatches.get(id)
    const rc = receiptByDispatch.get(id) || receiptByItem.get(info.item.n)
    const d = w ? {
      ...info, ...w, start: w.start || info.start, end: w.end || info.end,
      follow: w.follow || info.follow, retry: w.retry || info.retry, parent: w.parent || info.parent,
      run: w.run || info.run, task: w.task || info.task,
      agent: w.agent || td?.agent || rc?.agent || info.agent || '',
      model: w.model || td?.model || rc?.model || info.model || '',
      worktree: w.worktree || td?.worktreeId || info.worktree || '',
      conflict: info.conflict || w.conflict ||
        (w.botId && w.botId !== info.owner) || (info.end && liveState(w)), stale: false
    } : {
      ...info,
      agent: td?.agent || rc?.agent || info.agent || '',
      model: td?.model || rc?.model || info.model || '',
      worktree: td?.worktreeId || info.worktree || ''
    }
    d.agent = inferAgent(d.agent, d.model)
    d.status = execution(d)
    if (!w && ['执行中', '已派发', '等待输入'].includes(d.status)) d.status = '待核对'
    const {item, goal, member} = info
    if (live(d)) { running++; goal.running++; member.running++ }
    if (['待核对', '执行失败', '等待输入'].includes(d.status) || stalled.has(id)) { goal.issues++; member.issues++ }
    if (d.status === '已派发') triggers.push({
      kind: '已派发', role: item.role, project: item.project,
      title: goal.title, why: '#' + item.n + ' · 等待执行状态'
    })
    const rel = d.follow ? '接续' : d.retry ? '重试' : d.parent ? '子派发' : ''
    const hist = (td?.sessionId && sessionHistoryById.get(td.sessionId)) ||
      (d.worktree && sessionHistoryByWorkspace.get(d.worktree)) || null
    const nodeTokens = (hist?.totalTokens > 0 ? hist.totalTokens : 0) || td?.tokens || 0
    const nodeTokenSource = hist?.totalTokens > 0 ? 'exact' : (td?.tokenSource || '')
    const node = {
      id, run: d.run, task: d.task, rel, from: d.follow || d.retry || d.parent,
      start: d.start, end: d.end, status: d.status, rawState: d.state || '',
      agent: d.agent, model: d.model, worktree: d.worktree,
      tokens: nodeTokens, tokenSource: nodeTokenSource,
      stalled: stalled.has(id),
      waitingPerm: Boolean(d.attention)
    }
    item.dispatches.push(node)
    goal.at = Math.max(goal.at, d.start, d.end)
    for (const [at, text] of [[d.start, (rel || '派发') + '开始'], [d.end, '派发结束']]) {
      if (at) events.push({at, text, role: item.role, project: item.project, n: item.n, key: goal.key, id})
    }
  }
  for (const [id, d] of native) {
    if (byDispatch.has(id) || execution(d) === '已结束') continue
    if (execution(d) === '执行失败' && input.recovered?.has(id)) continue
    const td = telDispatches.get(id)
    const rc = receiptByDispatch.get(id)
    const wt = d.worktree || td?.worktreeId || ''
    const itemNum = rc?.item || 0
    // Skip historical settled/released failed workers with no live state
    if (execution(d) === '执行失败' && !liveState(d) &&
        (d.detail === 'settled' || d.terminalState === 'released')) {
      continue
    }
    const m = members.get(d.botId) || (rc ? [...members.values()].find(x => x.name === rc.bot) : null)
    if (m && liveState(d)) { m.running++; running++ }
    unassigned.push({
      id: id.slice(-10), fullId: id, status: execution(d),
      role: m?.name || rc?.bot || '', project: m?.project || '',
      agent: inferAgent(d.agent || td?.agent || rc?.agent, d.model || td?.model || rc?.model),
      model: d.model || td?.model || rc?.model || '',
      worktree: wt,
      item: itemNum
    })
  }

  // Index managed CLI events by dispatch ID and item number for exact token & agent attribution
  const eventsByDispatch = new Map(), eventsByItem = new Map()
  for (const ev of modelEvents) {
    if (ev.scope === 'synthetic') continue
    if (ev.item) {
      if (!eventsByItem.has(ev.item)) eventsByItem.set(ev.item, [])
      eventsByItem.get(ev.item).push(ev)
    }
    for (const r of ev.results || []) {
      if (r.dispatch) {
        if (!eventsByDispatch.has(r.dispatch)) eventsByDispatch.set(r.dispatch, [])
        eventsByDispatch.get(r.dispatch).push({ev, r})
      }
    }
  }

  for (const g of goals.values()) {
    g.items.sort((a, b) => a.n - b.n)
    for (const item of g.items) {
      const rows = item.dispatches
      rows.sort((a, b) => (a.start || Infinity) - (b.start || Infinity))
      if (rows.some(d => d.from)) {
        const byId = new Map(rows.map(d => [d.id, d]))
        item.dispatches = []
        for (const d of rows) {
          const chain = []
          for (let node = d; node && byId.delete(node.id); node = byId.get(node.from)) chain.push(node)
          item.dispatches.push(...chain.reverse())
        }
      }
    }
    // Compute per-goal agents, models, token usage, rework rounds, and elapsed duration
    const agentMap = new Map()
    const seenSessions = new Set()
    let totalTokens = 0, exactTokens = 0, contextTokens = 0, workerCount = 0
    let maxRework = 0, failedDispatches = 0
    let earliestAt = Infinity, latestAt = 0
    const stageCounts = new Map()
    const addAgent = (agent, model, tok = 0) => {
      const ag = inferAgent(agent, model) || 'unknown'
      const key = ag + '::' + (model || '')
      const cur = agentMap.get(key) || {agent: ag, model: model || '', calls: 0, tokens: 0}
      cur.calls++
      cur.tokens += tok
      agentMap.set(key, cur)
    }
    for (const item of g.items) {
      if (item.at) { earliestAt = Math.min(earliestAt, item.at); latestAt = Math.max(latestAt, item.at) }
      if (item.closedAt) latestAt = Math.max(latestAt, item.closedAt)
      const rm = /-R(\d+)$/.exec(item.stage || '')
      if (rm) maxRework = Math.max(maxRework, Number(rm[1]))
      if (item.stage) {
        const baseStage = item.project + '/' + item.stage.replace(/-R\d+$/, '')
        stageCounts.set(baseStage, (stageCounts.get(baseStage) || 0) + 1)
      }
      for (const d of item.dispatches) {
        workerCount++
        if (d.start) earliestAt = Math.min(earliestAt, d.start)
        if (d.end) latestAt = Math.max(latestAt, d.end)
        if (d.status === '执行失败' || d.rel === '重试') failedDispatches++
        const td = telDispatches.get(d.id)
        const hist = (td?.sessionId && sessionHistoryById.get(td.sessionId)) ||
          (d.worktree && sessionHistoryByWorkspace.get(d.worktree)) || null
        const sessKey = hist?.sessionId || td?.sessionId || ''
        let tok = 0
        if (hist?.totalTokens > 0 && (!sessKey || !seenSessions.has(sessKey))) {
          if (sessKey) seenSessions.add(sessKey)
          tok = hist.totalTokens
          exactTokens += tok
          totalTokens += tok
        } else if (td?.tokens && (!sessKey || !seenSessions.has(sessKey))) {
          if (sessKey) seenSessions.add(sessKey)
          tok = td.tokens
          if (td.tokenSource === 'usage') exactTokens += tok
          else contextTokens += tok
          totalTokens += tok
        }
        if (d.agent || d.model) addAgent(d.agent, d.model, tok)
        for (const {r} of eventsByDispatch.get(d.id) || []) {
          if (r.tokens) { exactTokens += r.tokens; totalTokens += r.tokens }
          if (!d.agent && !d.model && (r.agent || r.model)) addAgent(r.agent, r.model, r.tokens || 0)
        }
      }
      for (const ev of eventsByItem.get(item.n) || []) {
        for (const r of ev.results || []) {
          if (r.dispatch) continue
          if (r.tokens) { exactTokens += r.tokens; totalTokens += r.tokens }
          if (r.agent || r.model) addAgent(r.agent, r.model, r.tokens || 0)
        }
      }
    }
    const extraStageRounds = Math.max(0, ...[...stageCounts.values()].map(v => v - 1))
    g.reworkRounds = Math.max(maxRework, extraStageRounds, failedDispatches)
    g.durationMs = earliestAt < Infinity && latestAt > earliestAt ? latestAt - earliestAt : 0
    g.agents = [...agentMap.values()].sort((a, b) => b.calls - a.calls)
    g.tokens = totalTokens
    g.tokenSource = exactTokens && contextTokens ? 'mixed' : exactTokens ? 'exact' : contextTokens ? 'context' : 'none'
    g.workerCount = workerCount

    g.snapshotBehind = !!g.asOf && g.asOf < g.at
    if (g.running) g.closed = false
    const waits = g.items.filter(i => !i.stale && i.status === '等待回执')
    g.status = g.decisions ? '等我决定' : g.running ? '执行中' : g.issues ? '需核对' :
      g.closed ? '已关单' : waits.length ? '等待回执' : '推进中'
    g.next = g.decisions ? '请在原单处理本人待决事项' : waits.length ?
      waits.map(i => i.role + ' #' + i.n).join('、') + ' 等回执' :
      g.closed ? '已完成闭环' : '后续以原单为准'
    if (g.closed) continue
    for (const i of waits) triggers.push({
      kind: '条件触发', role: i.role, project: i.project, title: g.title,
      why: '#' + i.n + ' · 收到对应回复后可接续'
    })
    for (const team of teams.filter(t => g.projects.includes(t.code))) {
      const branch = g.items.filter(i => i.project === team.code)
      for (const [stage, deps] of Object.entries(team.depends_on)) {
        if (!deps.length || !team.stages[stage] || branch.some(i => i.stage === stage)) continue
        if (!branch.some(i => deps.includes(i.stage))) continue
        triggers.push({
          kind: '条件触发', role: team.stages[stage], project: team.code, title: g.title,
          why: stage + ' · 岗位规则，若本单包含此阶段，需 ' + deps.join('、') + ' 验收通过后再派发'
        })
      }
    }
  }
  addPlans(triggers, bindings, plans, members, now)
  for (const m of members.values()) {
    triggers.push({
      kind: m.verified && !m.paused ? '消息唤醒' : '未核实', role: m.name, project: m.project,
      title: '消息或委派', why: !m.verified ? '岗位未核实' : m.paused ? 'Bot 已暂停，接续能力待核实' : '收到请求后可能响应，未确认具体任务'
    })
  }
  const sorted = [...goals.values()].sort((a, b) => Number(a.closed) - Number(b.closed) ||
    b.decisions - a.decisions || b.running - a.running || b.issues - a.issues || b.at - a.at)
  const people = [...members.values()]
  const botCoverage = people.filter(m => m.bot && !m.bot.uncertain).length
  const botsRunning = people.filter(m => m.bot?.working).length
  const botsWaiting = people.filter(m => m.bot?.waiting).length

  // --- View A: Static Company Org Overview ---
  const projectTeams = teams.filter(t => t.code !== 'HQ')
  const hqMember = people.find(m => m.project === 'HQ') || null
  const org = {
    counts: {
      bots: people.length,
      projects: projectTeams.length,
      privateProjects: projectTeams.filter(t => t.visibility !== 'public').length,
      publicProjects: projectTeams.filter(t => t.visibility === 'public').length,
      groups: teams.length,
      strategicGoals: strategicGoals.length
    },
    quota: mergedQuota,
    hq: hq ? {
      code: 'HQ', name: hq.name, group: hq.group || '公司经营管理群', lead: hqMember
    } : null,
    projects: projectTeams.map(t => ({
      code: t.code, name: t.name, kind: t.kind || 'general', visibility: t.visibility || 'private',
      repo: t.repo || '', group: t.group || t.name + ' 项目群', lead: t.lead,
      description: t.description || '',
      members: people.filter(m => m.project === t.code)
    })),
    strategicGoals
  }

  // --- View B: Completed Goals & Token / Agent Summary ---
  const allClosed = sorted.filter(g => g.closed && !g.items.every(i => i.rawStatus === 'canceled' || i.rawStatus === 'cancelled'))
  const completedGoals = []
  const excludedClosed = []
  for (const g of allClosed) {
    const kind = classifyGoal(g)
    const entry = {
      key: g.key, root: g.root || 0, title: g.title, projects: g.projects, owner: g.owner || '',
      at: g.closedAt || g.at, itemsCount: g.items.length, workerCount: g.workerCount,
      agents: g.agents, tokens: g.tokens, tokenSource: g.tokenSource,
      reworkRounds: g.reworkRounds || 0, durationMs: g.durationMs || 0,
      strategic: g.strategic || g.key.startsWith('GOAL-') || g.key.startsWith('CROSS-'),
      kind,
      items: g.items.map(i => ({n: i.n, role: i.role, project: i.project, stage: i.stage, status: i.status, dispatches: i.dispatches}))
    }
    if (kind === 'goal') completedGoals.push(entry)
    else excludedClosed.push(entry)
  }
  const agentTotals = new Map()
  const projectTokens = new Map()
  let completedTotalTokens = 0
  let firstPassCount = 0
  for (const g of completedGoals) {
    completedTotalTokens += g.tokens
    if (g.reworkRounds === 0) firstPassCount++
    for (const ag of g.agents) {
      const cur = agentTotals.get(ag.agent) || {agent: ag.agent, calls: 0, tokens: 0, models: new Set()}
      cur.calls += ag.calls
      cur.tokens += ag.tokens
      if (ag.model) cur.models.add(ag.model)
      agentTotals.set(ag.agent, cur)
    }
    // Attribute goal tokens to projects by item dispatch tokens (fallback equal split across non-HQ projects)
    const perProj = new Map()
    let attributed = 0
    for (const item of g.items) {
      const pCode = item.project || 'HQ'
      let t = 0
      for (const d of item.dispatches || []) t += d.tokens || 0
      if (t > 0) {
        perProj.set(pCode, (perProj.get(pCode) || 0) + t)
        attributed += t
      }
    }
    if (attributed > 0) {
      for (const [code, tok] of perProj) projectTokens.set(code, (projectTokens.get(code) || 0) + tok)
    } else if (g.tokens > 0) {
      const targets = g.projects.filter(c => c !== 'HQ')
      const shareList = targets.length ? targets : g.projects
      const share = Math.round(g.tokens / Math.max(1, shareList.length))
      for (const code of shareList) projectTokens.set(code, (projectTokens.get(code) || 0) + share)
    }
  }
  const breakdownTotal = [...projectTokens.values()].reduce((sum, v) => sum + v, 0)
  const productTotal = [...projectTokens.entries()]
    .filter(([code]) => code !== 'HQ')
    .reduce((sum, [, v]) => sum + v, 0)
  const formatPct = (tokens, denom) => {
    if (!tokens || !denom) return 0
    const raw = (tokens / denom) * 100
    return raw >= 1 ? Math.round(raw) : Math.max(0.1, Math.round(raw * 10) / 10)
  }
  const projectBreakdown = [...projectTokens.entries()]
    .map(([code, tokens]) => ({
      code, name: teams.find(t => t.code === code)?.name || code, tokens,
      pct: formatPct(tokens, breakdownTotal),
      productPct: code === 'HQ' ? 0 : formatPct(tokens, productTotal)
    }))
    .filter(x => x.tokens > 0)
    .sort((a, b) => b.tokens - a.tokens)
  const completed = {
    total: completedGoals.length,
    totalTokens: completedTotalTokens,
    firstPassRate: completedGoals.length ? Math.round((firstPassCount / completedGoals.length) * 100) : null,
    projectBreakdown,
    agents: [...agentTotals.values()].map(a => ({...a, models: [...a.models]})).sort((a, b) => b.calls - a.calls),
    goals: completedGoals,
    excluded: excludedClosed
  }

  // --- View C: Live Running Graph (ONLY active/stalled/failed bots & works!) + Active Goals ---
  const liveWorks = []
  const activeBotNames = new Set()
  for (const g of sorted) {
    for (const item of g.items) {
      const hasNewerActive = item.dispatches.some(x => ['执行中', '已派发', '等待输入', '已结束'].includes(x.status))
      for (const d of item.dispatches) {
        if (!['执行中', '已派发', '等待输入', '执行失败', '待核对'].includes(d.status) && !d.stalled) continue
        if (item.rawStatus === 'done' && (d.status === '待核对' || d.status === '执行失败')) continue
        // Hide superseded failed/stopped dispatches once the same item has been handed off to a newer dispatch.
        if (d.status === '执行失败' && hasNewerActive && item.dispatches.at(-1)?.id !== d.id) continue
        activeBotNames.add(item.role)
        liveWorks.push({
          id: d.id, item: item.n, title: item.title || g.title, goalKey: g.key, goalTitle: g.title,
          bot: item.role, project: item.project, stage: item.stage,
          agent: d.agent || members.get(config.roles.find(r => r.name === item.role)?.id)?.agent || '',
          model: d.model || '', status: d.waitingPerm ? '待你点允许' : d.status, stalled: d.stalled,
          waitingPerm: !!d.waitingPerm,
          start: d.start, worktree: d.worktree || '', chatId: item.chatId || '',
          canStop: ['执行中', '已派发', '等待输入'].includes(d.status) || !!d.waitingPerm,
          canHandoff: true
        })
      }
    }
  }
  for (const u of unassigned) {
    if (u.role) activeBotNames.add(u.role)
    liveWorks.push({
      id: u.fullId || u.id, item: u.item || 0, title: u.item ? '#' + u.item + ' 任务' : '独立 Worker · ' + u.id,
      goalKey: '', goalTitle: '', bot: u.role || '未归属', project: u.project || '', stage: '',
      agent: u.agent || '', model: u.model || '', status: u.status, stalled: false,
      start: 0, worktree: u.worktree || '',
      canStop: ['执行中', '已派发', '等待输入'].includes(u.status),
      canHandoff: Boolean(u.item > 0 || (u.worktree && u.worktree.includes('::')))
    })
  }
  const activeBots = []
  for (const m of people) {
    const isWorking = Boolean(m.bot?.working || m.bot?.waiting || m.bot?.failed || m.running > 0 || m.needs > 0 || activeBotNames.has(m.name) || /活跃|人工/.test(m.session))
    if (!isWorking) continue
    const myWorks = liveWorks.filter(w => w.bot === m.name)
    const status = m.bot?.failed ? (m.bot.failedReason || '执行异常') :
      m.bot?.working ? 'Bot 运行中' :
      m.running > 0 ? 'Worker 执行中' :
      m.bot?.waiting ? 'Bot 待输入' :
      m.needs > 0 ? '等我决定' :
      myWorks.some(w => w.status === '执行失败') ? 'Worker 失败' :
      myWorks.length ? myWorks[0].status : m.session
    const fallbackChatId = myWorks.find(w => w.chatId)?.chatId || ''
    activeBots.push({
      name: m.name, project: m.project, roleLabel: m.roleLabel,
      agent: m.agent || 'codex', model: m.model || '', effort: m.effort || '',
      paused: !!m.paused, status, failed: !!m.bot?.failed, failedReason: m.bot?.failedReason || '',
      workingChats: m.bot?.working || 0, waitingChats: m.bot?.waiting || 0,
      runningWorkers: m.running, dispatches: myWorks.map(w => w.id),
      activeChatId: m.activeChatId || fallbackChatId
    })
  }
  const botMap = new Map(activeBots.map(b => [b.name, b]))
  const codexExhausted = mergedQuota?.codex?.remaining != null && mergedQuota.codex.remaining <= 5
  const unclosedCandidates = new Set()

  function summarizeBlocker(works, goalObj) {
    const permWork = works.find(w => w.waitingPerm || w.status === '待你点允许')
    if (permWork) {
      return {
        severity: 'bad',
        text: `卡在 ${permWork.bot}${permWork.item ? ' #' + permWork.item : ''} · Worker 等待你点「允许」`,
        workId: permWork.id, bot: permWork.bot
      }
    }
    const failedBotWork = works.find(w => botMap.get(w.bot)?.failed || w.status === '执行失败')
    if (failedBotWork) {
      const reason = botMap.get(failedBotWork.bot)?.failedReason || (codexExhausted && failedBotWork.agent === 'codex' ? 'Codex 额度耗尽' : 'Worker 异常')
      return {
        severity: 'bad',
        text: `卡在 ${failedBotWork.bot}${failedBotWork.item ? ' #' + failedBotWork.item : ''} · ${reason}`,
        workId: failedBotWork.id, bot: failedBotWork.bot
      }
    }
    const stalledOrExhausted = works.find(w => w.stalled || (codexExhausted && w.agent === 'codex'))
    if (stalledOrExhausted) {
      const reason = codexExhausted && stalledOrExhausted.agent === 'codex' ? 'Codex 额度耗尽，待转交 AGY' : '长时间无进展，建议核对'
      return {
        severity: 'warn',
        text: `${stalledOrExhausted.bot}${stalledOrExhausted.item ? ' #' + stalledOrExhausted.item : ''} · ${reason}`,
        workId: stalledOrExhausted.id, bot: stalledOrExhausted.bot
      }
    }
    if (goalObj?.decisions > 0) {
      return {severity: 'warn', text: `待你决定（${goalObj.decisions} 项）`, workId: '', bot: goalObj.owner || ''}
    }
    const runningWork = works.find(w => w.status === '执行中' || w.status === '已派发')
    if (runningWork) {
      return {
        severity: 'good',
        text: `${runningWork.bot}${runningWork.item ? ' #' + runningWork.item : ''} 正在执行 (${runningWork.model || runningWork.agent || 'Worker'})`,
        workId: runningWork.id, bot: runningWork.bot
      }
    }
    // Session-level (chatId) isolation: only mark active when THIS task's own chat is working
    const workingItem = (goalObj?.items || []).find(i => !closed(i.rawStatus) && i.chatId && workingChatBot.has(i.chatId))
    if (workingItem) {
      const botName = workingChatBot.get(workingItem.chatId) || workingItem.role || goalObj.owner || ''
      return {
        severity: 'good',
        text: `${botName} 正在处理 / 交接中`,
        workId: '', bot: botName
      }
    }
    const UNCLOSED_GRACE_MS = 15 * 60_000
    const LIVE_OR_UNCERTAIN = new Set(['working', 'dispatched', 'queued', 'pending', 'running', 'starting'])
    const LIVE_STATUS_LABELS = new Set(['执行中', '已派发', '等待输入', '待核对'])
    const openInProgress = (goalObj?.items || []).find(i => {
      if (i.rawStatus !== 'in_progress' || i.hasAutomation) return false
      if (!Array.isArray(i.dispatches) || i.dispatches.length === 0) return false
      if (i.dispatches.some(d => LIVE_OR_UNCERTAIN.has(d.rawState) || LIVE_STATUS_LABELS.has(d.status))) return false
      const last = i.dispatches.at(-1)
      return last && (last.rawState === 'completed' || last.rawState === 'succeeded')
    })
    if (works.length === 0 && openInProgress) {
      const lastDispatch = openInProgress.dispatches.at(-1)
      const lastAt = Math.max(openInProgress.at || 0, lastDispatch?.end || 0, lastDispatch?.start || 0)
      if (lastAt > 0 && now - lastAt >= UNCLOSED_GRACE_MS) {
        const candKey = `${goalObj.key}:${openInProgress.n || goalObj.root || 0}`
        unclosedCandidates.add(candKey)
        if (!confirmedUnclosed || confirmedUnclosed.has(candKey)) {
          return {
            severity: 'warn',
            likelyUnclosed: true,
            item: openInProgress.n || goalObj?.root || 0,
            text: '0 活跃 Work · 末位 Worker 已完成超 15 分钟且会话休眠，请核对是否关单',
            workId: '', bot: openInProgress.role || goalObj.owner || ''
          }
        }
      }
      return {
        severity: 'muted',
        text: goalObj?.next && goalObj.next !== '后续以原单为准' ? goalObj.next : '等待项目侧验收 / 推进',
        workId: '', bot: openInProgress.role || goalObj.owner || ''
      }
    }
    return {severity: 'muted', text: goalObj?.next || '等待项目侧推进', workId: '', bot: ''}
  }

  // Active in-progress business goals for Live view
  const pausedMap = pausedTasks?.tasks && typeof pausedTasks.tasks === 'object' ? pausedTasks.tasks : {}
  const liveGoals = []
  for (const g of sorted) {
    if (g.closed) continue
    if (classifyGoal(g) !== 'goal') continue
    const gWorks = liveWorks.filter(w => w.goalKey === g.key)
    const doneItems = g.items.filter(i => i.rawStatus === 'done').length
    const blocker = summarizeBlocker(gWorks, g)
    const itemNumbers = [...new Set(g.items.map(i => i.n).filter(n => Number.isSafeInteger(n) && n > 0))]
    const taskBots = [...new Set([...g.items.map(i => i.role), ...gWorks.map(w => w.bot)].filter(b => b && b !== '未归属'))]
    const activeBotsCount = taskBots.filter(b => botMap.has(b)).length
    const pauseEntry = pausedMap[g.key] || Object.values(pausedMap).find(e => Array.isArray(e?.items) && e.items.some(n => itemNumbers.includes(n))) || null
    if (pauseEntry?.state === 'stopped') continue
    const resumeWorks = gWorks.map(w => ({
      id: w.id, bot: w.bot, item: w.item || 0, agent: w.agent || '', worktree: w.worktree || ''
    }))
    const seenResumeItems = new Set(resumeWorks.map(w => w.item).filter(Boolean))
    for (const item of g.items) {
      if (closed(item.rawStatus) || item.stale || seenResumeItems.has(item.n)) continue
      const memberAgent = members.get(config.roles.find(r => r.name === item.role)?.id)?.agent || ''
      const lastDispatch = item.dispatches.at(-1)
      if (lastDispatch) {
        if (['succeeded', 'completed'].includes(lastDispatch.rawState)) continue
        seenResumeItems.add(item.n)
        resumeWorks.push({
          id: lastDispatch.id || '',
          bot: item.role || '',
          item: item.n || 0,
          agent: lastDispatch.agent || memberAgent,
          worktree: lastDispatch.worktree || ''
        })
      } else if (/^(?:DEV|QA)(?:-R\d+)?$/.test(item.stage || '') && ['in_progress', 'working', 'planned'].includes(item.rawStatus)) {
        seenResumeItems.add(item.n)
        resumeWorks.push({
          id: '',
          bot: item.role || '',
          item: item.n || 0,
          agent: memberAgent,
          worktree: ''
        })
      }
    }
    liveGoals.push({
      key: g.key, root: g.root || 0, title: g.title, projects: g.projects, owner: g.owner || '',
      status: pauseEntry ? '已暂停' : g.status,
      strategic: g.strategic || g.key.startsWith('GOAL-') || g.key.startsWith('CROSS-'),
      doneItems, totalItems: g.items.length,
      runningWorks: gWorks.length, reworkRounds: g.reworkRounds || 0,
      tokens: g.tokens || 0, blocker,
      bots: taskBots,
      activeBotsCount,
      itemNumbers,
      likelyUnclosed: Boolean(blocker?.likelyUnclosed),
      closeTarget: blocker?.likelyUnclosed ? {bot: blocker.bot || g.owner || '', item: blocker.item || g.root || 0} : null,
      paused: Boolean(pauseEntry),
      pauseState: pauseEntry?.state || '',
      pauseReason: pauseEntry?.reason || '',
      workIds: gWorks.map(w => w.id),
      resumeWorks
    })
  }

  // Enrich strategicGoals in Org view with real-time blocker radar, tokens, quality & attached live works
  const enrichedStrategic = strategicGoals.map(sg => {
    const taskNums = new Set((sg.project_tasks || []).map(t => t.item).filter(Boolean))
    if (sg.hq_item) taskNums.add(sg.hq_item)
    const allMatched = sorted.filter(g =>
      g.key === sg.key || (sg.hq_item && g.root === sg.hq_item) || g.items.some(i => taskNums.has(i.n))
    )
    const activeMatched = allMatched.filter(g => !g.closed)
    const matchedKeys = new Set(activeMatched.map(g => g.key))
    const matchedWorks = liveWorks.filter(w => matchedKeys.has(w.goalKey) || taskNums.has(w.item))
    const blocker = sg.status === 'active'
      ? summarizeBlocker(matchedWorks, activeMatched[0] || null)
      : null
    const reworkTotal = allMatched.reduce((sum, g) => sum + (g.reworkRounds || 0), 0)
    const tokensTotal = allMatched.reduce((sum, g) => sum + (g.tokens || 0), 0)
    return {...sg, blocker, activeWorkCount: matchedWorks.length, reworkTotal, tokensTotal}
  })

  // Fleet agent distribution (accurate across all 18 bots including HQ Commander)
  const fleetCodex = people.filter(m => (m.agent || 'codex') === 'codex').length
  const fleetAgy = people.filter(m => m.agent === 'antigravity').length
  org.fleet = {
    total: people.length,
    codex: fleetCodex,
    antigravity: fleetAgy,
    allAgy: people.length > 0 && fleetCodex === 0 && fleetAgy === people.length
  }

  // Attach GitHub PR/CI signals & CEO-level portfolio metrics to Org projects
  const ghByName = snapshot?.projects || {}
  const breakdownByCode = new Map(projectBreakdown.map(b => [b.code, b]))
  org.projects = org.projects.map(p => {
    const pCompleted = completedGoals.filter(g => g.projects.includes(p.code))
    const pActive = liveGoals.filter(g => g.projects.includes(p.code))
    const pWorks = liveWorks.filter(w => w.project === p.code)
    const bd = breakdownByCode.get(p.code)
    return {
      ...p,
      github: ghByName[p.name] || null,
      metrics: {
        completedGoals: pCompleted.length,
        activeGoals: pActive.length,
        liveWorks: pWorks.length,
        tokens: bd?.tokens || 0,
        tokenPct: bd?.productPct ?? bd?.pct ?? 0,
        codexBots: p.members.filter(m => (m.agent || 'codex') === 'codex').length,
        agyBots: p.members.filter(m => m.agent === 'antigravity').length
      }
    }
  })
  org.strategicGoals = enrichedStrategic

  const waitingPermissions = [
    ...liveWorks.filter(w => w.waitingPerm || w.status === '待你点允许').map(w => ({
      kind: 'worker', bot: w.bot, item: w.item || 0, workId: w.id, worktree: w.worktree || '', chatId: w.chatId || '', title: w.title
    })),
    ...activeBots.filter(b => b.status === 'Bot 待输入' || b.status === '需人工操作').map(b => ({
      kind: 'bot', bot: b.name, item: 0, workId: '', worktree: '', chatId: b.activeChatId || '', title: b.name + ' 主聊天等待审批/输入'
    }))
  ]

  const liveGraph = {
    bots: activeBots,
    works: liveWorks,
    goals: liveGoals,
    waitingPermissions,
    edges: liveWorks.map(w => ({from: w.bot, to: w.id, status: w.status, stalled: w.stalled})),
    idleBotsCount: Math.max(0, people.length - activeBots.length)
  }

  return {
    at: now,
    teams: teams.map(t => ({code: t.code, name: t.name, lead: t.lead})),
    members: people,
    botsRunning, botsWaiting, botCoverage,
    goals: sorted, triggers, events: events.sort((a, b) => b.at - a.at).slice(0, 250),
    decisions, unassigned, unassignedWorkspaces: host?.unassigned || 0, running,
    org, completed, live: liveGraph, pausedTasks: pausedTasks || {tasks: {}},
    unclosedCandidates: [...unclosedCandidates]
  }
}

export function liveState(row) { return execution(row) === '执行中' }

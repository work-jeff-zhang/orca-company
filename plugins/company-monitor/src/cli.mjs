import {execFile} from 'node:child_process'
import {promisify} from 'node:util'
import {homedir} from 'node:os'
import {join, isAbsolute} from 'node:path'
import {label, ref, local, time, requireData} from './safe.mjs'
import {mailboxLimit} from './messages.mjs'

const execute = promisify(execFile)
const commands = {
  roster: ['bot', 'list'],
  messages: ['orchestration', 'inbox', '--full', '--limit', String(mailboxLimit), '--environment', 'local'],
  botRuns: ['worktree', 'ps', '--limit', '200'],
  workers: ['orchestration', 'worker-list', '--full', '--environment', 'local'],
  plans: ['automations', 'list'],
  accounts: ['account', 'list']
}

export function argsFor(kind, name, cursor) {
  if (kind === 'attempt' || kind === 'tasks') {
    const attempt = kind === 'attempt'
    requireData(typeof name === 'string' && (attempt ? /^ctx_[\w-]{1,120}$/ : /^run_[\w-]{1,120}$/).test(name))
    return ['orchestration', attempt ? 'worker-show' : 'task-list', attempt ? '--dispatch' : '--run', name, '--full', '--environment', 'local', '--json']
  }
  if (kind === 'items') {
    requireData(/^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(name))
    if (cursor) requireData(/^[A-Za-z0-9+/=_.:-]{1,2048}$/.test(cursor))
    return ['bot', 'item', 'list', '--bot', name, '--limit', '100', '--all', ...(cursor ? ['--cursor', cursor] : []), '--json']
  }
  requireData(Object.hasOwn(commands, kind))
  return [...commands[kind], '--json']
}

export async function query(kind, name, cursor, signal) {
  const bin = process.env.ORCA_CLI_COMMAND || join(homedir(), '.local/bin/orca')
  requireData(isAbsolute(bin))
  const {stdout} = await execute(bin, argsFor(kind, name, cursor), {
    timeout: 5000, maxBuffer: (['botRuns', 'messages'].includes(kind) ? 6 : 2) * 1024 * 1024, shell: false, signal, encoding: 'utf8'
  })
  const reply = JSON.parse(stdout)
  requireData(reply.ok !== false && reply.result && typeof reply.result === 'object')
  return reply.result
}

export async function openCompanyPanel() {
  const bin = process.env.ORCA_CLI_COMMAND || join(homedir(), '.local/bin/orca')
  requireData(isAbsolute(bin))
  try {
    const {stdout} = await execute(bin, ['plugin', 'open', 'local.company-monitor', '--panel', 'overview', '--environment', 'local', '--json'],
      {timeout: 6500, maxBuffer: 65536, shell: false, encoding: 'utf8'})
    requireData(JSON.parse(stdout).ok === true)
  } catch {
    throw new Error('无法打开公司运行，请在 Orca 工作区右侧栏查看。')
  }
}

export function botRunsOf(data, config) {
  requireData(Array.isArray(data.worktrees))
  const homes = data.worktrees.filter(w => w.hostId === 'local' && !w.server && w.botHome === true)
  const list = []
  for (const role of config.roles) {
    const rows = homes.filter(w => w.bot === role.name)
    const home = rows[0]
    if (rows.length !== 1 || home.workspaceKind !== 'folder-workspace' ||
        home.path !== join(homedir(), '.orca', 'bots', role.folder) || !Array.isArray(home.agents)) continue
    const chats = new Map()
    let uncertain = false
    let failedReason = ''
    for (const a of home.agents) {
      if (a.parentPaneKey || a.taskTitle || a.address?.startsWith('term_')) continue
      const id = ref(a.address)
      if (!id.startsWith('orca_session_id:') || !['working', 'blocked', 'waiting', 'done'].includes(a.state) ||
          (a.interrupted && a.state === 'working')) { uncertain = true; continue }
      if (chats.has(id) && chats.get(id)?.state !== a.state) {
        uncertain = true
        chats.set(id, null)
        continue
      }
      const failed = a.mainAgent?.outcome === 'failure' || home.sidebarStatus === 'failed'
      if (failed && typeof a.prompt === 'string' && /usage limit|额度/i.test(a.prompt)) {
        failedReason = '额度耗尽'
      } else if (failed && !failedReason) {
        failedReason = '最近执行失败'
      }
      chats.set(id, {
        id, state: a.state, at: time(a.stateStartedAt),
        agentType: ref(a.agentType), failed
      })
    }
    list.push({id: role.id, chats: [...chats.values()].filter(Boolean), uncertain, failedReason})
  }
  return {list, partial: !!data.truncated || data.totalCount > data.worktrees.length}
}

export function quotaFromAccounts(data, nowMs = Date.now()) {
  const rl = data?.rateLimits
  if (!rl || typeof rl !== 'object') return {}
  const out = {}
  const toIso = ms => Number.isFinite(ms) && ms > 0 ? new Date(ms).toISOString() : ''
  const toRem = used => typeof used === 'number' && Number.isFinite(used) ? Math.max(0, Math.round((100 - used) * 100) / 100) : null
  const toStatus = rem => rem == null ? '未知' : rem <= 5 ? '暂停调用' : rem <= 20 ? '偏低' : '正常'
  const annotate = (w, defaultMins) => {
    const mins = Number(w.windowMinutes) > 0 ? Number(w.windowMinutes) : defaultMins
    const kind = mins <= 720 ? 'short' : 'long'
    const resetMs = Number(w.resetsAt)
    const minsLeft = Number.isFinite(resetMs) && resetMs > nowMs ? (resetMs - nowMs) / 60000 : null
    const timeRatio = minsLeft != null && minsLeft <= mins * 1.15 ? Math.min(1, Math.max(0, minsLeft / mins)) : 0.5
    const remaining = toRem(w.usedPercent)
    const pacing = remaining != null ? Math.round(((remaining / 100) / Math.max(timeRatio, 0.08)) * 100) / 100 : null
    return {window: label(w.id || `${mins} min`, 40), windowMinutes: mins, kind, remaining, reset: toIso(resetMs), pacing}
  }
  const summarize = (windows, updatedAt) => {
    const vals = windows.map(w => w.remaining).filter(v => v != null)
    const remaining = vals.length ? Math.min(...vals) : null
    const weekly = windows.find(w => w.kind === 'long') || windows[0] || null
    const short = windows.find(w => w.kind === 'short') || null
    const resets = windows.map(w => w.reset).filter(Boolean).sort()
    return {
      at: toIso(updatedAt), remaining,
      weeklyRemaining: weekly?.remaining ?? null,
      weeklyPacing: weekly?.pacing ?? null,
      weeklyReset: weekly?.reset || '',
      shortRemaining: short?.remaining ?? null,
      shortReset: short?.reset || '',
      reset: weekly?.reset || resets[0] || '',
      status: toStatus(remaining),
      windows, live: true
    }
  }

  if (rl.codex?.status === 'ok') {
    const windows = []
    for (const [key, w, defMins] of [['session', rl.codex.session, 300], ['weekly', rl.codex.weekly, 10080]]) {
      if (!w) continue
      windows.push(annotate({...w, id: w.windowMinutes ? `${w.windowMinutes} min` : key}, defMins))
    }
    out.codex = summarize(windows, rl.codex.updatedAt)
  }

  if (rl.antigravity?.status === 'ok') {
    const buckets = Array.isArray(rl.antigravity.buckets) ? rl.antigravity.buckets : []
    const gem = buckets.filter(b => typeof b?.id === 'string' && b.id.startsWith('gemini-'))
    if (gem.length) {
      out.antigravity = summarize(gem.map(b => annotate(b, b.id.includes('5h') ? 300 : 10080)), rl.antigravity.updatedAt)
    } else if (rl.antigravity.weekly || rl.antigravity.session) {
      const fallback = []
      if (rl.antigravity.session) fallback.push(annotate({...rl.antigravity.session, id: 'gemini-5h'}, 300))
      if (rl.antigravity.weekly) fallback.push(annotate({...rl.antigravity.weekly, id: 'gemini-weekly'}, 10080))
      out.antigravity = summarize(fallback, rl.antigravity.updatedAt)
    }
  }
  return out
}

export function rosterOf(data, config) {
  requireData(Array.isArray(data.bots))
  return config.roles.flatMap(role => {
    const match = data.bots.filter(b => local(b) && b.name === role.name)
    if (match.length !== 1 || match[0].id !== role.id) return []
    const b = match[0]
    return [{id: role.id, agent: ref(b.agent) || '', paused: b.paused === true, workspace: ref(b.workspaceId || b.worktreeId)}]
  })
}

function dispatch(row, link = false) {
  const id = ref(link ? row.ref : row.dispatchId)
  requireData(id)
  const provider = row.projection?.provider
  const agentName = ref(provider?.id) || label(typeof row.agent === 'string' ? row.agent : row.agent?.name, 30)
  const modelName = label(provider?.model || row.model, 80)
  const worktree = typeof row.resource?.worktreeId === 'string' ? row.resource.worktreeId :
    (typeof row.projection?.workspace?.id === 'string' ? row.projection.workspace.id : '')
  const rawState = ref(row.state || row.workerState || row.status || row.dispatchStatus)
  const activity = ref(row.projection?.stage?.activity)
  const detail = ref(row.projection?.stage?.detail)
  const projAttn = row.projection?.attention
  const projCats = Array.isArray(projAttn?.categories) ? projAttn.categories : []
  const rowAttn = Array.isArray(row.attention) ? row.attention : []
  const hasPermCategory = [...projCats, ...rowAttn].some(a => /blocked|question|permission|escalation/.test(String(a)))
  const attention = activity === 'blocked' || projAttn?.requiresAction === true || hasPermCategory
  return {
    id, run: ref(row.runId), task: ref(row.taskId),
    terminal: ref(row.terminal || row.terminalId || row.agentTerminalHandle),
    botId: ref(row.botId || row.bot?.botId), parent: ref(row.creatorDispatchId),
    latest: link ? ref(row.latest) : '', follow: ref(row.followUpOf), retry: ref(row.retryOf || row.retryOfDispatchId),
    state: rawState === 'ready' && activity === 'working' ? 'working'
      : rawState === 'ready' && activity === 'blocked' ? 'blocked'
      : rawState === 'ready' && activity === 'waiting'
        ? (projAttn?.requiresAction === false && !hasPermCategory ? (detail === 'input_accepted' ? 'working' : 'starting') : 'waiting')
      : rawState,
    activity,
    detail,
    terminalState: ref(row.terminalState || row.resource?.releaseState),
    outcome: ref(row.outcome || row.projection?.outcome), lost: row.stopReason === 'lost',
    settled: row.dispatchStatus === 'completed' && row.workerState === 'succeeded' &&
      row.projection?.outcome === 'succeeded' && row.projection?.attention?.requiresAction === false &&
      row.projection.host?.kind === 'local' && row.projection.dispatchId === id &&
      row.projection.taskId === row.taskId && row.projection.runId === row.runId,
    attention,
    start: time(row.startedAt), end: time(row.settledAt || row.completedAt),
    progress: time(row.lastActivityAt || row.projection?.evidence?.lastObservedAt),
    agent: agentName, model: modelName, worktree
  }
}

export function workersOf(data) {
  requireData(Array.isArray(data.workers))
  const rows = data.workers.filter(w => local(w) && (!w.projection?.host?.kind || w.projection.host.kind === 'local'))
  const list = rows.filter(w => ref(w.dispatchId)).map(w => dispatch(w))
  const scoped = !!data.scope?.source && data.scope.source !== 'all'
  return {
    list, partial: scoped || list.length !== rows.length || new Set(list.map(w => w.id)).size !== list.length ||
      !!(data.truncated || data.nextCursor || data.hasMore || data.page?.hasMore || data.page?.nextCursor)
  }
}

export function plansOf(data) {
  requireData(Array.isArray(data.automations))
  const rows = data.automations.filter(local)
  const list = rows.filter(a => ref(a.id)).map(a => ({
    id: ref(a.id), botId: ref(a.bot?.botId || a.botId), name: label(a.name),
    enabled: typeof a.enabled === 'boolean' ? a.enabled : null,
    next: time(a.nextRunAt), last: time(a.lastRunAt), zone: label(a.timezone, 45), scheduled: !!(a.schedule || a.rrule)
  }))
  return {list, partial: list.length !== rows.length || !!(data.truncated || data.nextCursor || data.hasMore)}
}

export function itemsOf(data, role) {
  requireData(Array.isArray(data.items) && (!data.botId || data.botId === role.id))
  const list = data.items.map(row => {
    const n = row.number
    requireData(row.owner?.botId === role.id && ref(row.uid) && Number.isSafeInteger(n) && n > 0 && Number.isSafeInteger(row.version))
    const status = ref(row.status).replaceAll('-', '_')
    const links = (row.links || []).filter(l => l.kind === 'dispatch' && ref(l.ref)).map(l => dispatch(l, true))
    const hasAutomation = (row.links || []).some(l => l.kind === 'automation')
    const rawChatId = typeof row.chat?.id === 'string' ? row.chat.id : ''
    const chatId = rawChatId && !rawChatId.startsWith('run:') ? ref(rawChatId) : ''
    return {
      n, uid: row.uid, version: row.version, closedAt: time(row.closedAt), title: label(row.title, 110), status, links, hasAutomation, chatId,
      project: role.project, role: role.name, owner: role.id, madeBy: ref(row.madeBy?.botId),
      needsOwner: status === 'needs_you' || (row.assignee?.kind === 'owner' && ['planned', 'in_progress', 'working', 'waiting'].includes(status)),
      updated: time(row.lastActivityAt || row.updatedAt || row.createdAt)
    }
  })
  requireData(new Set(list.map(x => x.uid)).size === list.length)
  return {list, next: data.nextCursor || '', partial: !!(data.truncated || data.hasMore || data.nextCursor)}
}

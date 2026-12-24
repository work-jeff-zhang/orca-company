import {readFile, readdir, lstat, realpath} from 'node:fs/promises'
import {join, resolve} from 'node:path'
import {homedir} from 'node:os'
import {isDeepStrictEqual} from 'node:util'
import {label, ref, requireData, time} from './safe.mjs'

export const ROOT = process.env.AI_COMPANY_ROOT || join(homedir(), 'personal-ai-company')

export async function loadPausedTasks(root = ROOT) {
  try {
    const data = await json(root, '.orca-hq-v4/managed/paused_tasks.json')
    return data && typeof data.tasks === 'object' ? data : {tasks: {}}
  } catch {
    return {tasks: {}}
  }
}

async function json(root, relative) {
  const file = resolve(root, relative)
  requireData(await realpath(file) === file)
  const info = await lstat(file)
  requireData(info.isFile() && info.size <= 4 * 1024 * 1024)
  return JSON.parse((await readFile(file, 'utf8')).replace(/^\uFEFF/, ''))
}

function roleLabel(team, name) {
  if (team.code === 'HQ') return '总部战略协调'
  if (team.lead === name) return '项目负责人'
  const stages = Object.entries(team.stages || {}).filter(([, who]) => who === name).map(([s]) => s)
  return stages.length ? stages.join(' / ') : '项目成员'
}

export function bind51(config, binding) {
  requireData(config.schema === '5.1' && isDeepStrictEqual(config.projects, binding.projects))
  const teams = [
    {
      code: 'HQ', name: '公司总部', lead: config.commander, members: [config.commander],
      stages: {}, depends_on: {}, group: config.group || '公司经营管理群',
      kind: 'hq', visibility: 'internal', repo: '', description: '总部战略目标、跨项目里程碑与红线治理'
    },
    ...config.projects.map(p => ({
      code: p.code, name: label(p.name), lead: p.lead, members: p.members,
      stages: p.stages, depends_on: p.depends_on || {},
      group: label(p.group || p.name + ' 项目群', 80),
      kind: ref(p.kind) || 'general',
      visibility: p.visibility === 'public' ? 'public' : 'private',
      repo: label(p.repo, 120),
      description: label(p.description, 160)
    }))
  ]
  const roles = teams.flatMap(t => t.members.map(name => ({
    name, project: t.code, id: ref(binding.ids[name]), folder: binding.folders[name],
    lead: t.lead === name, roleLabel: roleLabel(t, name)
  })))
  for (const field of ['name', 'id', 'folder']) {
    const ids = roles.map(r => r[field])
    requireData(ids.every(v => typeof v === 'string' && v && !/[\\/]/.test(v) && !['.', '..'].includes(v))
      && new Set(ids).size === roles.length)
  }
  requireData(Object.keys(binding.ids).length === roles.length && teams.every(t => t.members.includes(t.lead)))
  const modelPolicy = config.model_policy || {}
  return {teams, roles, modelPolicy}
}

export async function loadConfig(root = ROOT) {
  const [company, binding] = await Promise.all([json(root, 'orca-v4/company.json'), json(root, '.orca-hq-v4/binding.json')])
  return bind51(company, binding)
}

export async function loadSnapshot(root = ROOT) {
  const s = await json(root, 'ai-hq/00-公司管理中心/snapshot.json')
  requireData(s.schema === '5.1' && time(s.as_of) && Array.isArray(s.cross))
  const projects = {}
  for (const row of Array.isArray(s.projects) ? s.projects : []) {
    const gh = row?.evidence?.github
    if (!row?.name || !gh) continue
    projects[label(row.name, 80)] = {
      openPr: Number(gh.pulls?.open) || 0,
      reviewPr: Number(gh.pulls?.requested) || 0,
      stalePr: Number(gh.pulls?.stale) || 0,
      ciFailed: Number(gh.ci?.failed) || 0,
      ciFailedMain: Number(gh.ci?.failed_main) || 0,
      ciPending: Number(gh.ci?.pending) || 0,
      openIssues: Number(gh.issues?.open) || 0,
      releaseTag: label(gh.release?.tag, 40)
    }
  }
  return {
    at: time(s.as_of),
    cross: s.cross.map(row => ({
      key: ref(row.key), phase: label(row.phase, 40),
      items: Object.fromEntries(Object.entries(row.items).filter(([k, n]) => ref(k) && Number.isSafeInteger(n) && n > 0))
    })).filter(r => r.key && r.items.HQ),
    projects
  }
}

export function approvalRefs(data) {
  requireData(data.schema === '4.5' && Array.isArray(data.rows))
  const refs = [], seen = new Set()
  for (const row of data.rows) {
    if (!row.number) continue
    requireData(Number.isSafeInteger(row.number) && row.number > 0 && !seen.has(row.number))
    seen.add(row.number)
    if (row.drill !== false || !['contract', 'accept'].includes(row.stage) ||
        !/^CROSS-\d{8}-\d+$/.test(ref(row.key)) || !ref(row.uid) || !ref(row.bot)) continue
    refs.push({
      key: row.key, n: row.number, uid: row.uid, bot: row.bot,
      stage: row.stage === 'contract' ? '计划审批' : '验收审批'
    })
  }
  return refs
}

export async function loadApprovalRefs(root = ROOT) {
  return approvalRefs(await json(root, '.orca-hq-v4/managed/approvals.json'))
}

export async function loadPlanBindings(root = ROOT) {
  const plans = await json(root, 'orca-v4/automations.json')
  requireData(Array.isArray(plans))
  return plans.map(p => ({id: ref(p.id), botId: ref(p.bot?.botId), name: label(p.name)}))
    .filter(p => p.id && p.botId)
}

export async function loadModelState(root = ROOT) {
  try {
    const s = await json(root, '.orca-hq-v4/models/state.json')
    const quota = {}
    for (const [provider, q] of Object.entries(s.quota || {})) {
      const windows = Array.isArray(q?.windows) ? q.windows : []
      const vals = windows.map(w => w.remaining).filter(v => typeof v === 'number' && Number.isFinite(v))
      const remaining = vals.length ? Math.min(...vals) : null
      quota[provider] = {
        at: label(q?.at, 40),
        remaining,
        reset: label(windows[0]?.reset, 40),
        status: remaining == null ? '未知' : remaining <= 5 ? '暂停调用' : remaining <= 20 ? '偏低' : '正常',
        windows: windows.map(w => ({window: label(w.window, 40), remaining: w.remaining, reset: label(w.reset, 40)}))
      }
    }
    const events = (Array.isArray(s.events) ? s.events : []).map(e => ({
      at: time(e.at),
      bot: label(e.bot, 60),
      purpose: ref(e.purpose),
      kind: label(e.kind, 40),
      scope: ref(e.scope),
      status: label(e.status, 40),
      item: Number.isSafeInteger(e.item) ? e.item : 0,
      results: (Array.isArray(e.results) ? e.results : []).map(r => ({
        agent: ref(r.agent),
        model: label(r.model, 80),
        effort: ref(r.effort),
        ok: Boolean(r.ok),
        dispatch: ref(r.dispatch),
        tokens: typeof r.tokens?.total_tokens === 'number' ? r.tokens.total_tokens : 0
      }))
    }))
    return {quota, events}
  } catch {
    return {quota: {}, events: []}
  }
}

export async function loadWorkerReceipts(root = ROOT) {
  const dir = resolve(root, '.orca-hq-v4/models/workers')
  const byDispatch = new Map(), byItem = new Map()
  try {
    const files = await readdir(dir)
    for (const name of files) {
      if (!name.endsWith('.json')) continue
      try {
        const d = JSON.parse(await readFile(join(dir, name), 'utf8'))
        const entry = {
          bot: label(d.bot, 60),
          item: Number.isSafeInteger(d.item) ? d.item : 0,
          dispatch: ref(d.dispatch),
          agent: ref(d.choice?.agent),
          model: label(d.choice?.model, 80),
          effort: ref(d.choice?.effort),
          handoffs: Array.isArray(d.handoffs) ? d.handoffs : []
        }
        if (entry.dispatch) byDispatch.set(entry.dispatch, entry)
        if (entry.item) byItem.set(entry.item, entry)
        for (const h of entry.handoffs) {
          if (h?.dispatch) {
            byDispatch.set(ref(h.dispatch), {
              ...entry,
              dispatch: ref(h.dispatch),
              agent: ref(h.choice?.agent) || entry.agent,
              model: label(h.choice?.model, 80) || entry.model,
              effort: ref(h.choice?.effort) || entry.effort
            })
          }
        }
      } catch {}
    }
  } catch {}
  return {byDispatch, byItem}
}

export async function loadStrategicGoals(root = ROOT) {
  try {
    const data = await json(root, '.orca-hq-v4/managed/goals.json')
    return Array.isArray(data.goals) ? data.goals : []
  } catch {
    return []
  }
}

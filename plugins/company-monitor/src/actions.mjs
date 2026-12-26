import {execFile} from 'node:child_process'
import {existsSync} from 'node:fs'
import {promisify} from 'node:util'
import {homedir} from 'node:os'
import {join, isAbsolute} from 'node:path'
import {requireData} from './safe.mjs'
import {ROOT} from './company.mjs'

const execute = promisify(execFile)
export function pythonBin() {
  for (const p of [process.env.PYTHON3, '/opt/homebrew/bin/python3', '/usr/local/bin/python3', '/usr/bin/python3']) {
    if (p && existsSync(p)) return p
  }
  return 'python3'
}
const DISPATCH_RE = /^ctx_[\w-]{1,120}$/
const BOT_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/
const CHAT_ID_RE = /^(?:chat:)?(?:orca_session_id:)?[A-Za-z0-9._:-]{1,120}$/
const MODEL_RE = /^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,99}$/
const AGENTS = new Set(['codex', 'antigravity'])
const EFFORTS = new Set(['low', 'medium', 'high', 'xhigh'])

function orcaBin() {
  const bin = process.env.ORCA_CLI_COMMAND || join(homedir(), '.local/bin/orca')
  requireData(isAbsolute(bin))
  return bin
}

async function runOrca(args, timeout = 30000) {
  const {stdout} = await execute(orcaBin(), [...args, '--json'], {
    timeout, maxBuffer: 4 * 1024 * 1024, shell: false, encoding: 'utf8'
  })
  const reply = JSON.parse(stdout)
  if (reply.ok === false) throw new Error(reply.error?.message || reply.error?.code || 'Orca 命令失败')
  return reply.result ?? reply
}

async function runV4(args, timeout = 90000) {
  const script = join(ROOT, 'orca-v4', 'v4.py')
  const {stdout, stderr} = await execute(pythonBin(), ['-B', script, ...args], {
    cwd: ROOT, timeout, maxBuffer: 4 * 1024 * 1024, shell: false, encoding: 'utf8'
  })
  const lines = stdout.trim().split('\n').filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try { return JSON.parse(lines[i]) } catch {}
  }
  return {ok: true, output: (stdout || stderr).trim().slice(0, 300)}
}

export async function stopWorker({dispatchId}) {
  requireData(typeof dispatchId === 'string' && DISPATCH_RE.test(dispatchId))
  const res = await runOrca(['orchestration', 'worker-stop', '--dispatch', dispatchId])
  try { await runOrca(['orchestration', 'worker-release', '--dispatch', dispatchId], 15000) } catch {}
  return {ok: true, action: 'stopWorker', dispatchId, detail: '已停止并释放 Worker ' + dispatchId, result: res}
}

export async function handoffWorker({bot, item, dispatchId, targetAgent = 'antigravity', model = '', effort = '', switchBot = false, worktree = '', chatId = '', reason = '公司运行面板手动转交'}) {
  requireData(AGENTS.has(targetAgent))
  if (model) requireData(MODEL_RE.test(model))
  if (effort) requireData(EFFORTS.has(effort))
  if (bot) requireData(BOT_RE.test(bot))
  if (dispatchId) requireData(DISPATCH_RE.test(dispatchId))
  if (chatId) requireData(typeof chatId === 'string' && CHAT_ID_RE.test(chatId))

  // Preferred path: managed v4.py handoff preserves receipt & acceptance chain.
  if (bot && Number.isSafeInteger(item) && item > 0) {
    const args = ['auto', 'handoff', bot, String(item), '--to', targetAgent, '--reason', String(reason || '公司运行面板手动转交').slice(0, 120)]
    if (model) args.push('--model', model)
    if (effort) args.push('--effort', effort)
    if (switchBot) args.push('--switch-bot')
    try {
      const res = await runV4(args, 120000)
      return {ok: true, action: 'handoffWorker', mode: 'managed', bot, item, targetAgent, detail: `已转交 #${item} 至 ${targetAgent}`, result: res}
    } catch (err) {
      // Fall back to direct Orca worktree handoff if item is unmanaged (e.g. ad-hoc worker).
      const msg = String(err?.stderr || err?.message || err)
      if (!/非 V4\.9 受管派单|须为执行人的项目子单|仅支持对 DEV \/ QA/.test(msg)) {
        throw new Error(msg.slice(0, 260))
      }
    }
  }

  // Fallback for unmanaged/ad-hoc workers: stop & release old dispatch, then delegate worker-start
  // to the owning Bot's Orca session (plugin worker has no ORCA_TERMINAL_HANDLE for direct worker-start).
  if (dispatchId) {
    try { await runOrca(['orchestration', 'worker-stop', '--dispatch', dispatchId]) } catch {}
    try { await runOrca(['orchestration', 'worker-release', '--dispatch', dispatchId], 15000) } catch {}
  }
  const chosenModel = model || (targetAgent === 'antigravity' ? 'gemini-4-neon' : 'gpt-6.2-sol')
  const chosenEffort = effort || 'medium'
  if (switchBot && bot) {
    try { await switchBotAgent({bot, agent: targetAgent, model: chosenModel, effort: chosenEffort}) } catch {}
  }
  if (bot) {
    const listRes = await runOrca(['bot', 'chats', '--bot', bot], 20000)
    const chats = Array.isArray(listRes?.chats) ? listRes.chats : Array.isArray(listRes) ? listRes : []
    const picked = pickBestChat(chats, chatId)
    if (!picked?.id) throw new Error(`原 Worker 已停止，但未找到 ${bot} 的可用会话以接力启动 ${targetAgent}`)
    const sessionId = String(picked.id).replace(/^(?:chat:)?(?:orca_session_id:)?/, '')
    const wtPart = worktree && worktree.includes('::') ? `--worktree id:${worktree}` : '--worktree current'
    const itemPart = Number.isSafeInteger(item) && item > 0 ? ` --item ${item}` : ''
    const msg = [
      `【公司运行面板 · 引擎转交】原 Worker (${dispatchId || '已停止'}) 已由 CEO 手动停止，请立即改用 ${targetAgent} (${chosenModel}/${chosenEffort}) 接力完成原任务：`,
      `请直接执行：orca orchestration worker-start ${wtPart}${itemPart} --agent ${targetAgent} --model ${chosenModel} --effort ${chosenEffort} --spec "【任务转交】原 Worker (${dispatchId || '未知'}) 已停止。请先检查当前工作区 git status / git diff 已有进度，继续完成原任务。"`
    ].join('\n')
    const res = await runOrca(['agent', 'send', '--id', sessionId, '--text', msg], 25000)
    return {
      ok: true, action: 'handoffWorker', mode: 'bot-delegated', bot, targetAgent, model: chosenModel, chatId: sessionId,
      detail: `已停止旧 Worker，并已通知 ${bot} 改用 ${targetAgent} (${chosenModel}) 在原工作区接力续跑`,
      result: res
    }
  }
  throw new Error('无归属 Bot 且插件进程无活跃终端句柄，无法直接拉起孤儿 Worker；请在对应 Bot 会话中手动续跑')
}

export async function switchBotAgent({bot, agent, model = '', effort = ''}) {
  requireData(typeof bot === 'string' && BOT_RE.test(bot))
  requireData(AGENTS.has(agent))
  if (model) requireData(MODEL_RE.test(model))
  if (effort) requireData(EFFORTS.has(effort))
  const chosenModel = model || (agent === 'antigravity' ? 'gemini-4-neon' : 'gpt-6.3-astra')
  const chosenEffort = effort || 'high'
  const res = await runOrca(['bot', 'set', '--bot', bot, '--agent', agent, '--model', chosenModel, '--effort', chosenEffort])
  return {ok: true, action: 'switchBotAgent', bot, agent, model: chosenModel, effort: chosenEffort, detail: `${bot} 已切换至 ${agent} · ${chosenModel}`, result: res}
}

export async function switchAllBots({agent, model = '', effort = ''}) {
  requireData(AGENTS.has(agent) || agent === 'default')
  const args = ['models', 'switch', agent]
  if (agent !== 'default' && model) { requireData(MODEL_RE.test(model)); args.push('--model', model) }
  if (agent !== 'default' && effort) { requireData(EFFORTS.has(effort)); args.push('--effort', effort) }
  const res = await runV4(args, 120000)
  const detail = agent === 'default'
    ? '已按岗位恢复全部 18 位 Bot 的默认引擎与模型配置'
    : `全员默认引擎已切换至 ${agent}`
  return {ok: true, action: 'switchAllBots', agent, detail, result: res}
}

export async function stopBotWorks({bot, dispatches = []}) {
  requireData(typeof bot === 'string' && BOT_RE.test(bot))
  const stopped = []
  for (const id of dispatches) {
    if (typeof id === 'string' && DISPATCH_RE.test(id)) {
      try {
        await runOrca(['orchestration', 'worker-stop', '--dispatch', id])
        try { await runOrca(['orchestration', 'worker-release', '--dispatch', id], 15000) } catch {}
        stopped.push(id)
      } catch {}
    }
  }
  return {ok: true, action: 'stopBotWorks', bot, stopped, detail: stopped.length ? `已停止并释放 ${bot} 的 ${stopped.length} 个 Worker` : `${bot} 当前无运行中 Worker`}
}

async function stopDispatchesList(dispatches = []) {
  const stopped = []
  for (const id of dispatches) {
    if (typeof id === 'string' && DISPATCH_RE.test(id)) {
      try {
        await runOrca(['orchestration', 'worker-stop', '--dispatch', id])
        try { await runOrca(['orchestration', 'worker-release', '--dispatch', id], 15000) } catch {}
        stopped.push(id)
      } catch {}
    }
  }
  return stopped
}

export async function pauseTask({taskKey, items = [], bots = [], dispatches = [], reason = 'manual'}) {
  requireData(typeof taskKey === 'string' && /^[A-Za-z0-9._-]{1,80}$/.test(taskKey))
  const args = ['task', 'pause', taskKey, '--reason', String(reason || 'manual').slice(0, 120)]
  if (Array.isArray(items) && items.length) args.push('--items', items.filter(n => Number.isSafeInteger(n) && n > 0).join(','))
  if (Array.isArray(bots) && bots.length) args.push('--bots', bots.filter(b => typeof b === 'string' && BOT_RE.test(b)).join(','))
  await runV4(args, 30000)
  const stopped = await stopDispatchesList(dispatches)
  return {
    ok: true, action: 'pauseTask', taskKey, stopped, bots,
    detail: `已按任务暂停 ${taskKey}（停止并释放 ${stopped.length} 个关联 Worker，屏蔽自动容灾，不影响其他任务）`
  }
}

export async function stopTask({taskKey, items = [], bots = [], dispatches = [], reason = 'manual'}) {
  requireData(typeof taskKey === 'string' && /^[A-Za-z0-9._-]{1,80}$/.test(taskKey))
  const args = ['task', 'stop', taskKey, '--reason', String(reason || 'manual').slice(0, 120)]
  if (Array.isArray(items) && items.length) args.push('--items', items.filter(n => Number.isSafeInteger(n) && n > 0).join(','))
  if (Array.isArray(bots) && bots.length) args.push('--bots', bots.filter(b => typeof b === 'string' && BOT_RE.test(b)).join(','))
  await runV4(args, 30000)
  const stopped = await stopDispatchesList(dispatches)
  return {
    ok: true, action: 'stopTask', taskKey, stopped, bots,
    detail: `已终止任务 ${taskKey}（停止并释放 ${stopped.length} 个关联 Worker；工作树已保留防丢代码）`
  }
}

export async function resumeTask({taskKey, works = [], targetAgent = ''}) {
  requireData(typeof taskKey === 'string' && /^[A-Za-z0-9._-]{1,80}$/.test(taskKey))
  await runV4(['task', 'resume', taskKey], 30000)
  const resumed = [], failed = []
  const list = Array.isArray(works) ? works.slice(0, 10) : []
  for (const w of list) {
    try {
      const bot = w.bot && w.bot !== '未归属' ? w.bot : ''
      const item = Number(w.item) || 0
      if (!bot && !w.worktree) continue
      const agent = targetAgent || (w.agent === 'codex' ? 'antigravity' : (w.agent || 'antigravity'))
      const res = await handoffWorker({
        bot, item, dispatchId: w.id || '', targetAgent: agent,
        model: agent === 'antigravity' ? 'gemini-4-neon' : '', effort: 'medium',
        switchBot: false, worktree: w.worktree || '', reason: '公司运行面板恢复任务续跑'
      })
      resumed.push({item, bot, detail: res.detail})
    } catch (err) {
      failed.push({item: Number(w.item) || 0, bot: w.bot || '', error: String(err?.message || err).slice(0, 180)})
    }
  }
  const summary = resumed.length
    ? `已恢复任务 ${taskKey}，并重新拉起 ${resumed.length} 个 Worker${failed.length ? `（${failed.length} 个失败）` : ''}`
    : failed.length
      ? `已解除任务 ${taskKey} 冻结，但拉起 Worker 失败 ${failed.length} 个：${failed[0].error}`
      : `已恢复任务 ${taskKey}，允许派单与容灾续跑（当前无可拉起的已停 Worker）`
  return {ok: failed.length === 0 || resumed.length > 0, action: 'resumeTask', taskKey, resumed, failed, detail: summary}
}

export async function handoffBatch({works = [], targetAgent = 'antigravity', model = '', effort = 'high', switchBot = true}) {
  requireData(AGENTS.has(targetAgent) && Array.isArray(works) && works.length > 0 && works.length <= 20)
  const done = [], failed = []
  for (const w of works) {
    try {
      const r = await handoffWorker({
        bot: w.bot || '', item: Number(w.item) || 0, dispatchId: w.id || '',
        targetAgent, model, effort, switchBot, worktree: w.worktree || ''
      })
      done.push(r)
    } catch (err) {
      failed.push({item: w.item, id: w.id, error: err?.message || String(err)})
    }
  }
  return {
    ok: failed.length === 0,
    action: 'handoffBatch',
    done, failed,
    detail: `批量转交完成：成功 ${done.length} 项${failed.length ? `，失败 ${failed.length} 项` : ''}`
  }
}

export async function pruneWorktrees({apply = false, includeCooling = false} = {}) {
  const args = ['worktrees', 'prune']
  if (apply) args.push('--apply')
  if (includeCooling) args.push('--include-cooling')
  const res = await runV4(args, 90000)
  const extra = [
    res.coolingCount ? `冷却中 ${res.coolingCount}` : '',
    res.dirtyCount ? `含未提交改动已保护 ${res.dirtyCount}` : ''
  ].filter(Boolean).join(' · ')
  const detail = apply
    ? `已回收 ${res.removedCount ?? 0} 个干净已关单工作树${extra ? `（${extra}）` : ''}`
    : `可安全回收 ${res.reclaimableCount ?? 0} 个${extra ? ` · ${extra}` : ''}`
  return {ok: true, action: 'pruneWorktrees', applied: Boolean(apply), detail, result: res}
}

export function pickBestChat(chats = [], preferredChatId = '') {
  const list = Array.isArray(chats) ? chats.filter(c => c && c.id) : []
  const norm = id => String(id || '').replace(/^(?:chat:)?(?:orca_session_id:)?/, '')
  const wanted = norm(preferredChatId)
  if (wanted) {
    const exact = list.find(c => norm(c.id) === wanted)
    if (exact) return exact
  }
  const openChats = list.filter(c => !c.closed)
  const pool = openChats.length ? openChats : list
  const direct = pool.filter(c => !String(c.id).startsWith('bot-group-member-'))
  const candidates = direct.length ? direct : pool
  return [...candidates].sort((a, b) =>
    (Number(b.lastActivityAt) || 0) - (Number(a.lastActivityAt) || 0) ||
    Number(Boolean(b.home)) - Number(Boolean(a.home))
  )[0] || null
}

export async function notifyCloseTask({bot = '', item = 0, taskKey = '', title = '', chatId = ''} = {}) {
  requireData(typeof bot === 'string' && BOT_RE.test(bot))
  requireData(Number.isSafeInteger(item) && item > 0)
  if (chatId) requireData(typeof chatId === 'string' && CHAT_ID_RE.test(chatId))
  const listRes = await runOrca(['bot', 'chats', '--bot', bot], 20000)
  const chats = Array.isArray(listRes?.chats) ? listRes.chats : Array.isArray(listRes) ? listRes : []
  const picked = pickBestChat(chats, chatId)
  if (!picked?.id) throw new Error(`未找到 ${bot} 的可用对话会话`)
  const sessionId = String(picked.id).replace(/^(?:chat:)?(?:orca_session_id:)?/, '')
  const label = title ? `#${item} ${String(title).slice(0, 80)}` : `#${item}${taskKey ? ' ' + taskKey : ''}`
  const msg = `【公司运行面板 · 关单核对】${label} 当前处于 in_progress 但名下已无活跃 Worker。请核对原单 doneMeans：如交付已达成，请立即执行 orca bot item done ${item}（或 ticket.py close）写入简洁结单摘要完成关单，使其进入「已完成目标」；若仍在等待外部事件，请显式执行 orca bot item set ${item} --status waiting --note "<等待项>"。`
  const res = await runOrca(['agent', 'send', '--id', sessionId, '--text', msg], 25000)
  return {
    ok: true, action: 'notifyCloseTask', bot, item, chatId: sessionId,
    detail: `已通知 ${bot} 核对并关闭 #${item}（关单后将自动进入「已完成目标」）`,
    result: res
  }
}

export async function openChat({bot = '', chatId = '', worktree = '', preferWorktree = false} = {}) {
  const canWorktree = typeof worktree === 'string' && worktree.includes('::')
  const canBot = Boolean(bot && bot !== '未归属')
  if (canBot) requireData(BOT_RE.test(bot))
  if (chatId) requireData(typeof chatId === 'string' && CHAT_ID_RE.test(chatId))

  async function tryOpenWorktree() {
    if (!canWorktree) return null
    const res = await runOrca(['worktree', 'activate', '--worktree', 'id:' + worktree], 15000)
    return {ok: true, action: 'openChat', mode: 'worktree', worktree, detail: '已在 Orca 打开对应 Worker 工作树', result: res}
  }

  async function tryOpenBotChat() {
    if (!canBot) return null
    if (chatId) {
      try {
        const res = await runOrca(['bot', 'chats', 'open', String(chatId), '--bot', bot, '--focus'], 15000)
        return {ok: true, action: 'openChat', mode: 'bot-chat', bot, chatId, detail: `已打开 ${bot} 当前活跃对话`, result: res}
      } catch {}
    }
    const list = await runOrca(['bot', 'chats', '--bot', bot], 15000)
    const target = pickBestChat(list?.chats, chatId)
    if (target?.id) {
      const res = await runOrca(['bot', 'chats', 'open', String(target.id), '--bot', bot, '--focus'], 15000)
      const label = target.title ? `「${String(target.title).slice(0, 32)}」` : '最近活跃对话'
      return {ok: true, action: 'openChat', mode: 'bot-chat', bot, chatId: target.id, detail: `已打开 ${bot} 对话 ${label}`, result: res}
    }
    return null
  }

  if (preferWorktree && canWorktree) {
    try {
      const wtRes = await tryOpenWorktree()
      if (wtRes) return wtRes
    } catch {}
    const botRes = await tryOpenBotChat()
    if (botRes) return botRes
  } else {
    const botRes = await tryOpenBotChat()
    if (botRes) return botRes
    const wtRes = await tryOpenWorktree()
    if (wtRes) return wtRes
  }
  throw new Error('未找到可打开的对话或工作树')
}

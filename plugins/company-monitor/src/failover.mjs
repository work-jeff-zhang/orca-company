/**
 * Automatic Codex -> AGY failover guard with strict loop protection.
 * Evaluates live quota + stalled Codex works and decides bounded handoff actions.
 */

export const DEFAULT_FAILOVER_CONFIG = {
  enabled: true,
  switchAllBotsOnZero: true,
  maxPerItem: 2,
  maxAgyConcurrent: 2,
  codexRecoverThreshold: 25,
  cooldownMs: 30 * 60 * 1000
}

export function normalizeFailoverConfig(raw) {
  return {
    enabled: typeof raw?.enabled === 'boolean' ? raw.enabled : DEFAULT_FAILOVER_CONFIG.enabled,
    switchAllBotsOnZero: typeof raw?.switchAllBotsOnZero === 'boolean' ? raw.switchAllBotsOnZero : DEFAULT_FAILOVER_CONFIG.switchAllBotsOnZero,
    maxPerItem: Number.isInteger(raw?.maxPerItem) && raw.maxPerItem >= 1 && raw.maxPerItem <= 5 ? raw.maxPerItem : DEFAULT_FAILOVER_CONFIG.maxPerItem,
    maxAgyConcurrent: Number.isInteger(raw?.maxAgyConcurrent) && raw.maxAgyConcurrent >= 1 && raw.maxAgyConcurrent <= 10 ? raw.maxAgyConcurrent : DEFAULT_FAILOVER_CONFIG.maxAgyConcurrent,
    codexRecoverThreshold: Number.isFinite(raw?.codexRecoverThreshold) && raw.codexRecoverThreshold >= 10 ? raw.codexRecoverThreshold : DEFAULT_FAILOVER_CONFIG.codexRecoverThreshold,
    cooldownMs: Number.isFinite(raw?.cooldownMs) && raw.cooldownMs >= 60_000 ? raw.cooldownMs : DEFAULT_FAILOVER_CONFIG.cooldownMs
  }
}

export function pausedMainChatsOf(model) {
  const out = []
  const seen = new Set()
  for (const b of model?.live?.bots || []) {
    if ((b.failed || /额度耗尽|失败/.test(b.failedReason || '')) && !seen.has(b.name)) {
      seen.add(b.name)
      out.push({name: b.name, reason: b.failedReason || '主聊天暂停/失败'})
    }
  }
  for (const m of model?.members || []) {
    if (m.failed && !seen.has(m.name)) {
      seen.add(m.name)
      out.push({name: m.name, reason: m.failedReason || '主聊天暂停/失败'})
    }
  }
  return out
}

export function workKeyOf(w) {
  if (Number.isSafeInteger(w?.item) && w.item > 0) return 'item:' + w.item
  if (w?.worktree) return 'wt:' + w.worktree
  return 'dispatch:' + (w?.id || '')
}

export function isWorkPaused(w, pausedTasks) {
  const tasks = pausedTasks?.tasks && typeof pausedTasks.tasks === 'object' ? pausedTasks.tasks : {}
  if (w?.goalKey && tasks[w.goalKey]) return true
  if (Number.isSafeInteger(w?.item) && w.item > 0) {
    for (const entry of Object.values(tasks)) {
      if (Array.isArray(entry?.items) && entry.items.includes(w.item)) return true
    }
  }
  return false
}

export function evaluateAutoFailover(model, rawConfig, history = {}, now = Date.now()) {
  const config = normalizeFailoverConfig(rawConfig)
  const pausedMainChats = pausedMainChatsOf(model)
  const empty = {shouldRun: false, worksToHandoff: [], shouldSwitchAllBots: false, shouldRestoreDefault: false, pausedMainChats, reason: ''}
  if (!config.enabled || !model || model.error || model.loading) return empty

  const q = model.org?.quota || {}
  const codex = q.codex
  const agy = q.antigravity
  const lastGlobal = Number(history?.lastGlobalSwitchAt) || 0
  if (codex && codex.live && codex.remaining != null && codex.remaining >= config.codexRecoverThreshold) {
    const allOnAgy = (model.org?.projects || []).length > 0 && (model.org?.projects || []).every(p =>
      (p.members || []).every(m => (m.agent || 'codex') === 'antigravity')
    )
    const shouldRestoreDefault = Boolean(allOnAgy && lastGlobal > 0 && now - lastGlobal >= config.cooldownMs)
    return {
      ...empty,
      shouldRun: shouldRestoreDefault,
      shouldRestoreDefault,
      reason: shouldRestoreDefault ? `Codex 额度已恢复至 ${codex.remaining}%，自动恢复双池均衡默认路由` : 'Codex 额度正常'
    }
  }
  if (!codex || !codex.live || codex.remaining == null || codex.remaining > 5) {
    return {...empty, reason: 'Codex 额度正常或未取得实时读数'}
  }
  if (!agy || agy.remaining == null || agy.remaining <= 10) {
    return {...empty, reason: 'AGY 5h/7d 可用额度不足，暂不自动切换'}
  }

  const activeAgyCount = (model.live?.works || []).filter(w => w.agent === 'antigravity' && w.status === '执行中').length
  let agySlots = Math.max(0, config.maxAgyConcurrent - activeAgyCount)

  const itemsHist = history?.items && typeof history.items === 'object' ? history.items : {}
  const worksToHandoff = []
  for (const w of model.live?.works || []) {
    if (agySlots <= 0) break
    if (w.agent !== 'codex' || !w.canHandoff) continue
    if (isWorkPaused(w, model.pausedTasks)) continue
    if (!(Number.isSafeInteger(w.item) && w.item > 0) && !w.worktree) continue
    const key = workKeyOf(w)
    const prev = itemsHist[key] || {count: 0, lastAt: 0, lastDispatch: ''}
    if (prev.count >= config.maxPerItem) continue
    if (prev.lastAt && now - prev.lastAt < config.cooldownMs) continue
    if (prev.lastDispatch && prev.lastDispatch === w.id) continue
    agySlots--
    worksToHandoff.push({
      key,
      id: w.id,
      bot: w.bot && w.bot !== '未归属' ? w.bot : '',
      item: Number.isSafeInteger(w.item) ? w.item : 0,
      worktree: w.worktree || '',
      title: w.title || ''
    })
  }

  const anyCodexBot = (model.org?.projects || []).some(p =>
    (p.members || []).some(m => (m.agent || 'codex') === 'codex')
  )
  const shouldSwitchAllBots = Boolean(
    config.switchAllBotsOnZero && anyCodexBot && (!lastGlobal || now - lastGlobal >= config.cooldownMs)
  )

  return {
    shouldRun: worksToHandoff.length > 0 || shouldSwitchAllBots,
    worksToHandoff,
    shouldSwitchAllBots,
    shouldRestoreDefault: false,
    pausedMainChats,
    reason: worksToHandoff.length
      ? `Codex 额度 ${codex.remaining}%，自动转交 ${worksToHandoff.length} 个在途任务至 AGY`
      : shouldSwitchAllBots ? `Codex 额度 ${codex.remaining}%，自动切换全员默认引擎至 AGY` : ''
  }
}

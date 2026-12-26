'use strict'
const $ = id => document.getElementById(id)
const nav = [...document.querySelectorAll('nav button')]
const api = window.orca
let view = null, tab = 'live', busy = false, again = false, disconnected = false
let drawerKey = '' // currently open inline handoff/switch drawer
let highlightTarget = '' // workId or botName to briefly pulse on Live tab
let graphResizeObs = null
const expanded = new Set()

const BREAKDOWN_COLORS = ['var(--blue)', 'var(--accent)', 'var(--purple)', 'var(--amber)', 'var(--bad)']

const MODEL_CHOICES = {
  antigravity: [
    ['gemini-4-neon', 'Gemini Neon (推荐)'],
    ['gemini-helium', 'Gemini Helium (快速)']
  ],
  codex: [
    ['gpt-6.2-sol', 'GPT-6.2 Sol (日常主力)'],
    ['gpt-6.3-astra', 'GPT-6.3 Astra (复杂/关键)'],
    ['gpt-6.1-terra', 'GPT-6.1 Terra (轻量)']
  ]
}

const el = (tag, cls = '', text) => {
  const node = document.createElement(tag)
  if (cls) node.className = cls
  if (text != null) node.textContent = String(text)
  return node
}
const append = (parent, ...children) => { parent.append(...children); return parent }
const project = () => $('project').value
const searchText = () => $('search').value.trim().toLowerCase()
const matches = (...fields) => !searchText() || fields.join(' ').toLowerCase().includes(searchText())

function fmtTime(at) {
  if (!at) return '—'
  try {
    return new Date(at).toLocaleString('zh-CN', {month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false})
  } catch { return '—' }
}

function fmtTokens(n) {
  if (!n || n <= 0) return '未采集'
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + 'M'
  if (n >= 1_000) return (n / 1_000).toFixed(1) + 'K'
  return String(n)
}

function fmtDuration(ms) {
  if (!ms || ms < 60_000) return ms >= 1000 ? Math.round(ms / 1000) + 's' : ''
  const mins = Math.round(ms / 60_000)
  if (mins < 60) return mins + 'm'
  const h = Math.floor(mins / 60), m = mins % 60
  if (h < 24) return m ? `${h}h${m}m` : `${h}h`
  const d = Math.floor(h / 24), rh = h % 24
  return rh ? `${d}d${rh}h` : `${d}d`
}

function fmtResetCountdown(isoStr) {
  if (!isoStr) return ''
  const target = Date.parse(isoStr)
  if (!Number.isFinite(target)) return ''
  const diff = target - Date.now()
  if (diff <= 0) return '即将重置'
  const mins = Math.floor(diff / 60_000)
  if (mins < 60) return `${mins}m后重置`
  const h = Math.floor(mins / 60), m = mins % 60
  if (h < 24) return m ? `${h}h${m}m后重置` : `${h}h后重置`
  const d = Math.floor(h / 24), rh = h % 24
  return rh ? `${d}d${rh}h后重置` : `${d}d后重置`
}

function jumpToLive(workId, botName) {
  highlightTarget = workId || botName || ''
  tab = 'live'
  save()
  render()
  requestAnimationFrame(() => {
    const sel = workId
      ? `[data-work-node="${CSS.escape(workId)}"]`
      : botName ? `[data-bot-node="${CSS.escape(botName)}"]` : ''
    const node = sel ? document.querySelector(sel) : null
    if (node) {
      node.scrollIntoView({behavior: 'smooth', block: 'center'})
      node.classList.add('focus-pulse')
      setTimeout(() => { node.classList.remove('focus-pulse'); highlightTarget = '' }, 2400)
    }
  })
}

function agentLabel(agent) {
  if (agent === 'antigravity') return 'AGY'
  if (agent === 'codex') return 'Codex'
  return agent || '未知'
}

function agentPill(agent, model, extra = '') {
  const cls = agent === 'antigravity' ? 'antigravity' : agent === 'codex' ? 'codex' : 'neutral'
  const text = [agentLabel(agent), model || '', extra].filter(Boolean).join(' · ')
  return el('span', 'pill ' + cls, text)
}

function statusTone(s) {
  if (/失败|耗尽|异常|阻塞|待你点允许/.test(s)) return 'bad'
  if (/等待|待输入|等我|待核对|暂停|人工/.test(s)) return 'warn'
  if (/运行|执行中|已完成|推进中/.test(s)) return 'good'
  return 'muted'
}

let toastTimer
function showToast(msg, isErr = false) {
  const box = $('toast')
  box.className = isErr ? 'err' : ''
  box.textContent = msg
  clearTimeout(toastTimer)
  if (msg) toastTimer = setTimeout(() => { box.textContent = ''; box.className = '' }, 6500)
}

async function execAction(name, payload, btn) {
  if (btn) btn.disabled = true
  try {
    const res = await api.plugin.request(name, payload, {timeoutMs: 120000})
    drawerKey = ''
    showToast(res?.detail || '操作已提交，正在刷新状态…', false)
    setTimeout(() => void read(), 600)
  } catch (err) {
    showToast('操作失败：' + (err?.message || String(err)), true)
  } finally {
    if (btn) btn.disabled = false
  }
}

function renderQuotaBar() {
  const bar = $('quota-bar')
  bar.replaceChildren()
  const q = view.org?.quota || {}
  const fleet = view.org?.fleet || {total: view.members?.length || 0, codex: 0, antigravity: 0, allAgy: false}
  const left = el('div', 'quota-group')
  const right = el('div', 'quota-actions')

  // Clean fleet engine distribution badge (no duplicate quota bars — Orca bottom-left already shows provider limits)
  const fleetText = fleet.allAgy
    ? `全员 AGY (${fleet.total})`
    : fleet.antigravity === 0
      ? `全员 Codex (${fleet.total})`
      : `混编 · Codex ${fleet.codex} / AGY ${fleet.antigravity}`
  const fleetPill = el('span', 'quota-pill good')
  fleetPill.title = '各岗位默认模型按 company.json 独立配置；额度明细见 Orca 左下角'
  append(fleetPill, el('span', 'dot'), el('span', '', fleetText))
  left.append(fleetPill)

  // Hover-only paused main-chat clock reminder badge
  const pausedChats = view.autoFailover?.pausedMainChats || []
  if (pausedChats.length) {
    const badge = el('span', 'hover-badge')
    badge.tabIndex = 0
    const pop = el('div', 'hover-pop')
    append(pop,
      el('strong', '', `${pausedChats.length} 个主聊天可能挂着「自动继续」闹钟`),
      el('div', '', pausedChats.map(c => c.name).join('、')),
      el('div', 'muted', '旧 Worker 转交时已自动关闭标签；若以上主聊天仍显示定时续跑，请点输入框旁的蓝色时钟取消。')
    )
    append(badge, el('span', '', `⏰ ${pausedChats.length}`), pop)
    right.append(badge)
  }

  // Compact auto-failover toggle
  const af = view.autoFailover || {enabled: true, running: false}
  const afBtn = el('button', 'quick-switch' + (af.enabled ? '' : ' off'),
    af.running ? '容灾中…' : af.enabled ? '容灾 ON' : '容灾 OFF')
  afBtn.title = '自动容灾守护：某引擎耗尽且备选引擎可用时，自动免弹窗带进展摘要转交在途任务（冷却 30 分钟、上限 2 次）'
  afBtn.onclick = () => void execAction('action:setAutoFailover', {enabled: !af.enabled}, afBtn)
  right.append(afBtn)

  // State-aware fleet control button: emergency switch on exhaustion vs restore per-bot defaults when recovered
  const codexLow = q.codex && q.codex.remaining != null && q.codex.remaining <= 5
  const codexHealthy = q.codex && q.codex.remaining != null && q.codex.remaining > 20
  let swText, swCls, defaultTarget
  if (codexLow && fleet.codex > 0) {
    swText = `应急切 AGY (${fleet.codex})`
    swCls = 'quick-switch'
    defaultTarget = 'antigravity'
  } else if (fleet.allAgy && codexHealthy) {
    swText = '恢复默认配置'
    swCls = 'quick-switch'
    defaultTarget = 'default'
  } else if (fleet.allAgy) {
    swText = '恢复 / 调整'
    swCls = 'quick-switch settled'
    defaultTarget = 'default'
  } else {
    swText = '引擎策略'
    swCls = 'quick-switch settled'
    defaultTarget = 'default'
  }
  const swBtn = el('button', swCls, swText)
  swBtn.dataset.strategyTrigger = '1'
  swBtn.setAttribute('aria-expanded', String(drawerKey === 'global-switch'))
  swBtn.title = '支持按岗位恢复各自默认配置（不同 Bot 可混用不同引擎），或应急全员切换至指定引擎'
  swBtn.onclick = e => {
    e.stopPropagation()
    drawerKey = drawerKey === 'global-switch' ? '' : 'global-switch'
    render()
  }
  right.append(swBtn)
  append(bar, left, right)

  if (drawerKey === 'global-switch') {
    const STRATEGY_HINTS = {
      default: '按 company.json 各岗位配置恢复默认主聊天引擎（当前主聊天全员 Codex，重任务自动升档、创意/容灾按需用 AGY）。',
      antigravity: '无视岗位差异，一键将全部 18 位 Bot 主聊天切换至所选 AGY (Gemini) 模型，适合 Codex 额度耗尽时应急避险。',
      codex: '无视岗位差异，一键将全部 18 位 Bot 主聊天锁定为同一 Codex (GPT) 模型。'
    }
    const pop = el('div', 'strategy-popover')
    pop.setAttribute('role', 'dialog')
    pop.setAttribute('aria-label', '引擎策略')
    pop.onclick = e => e.stopPropagation()

    const head = el('div', 'strategy-head')
    append(head,
      el('span', '', '全员 Bot 引擎策略'),
      el('span', 'pill token', `当前：${fleetText}`)
    )
    const selAgent = el('select')
    selAgent.add(new Option('按岗位恢复各自默认配置（推荐）', 'default'))
    selAgent.add(new Option('应急全员切换至 AGY (Gemini)', 'antigravity'))
    selAgent.add(new Option('全员切换至 Codex (GPT)', 'codex'))
    selAgent.value = defaultTarget
    const selModel = el('select')
    const hintBox = el('div', 'strategy-hint', '')
    const fillModels = () => {
      selModel.replaceChildren()
      hintBox.textContent = STRATEGY_HINTS[selAgent.value] || ''
      if (selAgent.value === 'default') {
        selModel.add(new Option('遵循 company.json 各岗位独立配置', ''))
        selModel.disabled = true
      } else {
        selModel.disabled = false
        for (const [id, label] of MODEL_CHOICES[selAgent.value]) selModel.add(new Option(label, id))
      }
    }
    fillModels()
    selAgent.onchange = fillModels
    const go = el('button', 'btn primary', '确认应用')
    go.onclick = () => void execAction('action:switchAllBots', {
      agent: selAgent.value, model: selAgent.value === 'default' ? '' : selModel.value, effort: selAgent.value === 'default' ? '' : 'high'
    }, go)
    const cancel = el('button', 'btn', '取消')
    cancel.onclick = () => { drawerKey = ''; render() }
    append(pop,
      head,
      selAgent,
      selModel,
      hintBox,
      append(el('div', 'drawer-row'), go, cancel)
    )
    bar.append(pop)
  }
}

document.addEventListener('click', e => {
  if (drawerKey === 'global-switch' && !e.target.closest?.('.strategy-popover') && !e.target.closest?.('[data-strategy-trigger]')) {
    drawerKey = ''
    render()
  }
})
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && drawerKey === 'global-switch') {
    drawerKey = ''
    render()
  }
})

function renderHeaderHealth() {
  const m = view
  const coreNames = new Set(['岗位绑定', '工单', '派发', 'Bot 会话'])
  const coreProblems = (m.health || []).filter(h => coreNames.has(h.name) && !h.ok)
  const otherProblems = (m.health || []).filter(h => !coreNames.has(h.name) && !h.ok)
  $('coverage').className = coreProblems.length ? 'warn' : 'good'
  $('coverage').textContent = coreProblems.length
    ? `采集中 (${coreNames.size - coreProblems.length}/${coreNames.size})`
    : otherProblems.length ? '核心正常' : '数据正常'
  $('clock').textContent = fmtTime(m.at).split(' ').pop()
  $('health').replaceChildren(...(m.health || []).map(h =>
    append(el('div', 'source-row'),
      el('span', h.ok ? '' : 'warn', h.name),
      el('span', 'muted', h.detail || (h.ok ? '已读取' : '待核对')),
      el('span', 'muted', h.at ? fmtTime(h.at).split(' ').pop() : '—'))
  ))
}

function buildHandoffDrawer(work) {
  const box = el('div', 'action-drawer')
  const defaultTarget = work.agent === 'antigravity' ? 'codex' : 'antigravity'
  const selAgent = el('select')
  selAgent.add(new Option('转交至 AGY (Gemini)', 'antigravity'))
  selAgent.add(new Option('转交至 Codex (GPT)', 'codex'))
  selAgent.value = defaultTarget
  const selModel = el('select')
  const fillModels = () => {
    selModel.replaceChildren()
    for (const [id, label] of MODEL_CHOICES[selAgent.value]) selModel.add(new Option(label, id))
  }
  fillModels()
  selAgent.onchange = fillModels

  const chk = el('input')
  chk.type = 'checkbox'
  chk.checked = true
  const chkLabel = append(el('label'), chk, el('span', '', `同步切换 ${work.bot} 主聊天为该引擎`))

  const confirm = el('button', 'btn primary', '确认停止旧 Worker 并转交')
  confirm.onclick = () => void execAction('action:handoffWorker', {
    bot: work.bot !== '未归属' ? work.bot : '',
    item: work.item || 0,
    dispatchId: work.id,
    targetAgent: selAgent.value,
    model: selModel.value,
    effort: 'high',
    switchBot: chk.checked,
    worktree: work.worktree || '',
    chatId: work.chatId || ''
  }, confirm)
  const cancel = el('button', 'btn', '取消')
  cancel.onclick = () => { drawerKey = ''; render() }

  append(box,
    el('div', '', `停止 ${work.id.slice(-8)} 并在原工作树启动新 Agent 续跑：`),
    append(el('div', 'drawer-row'), selAgent, selModel),
    work.bot !== '未归属' ? append(el('div', 'drawer-row'), chkLabel) : '',
    append(el('div', 'drawer-row'), confirm, cancel)
  )
  return box
}

function buildBotSwitchDrawer(bot) {
  const box = el('div', 'action-drawer')
  const defaultTarget = bot.agent === 'antigravity' ? 'codex' : 'antigravity'
  const selAgent = el('select')
  selAgent.add(new Option('AGY (Gemini)', 'antigravity'))
  selAgent.add(new Option('Codex (GPT)', 'codex'))
  selAgent.value = defaultTarget
  const selModel = el('select')
  const fillModels = () => {
    selModel.replaceChildren()
    for (const [id, label] of MODEL_CHOICES[selAgent.value]) selModel.add(new Option(label, id))
  }
  fillModels()
  selAgent.onchange = fillModels

  const confirm = el('button', 'btn primary', '确认切换')
  confirm.onclick = () => void execAction('action:switchBot', {
    bot: bot.name, agent: selAgent.value, model: selModel.value, effort: 'high'
  }, confirm)
  const cancel = el('button', 'btn', '取消')
  cancel.onclick = () => { drawerKey = ''; render() }
  append(box,
    el('div', '', `切换 ${bot.name} 的默认引擎与模型：`),
    append(el('div', 'drawer-row'), selAgent, selModel),
    append(el('div', 'drawer-row'), confirm, cancel)
  )
  return box
}

function drawGraphEdges(stage, svg, edges) {
  if (!stage || !svg || getComputedStyle(svg).display === 'none') return
  const base = stage.getBoundingClientRect()
  const scaleX = stage.offsetWidth > 0 ? base.width / stage.offsetWidth : 1
  const scaleY = stage.offsetHeight > 0 ? base.height / stage.offsetHeight : 1
  const w = stage.offsetWidth || base.width
  const h = stage.offsetHeight || base.height
  svg.setAttribute('viewBox', `0 0 ${Math.max(1, w)} ${Math.max(1, h)}`)
  svg.replaceChildren()
  for (const edge of edges) {
    const fromEl = stage.querySelector(`[data-bot-node="${CSS.escape(edge.from)}"]`)
    const toEl = stage.querySelector(`[data-work-node="${CSS.escape(edge.to)}"]`)
    if (!fromEl || !toEl) continue
    const a = fromEl.getBoundingClientRect()
    const b = toEl.getBoundingClientRect()
    const x1 = (a.right - base.left) / scaleX
    const y1 = (a.top + a.height / 2 - base.top) / scaleY
    const x2 = (b.left - base.left) / scaleX
    const y2 = (b.top + b.height / 2 - base.top) / scaleY
    const cx = (x1 + x2) / 2
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    path.setAttribute('d', `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`)
    const t = statusTone(edge.status)
    const color = t === 'bad' ? 'var(--bad)' : t === 'warn' || edge.stalled ? 'var(--amber)' : 'var(--accent)'
    path.setAttribute('fill', 'none')
    path.setAttribute('stroke', color)
    path.setAttribute('stroke-width', '2')
    path.setAttribute('vector-effect', 'non-scaling-stroke')
    if (t !== 'good' || edge.stalled) path.setAttribute('stroke-dasharray', '5 4')
    svg.append(path)

    const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle')
    dot.setAttribute('cx', String(x2))
    dot.setAttribute('cy', String(y2))
    dot.setAttribute('r', '3.2')
    dot.setAttribute('fill', color)
    svg.append(dot)
  }
}

// === View C: 实时运行关系图 + 正在推进的目标 ===
function renderLive() {
  const root = $('view')
  const live = view.live || {bots: [], works: [], goals: [], edges: [], idleBotsCount: 0}
  const activeGoals = live.goals || []
  const waitingPerms = live.waitingPermissions || []
  const needMeTotal = (view.decisions?.length || 0) + waitingPerms.length
  const kpis = append(el('div', 'kpi-grid'),
    append(el('div', 'kpi'), el('b', live.bots.length ? 'good' : '', live.bots.length), el('span', '', '活跃 / 异常 Bot')),
    append(el('div', 'kpi'), el('b', live.works.length ? 'blue' : '', live.works.length), el('span', '', '运行 / 待处理 Work')),
    append(el('div', 'kpi'), el('b', activeGoals.length ? 'purple' : '', activeGoals.length), el('span', '', '在推业务 / 产品目标')),
    append(el('div', 'kpi'), el('b', needMeTotal ? 'bad' : '', needMeTotal), el('span', '', waitingPerms.length ? `待处理 (${waitingPerms.length} 待允许)` : '等我决定'))
  )
  root.append(kpis)

  if (waitingPerms.length) {
    const bar = el('div', 'blocker-row bad')
    bar.style.marginBottom = '10px'
    const labels = waitingPerms.map(p => `${p.bot}${p.item ? ' #' + p.item : ''}`).join('、')
    bar.append(el('span', '', `后台 Worker / Bot 等待权限审批：${labels}`))
    const first = waitingPerms[0]
    const btnRow = el('div', 'drawer-row')
    if ((first.bot && first.bot !== '未归属') || (first.worktree && first.worktree.includes('::'))) {
      const openBtn = el('button', 'btn primary', '打开对话 →')
      openBtn.onclick = () => void execAction('action:openChat', {
        bot: first.bot !== '未归属' ? first.bot : '',
        chatId: first.chatId || '',
        worktree: first.worktree || '',
        preferWorktree: first.kind === 'worker'
      }, openBtn)
      btnRow.append(openBtn)
    }
    if (first.workId || first.bot) {
      const loc = el('button', 'btn danger', '定位 ↓')
      loc.onclick = () => jumpToLive(first.workId, first.bot)
      btnRow.append(loc)
    }
    bar.append(btnRow)
    root.append(bar)
  }

  if (view.decisions?.length) {
    const sec = el('div', 'sec-head')
    sec.append(el('h2', '', '待我决定（请在 Orca → Items → 需要你 处理）'))
    root.append(sec)
    for (const d of view.decisions) {
      const card = el('div', 'node-card warn')
      card.style.marginBottom = '8px'
      append(card, append(el('div', 'node-top'), el('span', 'node-title', `#${d.n} · ${d.title}`), el('span', 'pill warn', d.role)))
      root.append(card)
    }
  }

  // Active Business / Product Goals strip (concrete in-flight product/business deliveries)
  if (activeGoals.length) {
    root.append(append(el('div', 'sec-head'),
      el('h2', '', `正在推进的业务 / 产品目标 (${activeGoals.length})`),
      el('span', 'muted', '点定位直达下方关系图节点')
    ))
    const box = el('div', 'active-goals')
    for (const g of activeGoals) {
      const sev = g.blocker?.severity || 'muted'
      const card = el('div', 'active-goal-card ' + sev)
      const pct = g.totalItems ? Math.round((g.doneItems / g.totalItems) * 100) : 0
      const tags = el('div', 'node-tags')
      for (const p of g.projects.filter(c => c !== 'HQ')) tags.append(el('span', 'pill neutral', p))
      tags.append(el('span', 'pill neutral', `子单 ${g.doneItems}/${g.totalItems}`))
      if (g.runningWorks > 0) tags.append(el('span', 'pill blue', `运行中 ${g.runningWorks}`))
      if (g.reworkRounds > 0) tags.append(el('span', 'pill warn', `返工 ${g.reworkRounds} 轮`))
      if (g.tokens > 0) tags.append(el('span', 'pill token', fmtTokens(g.tokens)))

      const track = append(el('div', 'progress-track'), (() => {
        const fill = el('div', 'progress-fill')
        fill.style.width = Math.max(pct, g.runningWorks ? 14 : 5) + '%'
        return fill
      })())

      append(card,
        append(el('div', 'node-top'),
          el('span', 'node-title', (g.root ? `#${g.root} ` : '') + g.title),
          el('span', 'pill ' + statusTone(g.status), g.status)
        ),
        tags,
        track
      )
      if (g.blocker?.text) {
        const brow = el('div', 'blocker-row ' + sev)
        brow.append(el('span', '', g.blocker.text))
        if (g.blocker.workId || g.blocker.bot) {
          const loc = el('button', 'btn primary', '定位节点 ↓')
          loc.onclick = () => jumpToLive(g.blocker.workId, g.blocker.bot)
          brow.append(loc)
        }
        card.append(brow)
      }
      const ctrl = el('div', 'node-actions')
      const taskPayload = {
        taskKey: g.key,
        items: g.itemNumbers || [],
        bots: g.bots || [],
        dispatches: g.workIds || []
      }
      if (!g.paused && g.likelyUnclosed && g.closeTarget?.bot && g.closeTarget?.item > 0) {
        const closeBtn = el('button', 'btn primary', `通知 ${g.closeTarget.bot} 关单 #${g.closeTarget.item}`)
        closeBtn.onclick = () => void execAction('action:notifyCloseTask', {
          bot: g.closeTarget.bot,
          item: g.closeTarget.item,
          taskKey: g.key,
          title: g.title
        }, closeBtn)
        ctrl.append(closeBtn)
      }
      if (g.paused) {
        const resumeCount = (g.resumeWorks || []).length
        const resumeBtn = el('button', 'btn primary', resumeCount ? `恢复并续跑 (${resumeCount} Work)` : '恢复并续跑')
        resumeBtn.onclick = () => void execAction('action:resumeTask', {
          taskKey: g.key,
          works: g.resumeWorks || []
        }, resumeBtn)
        ctrl.append(resumeBtn)
      } else {
        const liveBotCount = g.activeBotsCount || 0
        const liveWorkCount = (g.workIds || []).length
        const pauseLabel = (liveBotCount > 0 || liveWorkCount > 0)
          ? `暂停此任务 (运行中 ${liveBotCount} Bot / ${liveWorkCount} Work)`
          : '冻结派单'
        const pauseBtn = el('button', 'btn', pauseLabel)
        pauseBtn.onclick = () => void execAction('action:pauseTask', taskPayload, pauseBtn)
        ctrl.append(pauseBtn)
      }
      const stopTaskBtn = el('button', 'btn danger', '停止此任务')
      stopTaskBtn.onclick = () => {
        if (!window.confirm(`确认停止任务 ${g.key}？将停止并释放该任务下全部 ${(g.workIds || []).length} 个关联 Worker（不影响其他任务，工作树保留）。`)) return
        void execAction('action:stopTask', taskPayload, stopTaskBtn)
      }
      ctrl.append(stopTaskBtn)
      card.append(ctrl)
      box.append(card)
    }
    root.append(box)
  }

  const codexExhausted = view.org?.quota?.codex?.remaining != null && view.org.quota.codex.remaining <= 5
  const stalledCodexWorks = (live.works || []).filter(w => w.canHandoff && w.agent === 'codex')
  const graphHeader = append(el('div', 'sec-head'),
    el('h2', '', '实时运行关系图（仅展示运行中 / 停摆任务）'),
    el('span', 'muted', `其余 ${live.idleBotsCount} 位 Bot 空闲`)
  )
  if (codexExhausted && stalledCodexWorks.length > 0) {
    const batchBtn = el('button', 'btn primary', `一键转交全部 ${stalledCodexWorks.length} 个 Codex 任务至 AGY`)
    batchBtn.onclick = () => void execAction('action:handoffBatch', {
      works: stalledCodexWorks.map(w => ({bot: w.bot !== '未归属' ? w.bot : '', item: w.item || 0, id: w.id, worktree: w.worktree || ''})),
      targetAgent: 'antigravity', model: 'gemini-4-neon', effort: 'high', switchBot: true
    }, batchBtn)
    graphHeader.append(batchBtn)
  }
  root.append(graphHeader)

  if (!live.bots.length && !live.works.length) {
    root.append(el('div', 'empty', '当前没有正在运行或卡住的 Bot 与 Work，全员待命。'))
    return
  }

  const stage = el('section', 'graph-stage')
  const canvas = el('div', 'graph-canvas')
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('class', 'graph-svg')

  const botCol = el('div', 'graph-col')
  botCol.append(el('div', 'graph-col-title', `运行中 Bot (${live.bots.length})`))
  for (const b of live.bots) {
    const tone = statusTone(b.status)
    const card = el('div', 'node-card ' + (tone === 'good' ? 'live' : tone))
    card.dataset.botNode = b.name
    append(card,
      append(el('div', 'node-top'),
        el('span', 'node-title', b.name),
        el('span', 'pill ' + tone, b.status)
      ),
      el('div', 'node-sub', `${b.project} · ${b.roleLabel || '成员'}${b.failedReason ? ' · ' + b.failedReason : ''}`),
      append(el('div', 'node-tags'),
        agentPill(b.agent, b.model || '默认模型', b.effort || ''),
        b.runningWorkers ? el('span', 'pill neutral', `${b.runningWorkers} Worker`) : ''
      )
    )
    const actions = el('div', 'node-actions')
    const openBot = el('button', 'btn primary', '打开对话 →')
    openBot.onclick = () => void execAction('action:openChat', {bot: b.name, chatId: b.activeChatId || '', worktree: ''}, openBot)
    actions.append(openBot)
    const sw = el('button', 'btn', b.agent === 'antigravity' ? '切回 Codex' : '切换 AGY')
    sw.onclick = () => {
      const key = 'bot:' + b.name
      drawerKey = drawerKey === key ? '' : key
      render()
    }
    actions.append(sw)
    if (b.dispatches?.length) {
      const stopBtn = el('button', 'btn danger', '停止其任务')
      stopBtn.onclick = () => void execAction('action:stopBotWorks', {bot: b.name, dispatches: b.dispatches}, stopBtn)
      actions.append(stopBtn)
    }
    card.append(actions)
    if (drawerKey === 'bot:' + b.name) card.append(buildBotSwitchDrawer(b))
    botCol.append(card)
  }

  const spacer = el('div', 'graph-spacer')

  const workCol = el('div', 'graph-col')
  workCol.append(el('div', 'graph-col-title', `对应 Work / Worker (${live.works.length})`))
  if (!live.works.length) {
    workCol.append(el('div', 'empty', 'Bot 会话活跃中，暂无独立代码 Worker'))
  }
  for (const w of live.works) {
    const tone = w.stalled ? 'warn' : statusTone(w.status)
    const card = el('div', 'node-card ' + (tone === 'good' ? 'live' : tone))
    card.dataset.workNode = w.id
    const heading = (w.item ? `#${w.item} ` : '') + w.title
    append(card,
      append(el('div', 'node-top'),
        el('span', 'node-title', heading),
        el('span', 'pill ' + tone, w.stalled ? '疑似卡住' : w.status)
      ),
      el('div', 'node-sub', [w.bot, w.stage, w.id.slice(-10), w.start ? '始于 ' + fmtTime(w.start) : ''].filter(Boolean).join(' · ')),
      append(el('div', 'node-tags'),
        agentPill(w.agent, w.model || (w.agent ? '默认模型' : '模型待核对')),
        w.project ? el('span', 'pill neutral', w.project) : ''
      )
    )
    const actions = el('div', 'node-actions')
    if ((w.bot && w.bot !== '未归属') || (w.worktree && w.worktree.includes('::'))) {
      const openW = el('button', 'btn' + (w.waitingPerm ? ' primary' : ''), '打开对话 →')
      openW.onclick = () => void execAction('action:openChat', {
        bot: w.bot !== '未归属' ? w.bot : '',
        chatId: w.chatId || '',
        worktree: w.worktree || '',
        preferWorktree: true
      }, openW)
      actions.append(openW)
    }
    if (w.canStop) {
      const stop = el('button', 'btn danger', '停止')
      stop.onclick = () => void execAction('action:stopWorker', {dispatchId: w.id}, stop)
      actions.append(stop)
    }
    if (w.canHandoff) {
      const hand = el('button', 'btn primary', w.agent === 'antigravity' ? '转交 Codex' : '转交 AGY')
      hand.onclick = () => {
        const key = 'work:' + w.id
        drawerKey = drawerKey === key ? '' : key
        render()
      }
      actions.append(hand)
    }
    card.append(actions)
    if (drawerKey === 'work:' + w.id) card.append(buildHandoffDrawer(w))
    workCol.append(card)
  }

  append(canvas, botCol, spacer, workCol)
  append(stage, svg, canvas)
  root.append(stage)
  root.append(el('div', 'idle-footnote', `全公司共 ${view.org?.counts?.bots || view.members.length} 位 Bot，空闲 ${live.idleBotsCount} 位已自动隐藏`))

  requestAnimationFrame(() => drawGraphEdges(canvas, svg, live.edges || []))
  if (graphResizeObs) graphResizeObs.disconnect()
  if (typeof ResizeObserver === 'function') {
    graphResizeObs = new ResizeObserver(() => drawGraphEdges(canvas, svg, live.edges || []))
    graphResizeObs.observe(canvas)
  }
}

// === View B: 已完成目标与 Token / Agent 消耗 ===
function renderCompleted() {
  const root = $('view')
  const completed = view.completed || {total: 0, totalTokens: 0, agents: [], goals: [], excluded: []}
  const matchGoal = g =>
    (!project() || g.projects.includes(project())) &&
    matches(g.key, g.title, g.owner, ...g.projects, ...g.agents.map(a => a.agent + ' ' + a.model))
  const filtered = completed.goals.filter(matchGoal)
  const excluded = (completed.excluded || []).filter(matchGoal)
  const filteredTokens = filtered.reduce((sum, g) => sum + (g.tokens || 0), 0)

  const agMap = new Map()
  for (const g of filtered) {
    for (const a of g.agents || []) {
      const cur = agMap.get(a.agent) || {agent: a.agent, calls: 0, models: new Set()}
      cur.calls += a.calls || 0
      if (a.model) cur.models.add(a.model)
      agMap.set(a.agent, cur)
    }
  }
  const agList = [...agMap.values()].sort((a, b) => b.calls - a.calls)
  const agentPrimary = agList.length
    ? agList.map(a => `${agentLabel(a.agent)} ${a.calls}`).join(' / ')
    : '0'
  const agentDetail = agList.length
    ? [...new Set(agList.flatMap(a => [...a.models]))].slice(0, 3).join(' · ') || '参与 AI Agent（次）'
    : '暂无 Worker 调用'

  const firstPassCount = filtered.filter(g => (g.reworkRounds || 0) === 0).length
  const firstPassText = filtered.length ? Math.round((firstPassCount / filtered.length) * 100) + '%' : '—'

  root.append(append(el('div', 'kpi-grid'),
    append(el('div', 'kpi'), el('b', 'good', filtered.length), el('span', '', '已完成业务目标')),
    append(el('div', 'kpi'), el('b', 'blue', fmtTokens(filteredTokens)), el('span', '', '累计 Token 消耗')),
    append(el('div', 'kpi'), el('b', 'good', firstPassText), el('span', '', `一次通过率 (${firstPassCount}/${filtered.length})`)),
    append(el('div', 'kpi'), el('b', 'purple', agentPrimary), el('span', '', agentDetail))
  ))

  // Project Token Breakdown Bar (when not narrowed to a single project and tokens > 0)
  const breakdown = !project() ? (completed.projectBreakdown || []) : []
  if (breakdown.length && filteredTokens > 0) {
    const card = el('div', 'breakdown-card')
    const bar = el('div', 'breakdown-bar')
    const legend = el('div', 'breakdown-legend')
    breakdown.forEach((row, idx) => {
      const color = BREAKDOWN_COLORS[idx % BREAKDOWN_COLORS.length]
      const seg = el('div', 'breakdown-seg')
      seg.style.flex = String(row.tokens)
      seg.style.background = color
      seg.title = `${row.name}: ${fmtTokens(row.tokens)} (${row.pct}%)`
      bar.append(seg)
      const dot = el('span', 'legend-dot')
      dot.style.background = color
      legend.append(append(el('span', 'legend-item'), dot, el('span', '', `${row.name} ${row.pct}% (${fmtTokens(row.tokens)})`)))
    })
    append(card,
      append(el('div', 'node-top'), el('span', 'node-title', '按项目 Token 消耗占比'), el('span', 'muted', '仅计已采集会话')),
      bar, legend
    )
    root.append(card)
  }

  if (!filtered.length) {
    root.append(el('div', 'empty', '当前筛选范围内暂无已完成的业务目标。'))
  }

  function renderGoalCard(g, muted = false) {
    const details = el('details', 'goal-card')
    const key = 'done/' + g.key
    details.open = expanded.has(key)
    details.ontoggle = () => { if (details.open) expanded.add(key); else expanded.delete(key) }

    const summary = el('summary')
    const title = (g.root ? `#${g.root} ` : '') + g.title
    const tags = el('div', 'node-tags')
    if (g.tokens > 0) {
      tags.append(el('span', 'pill token', `Token ${fmtTokens(g.tokens)}${g.tokenSource === 'context' ? ' (会话)' : ''}`))
    } else if (g.workerCount > 0) {
      tags.append(el('span', 'pill neutral', 'Token 未采集'))
    } else {
      tags.append(el('span', 'pill neutral', muted ? ({drill: '演练单', approval: '审批卡', admin: '授权/确认单'}[g.kind] || '流程单') : '纯会话闭环'))
    }
    if (g.agents.length) {
      for (const ag of g.agents) {
        tags.append(agentPill(ag.agent, ag.model, ag.calls > 1 ? `×${ag.calls}` : ''))
      }
    }
    if (!muted) {
      if ((g.reworkRounds || 0) > 0) tags.append(el('span', 'pill warn', `返工 ${g.reworkRounds} 轮`))
      else if (g.workerCount > 0) tags.append(el('span', 'pill good', '一次通过'))
      const dur = fmtDuration(g.durationMs)
      if (dur) tags.append(el('span', 'pill neutral', `耗时 ${dur}`))
    }
    if (g.strategic && !muted) tags.append(el('span', 'pill good', g.key.startsWith('GOAL-') ? '总部战略' : '跨项目目标'))

    append(summary,
      append(el('div', 'goal-head'),
        el('span', 'goal-title', title),
        el('span', 'muted', fmtTime(g.at))
      ),
      el('div', 'muted', [g.projects.join(' / '), g.owner, `${g.itemsCount} 单`, g.workerCount ? `${g.workerCount} Worker` : ''].filter(Boolean).join(' · ')),
      tags
    )
    const body = el('div', 'goal-body')
    for (const item of g.items || []) {
      const dispatchSummary = (item.dispatches || []).map(d =>
        [agentLabel(d.agent), d.model, d.tokens ? fmtTokens(d.tokens) : ''].filter(Boolean).join(' · ')
      ).filter(Boolean)
      const row = el('div', 'goal-item-row')
      append(row,
        el('span', '', `#${item.n} ${item.role}${item.stage ? ' · ' + item.stage : ''}`),
        el('span', 'muted', dispatchSummary.join(' / ') || item.status)
      )
      body.append(row)
    }
    append(details, summary, body)
    return details
  }

  for (const g of filtered) root.append(renderGoalCard(g, false))

  if (excluded.length) {
    const fold = el('details', 'goal-card')
    fold.style.marginTop = '12px'
    fold.open = expanded.has('excluded-closed')
    fold.ontoggle = () => { if (fold.open) expanded.add('excluded-closed'); else expanded.delete('excluded-closed') }
    const sum = el('summary')
    sum.append(el('div', 'muted', `已自动过滤 ${excluded.length} 条非业务目标记录（审批卡 / 授权确认散单 / 演练单）· 点击展开`))
    const box = el('div', 'goal-body')
    box.style.paddingTop = '8px'
    for (const g of excluded) box.append(renderGoalCard(g, true))
    append(fold, sum, box)
    root.append(fold)
  }
}

// === View A: 公司总体静态情况 & 组织架构 ===
function renderOrg() {
  const root = $('view')
  const org = view.org
  if (!org) { root.append(el('div', 'empty', '暂未读取到公司组织配置。')); return }
  const c = org.counts

  root.append(append(el('div', 'kpi-grid'),
    append(el('div', 'kpi'), el('b', 'good', c.bots), el('span', '', '正式 Bot 总数')),
    append(el('div', 'kpi'), el('b', 'blue', c.projects), el('span', '', `项目（${c.privateProjects}私 / ${c.publicProjects}开）`)),
    append(el('div', 'kpi'), el('b', 'purple', c.groups), el('span', '', '项目组 / 群')),
    append(el('div', 'kpi'), el('b', '', c.strategicGoals), el('span', '', '总部战略目标'))
  ))

  // CEO Strategic Panorama: 1) Company-level Strategic Campaigns (OKR / KR)
  root.append(append(el('div', 'sec-head'),
    el('h2', '', '公司经营战略 · 季度战役（CEO 视角）'),
    el('span', 'muted', `${org.strategicGoals.length} 项战略战役`)
  ))
  if (!org.strategicGoals.length) {
    root.append(el('div', 'empty', '暂无登记的公司级战略目标（在经营管理群决议后用 v4.py goal create 登记）'))
  } else {
    for (const g of org.strategicGoals) {
      const card = el('div', 'strat-card')
      const ms = g.milestones || []
      const doneMs = ms.filter(m => m.status === 'done').length
      const pct = ms.length ? Math.round((doneMs / ms.length) * 100) : 0
      const statusText = {active: '推进中', completed: '已完成', paused: '已暂停', canceled: '已取消'}[g.status] || g.status
      const kpiTags = el('div', 'node-tags')
      kpiTags.append(
        el('span', 'pill good', g.key),
        el('span', 'pill neutral', `牵头 ${g.lead_project}`),
        el('span', 'pill neutral', `KR 达成 ${doneMs}/${ms.length}`),
        g.tokensTotal > 0 ? el('span', 'pill token', `累计投入 ${fmtTokens(g.tokensTotal)}`) : '',
        g.reworkTotal > 0 ? el('span', 'pill warn', `累计返工 ${g.reworkTotal} 轮`) : el('span', 'pill good', '返工可控')
      )
      const track = append(el('div', 'progress-track'), (() => {
        const fill = el('div', 'progress-fill')
        fill.style.width = Math.max(pct, g.activeWorkCount ? 15 : 6) + '%'
        return fill
      })())
      append(card,
        append(el('div', 'node-top'),
          el('span', 'node-title', g.title),
          el('span', 'pill ' + statusTone(statusText), statusText)
        ),
        g.objective ? el('div', 'strat-obj', g.objective) : '',
        kpiTags,
        track
      )
      if (ms.length) {
        const ul = el('ul', 'ms-list')
        for (const m of ms) {
          const icon = m.status === 'done' ? '✓' : m.status === 'in_progress' ? '●' : m.status === 'blocked' ? '!' : '○'
          ul.append(el('li', m.status === 'done' ? 'good' : m.status === 'blocked' ? 'bad' : 'muted', `${icon} ${m.name}${m.note ? ' · ' + m.note : ''}`))
        }
        card.append(ul)
      }
      if (g.blocker?.text) {
        const sev = g.blocker.severity || 'muted'
        const brow = el('div', 'blocker-row ' + sev)
        brow.append(el('span', '', g.blocker.text))
        if (g.blocker.workId || g.blocker.bot) {
          const go = el('button', 'btn primary', '查看实时进展 →')
          go.onclick = () => jumpToLive(g.blocker.workId, g.blocker.bot)
          brow.append(go)
        }
        card.append(brow)
      }
      root.append(card)
    }
  }

  // CEO Strategic Panorama: 2) 5 Product Lines Portfolio Matrix
  const portfolioProjects = org.projects.filter(p => !project() || p.code === project())
  if (portfolioProjects.length) {
    root.append(append(el('div', 'sec-head'),
      el('h2', '', '产品线战略矩阵（定位 · 算力投向 · 交付健康）'),
      el('span', 'muted', `${portfolioProjects.length} 条产品线`)
    ))
    const pGrid = el('div', 'portfolio-grid')
    const kindLabel = {personal_ai: '个人 AI', analytics: '企业数据分析', creative: '创作工具', industrial: '工业软件', open_source: '开源组件', general: '通用产品'}
    for (const p of portfolioProjects) {
      const m = p.metrics || {}
      const pc = el('div', 'portfolio-card')
      const pTags = el('div', 'node-tags')
      pTags.append(
        el('span', 'pill neutral', kindLabel[p.kind] || p.kind),
        el('span', 'pill ' + (m.activeGoals > 0 || m.liveWorks > 0 ? 'blue' : 'neutral'),
          m.activeGoals || m.liveWorks ? `在推 ${m.activeGoals} 目标 / ${m.liveWorks} Work` : '当前静默'),
        el('span', 'pill neutral', `已交付 ${m.completedGoals || 0}`),
        m.tokens > 0 ? el('span', 'pill token', `算力 ${fmtTokens(m.tokens)} · ${m.tokenPct}%`) : ''
      )
      if (p.github?.failedCi) pTags.append(el('span', 'pill bad', `CI 失败 ${p.github.failedCi}`))
      if (p.github?.stalePr) pTags.append(el('span', 'pill warn', `滞留 PR ${p.github.stalePr}`))
      append(pc,
        append(el('div', 'node-top'),
          el('span', 'node-title', `${p.name}`),
          el('span', 'muted', `${p.members.length} Bot · ${p.lead}`)
        ),
        p.description ? el('div', 'portfolio-desc', p.description) : '',
        pTags
      )
      pGrid.append(pc)
    }
    root.append(pGrid)
  }

  // Bot Organization Architecture Tree
  root.append(append(el('div', 'sec-head'),
    el('h2', '', 'Bot 组织架构'),
    el('span', 'muted', `${c.groups} 组 · ${c.bots} 人`)
  ))

  if (org.hq) {
    const hq = el('div', 'hq-card')
    const cmd = org.hq.lead
    append(hq,
      append(el('div', 'node-top'),
        el('span', 'node-title', `${org.hq.name} · ${cmd?.name || 'Commander'}`),
        el('span', 'pill neutral', org.hq.group)
      ),
      el('div', 'node-sub', '职责：公司战略目标、跨项目里程碑、预算与红线决策'),
      cmd ? append(el('div', 'node-tags'),
        agentPill(cmd.agent || 'codex', cmd.model || '默认模型', cmd.effort || ''),
        el('span', 'pill ' + (cmd.verified ? 'good' : 'warn'), cmd.verified ? '已核实' : '未核实')
      ) : ''
    )
    root.append(hq)
  }

  const tree = el('ul', 'org-tree')
  for (const p of org.projects) {
    if (project() && p.code !== project()) continue
    if (!matches(p.name, p.code, p.group, p.lead, ...p.members.map(m => m.name + ' ' + m.model))) continue
    const li = el('li')
    const card = el('div', 'proj-card')
    const headerTags = append(el('div', 'node-tags'),
      el('span', 'pill ' + (p.visibility === 'public' ? 'blue' : 'neutral'), p.visibility === 'public' ? '开源' : '私有'),
      el('span', 'pill neutral', `${p.members.length} Bot`)
    )
    const gh = p.github
    if (gh) {
      if (gh.ciFailed > 0 || gh.ciFailedMain > 0) headerTags.append(el('span', 'pill bad', `CI 失败 ${gh.ciFailed || gh.ciFailedMain}`))
      if (gh.reviewPr > 0) headerTags.append(el('span', 'pill warn', `${gh.reviewPr} PR 待审`))
      else if (gh.stalePr > 0) headerTags.append(el('span', 'pill warn', `${gh.stalePr} PR 长期未动`))
      else if (gh.openPr > 0) headerTags.append(el('span', 'pill blue', `${gh.openPr} 开放 PR`))
      if (gh.releaseTag) headerTags.append(el('span', 'pill good', gh.releaseTag))
    }
    append(card,
      append(el('div', 'node-top'),
        el('span', 'node-title', `${p.name} (${p.code})`),
        headerTags
      ),
      el('div', 'node-sub', `${p.group} · 负责人 ${p.lead}${p.repo ? ' · ' + p.repo : ''}`)
    )
    const grid = el('div', 'member-grid')
    for (const m of p.members) {
      const chip = el('div', 'member-chip')
      const liveDot = m.running || m.bot?.working ? el('span', 'pill good', '运行中') :
        m.bot?.failed ? el('span', 'pill bad', '异常') : ''
      append(chip,
        append(el('div', 'name'), el('span', '', m.name), liveDot),
        el('div', 'role', m.roleLabel || (m.lead ? '项目负责人' : '成员')),
        append(el('div', 'model-line'), agentPill(m.agent || 'codex', m.model || ''))
      )
      grid.append(chip)
    }
    card.append(grid)
    li.append(card)
    tree.append(li)
  }
  root.append(tree)

  // Stale worktree hygiene control
  const wtBar = append(el('div', 'sec-head'),
    el('h2', '', '工作树生命周期（返工复用 · QA 关单即删 · DEV 24h 冷却 · 脏树保护）')
  )
  const checkWt = el('button', 'btn', '扫描工作树状态')
  const pruneWt = el('button', 'btn danger', '清理已关单干净工作树')
  checkWt.onclick = () => void execAction('action:pruneWorktrees', {apply: false}, checkWt)
  pruneWt.onclick = () => void execAction('action:pruneWorktrees', {apply: true}, pruneWt)
  wtBar.append(append(el('div', 'drawer-row'), checkWt, pruneWt))
  root.append(wtBar)
}

function render() {
  if (!view || view.loading || disconnected) return
  if (view.error) {
    $('view').replaceChildren(el('div', 'empty', view.error))
    $('coverage').textContent = '待核实'
    $('clock').textContent = ''
    return
  }
  const selected = project()
  $('project').replaceChildren(new Option('全公司', ''), ...(view.teams || []).map(t => new Option(t.name, t.code)))
  $('project').value = (view.teams || []).some(t => t.code === selected) ? selected : ''
  for (const b of nav) b.setAttribute('aria-pressed', String(b.dataset.tab === tab))
  $('toolbar').hidden = tab === 'live'

  renderHeaderHealth()
  renderQuotaBar()
  $('view').replaceChildren()
  if (tab === 'live') renderLive()
  else if (tab === 'completed') renderCompleted()
  else renderOrg()
}

async function read() {
  if (busy) { again = true; return }
  busy = true
  try {
    const result = await api.plugin.request('overview', {}, {timeoutMs: 6000})
    const change = !view || result.revision !== view.revision || result.at !== view.at || disconnected
    disconnected = false
    view = result
    if (change) render()
  } catch {
    disconnected = true
    showToast('插件连接中断，请检查 Orca 后台或点击刷新。', true)
    $('coverage').textContent = '已断开'
  } finally {
    busy = false
    if (again) { again = false; void read() }
  }
}

function save() {
  api.host.call('storage.set', {key: 'display', value: {tab, project: project()}}).catch(() => {})
}

for (const b of nav) {
  b.onclick = () => {
    tab = b.dataset.tab
    drawerKey = ''
    save()
    render()
    window.scrollTo(0, 0)
  }
}
$('coverage').onclick = () => {
  $('sources').hidden = !$('sources').hidden
  $('coverage').setAttribute('aria-expanded', String(!$('sources').hidden))
}
$('project').onchange = () => { save(); render() }
$('search').oninput = render
$('refresh').onclick = async () => {
  $('refresh').disabled = true
  try { await api.plugin.request('refresh', {}); $('clock').textContent = '刷新中…' }
  catch { showToast('无法发起刷新', true) }
  finally { setTimeout(() => { $('refresh').disabled = false; void read() }, 800) }
}
const redrawLive = () => {
  if (tab === 'live' && view?.live) {
    const canvas = document.querySelector('.graph-canvas')
    const svg = document.querySelector('.graph-svg')
    drawGraphEdges(canvas, svg, view.live.edges || [])
  }
}
window.addEventListener('resize', redrawLive)
window.visualViewport?.addEventListener('resize', redrawLive)

async function start() {
  if (!api?.plugin) {
    showToast('请在 Orca 桌面端打开「公司运行」面板。', true)
    return
  }
  try {
    const {value} = await api.host.call('storage.get', {key: 'display'})
    if (nav.some(b => b.dataset.tab === value?.tab)) tab = value.tab
    if (typeof value?.project === 'string' && value.project) {
      $('project').add(new Option(value.project, value.project))
      $('project').value = value.project
    }
  } catch {}
  api.plugin.on('changed', () => void read())
  void read()
  setInterval(read, 8000)
}
void start()

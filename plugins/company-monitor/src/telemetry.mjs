import {DatabaseSync} from 'node:sqlite'
import {existsSync} from 'node:fs'
import {homedir} from 'node:os'
import {join} from 'node:path'
import {ref, label} from './safe.mjs'

const ORCA_DIR = join(homedir(), 'Library', 'Application Support', 'Orca')

function openRo(file) {
  if (!existsSync(file)) return null
  try {
    return new DatabaseSync(file, {open: true, readOnly: true})
  } catch {
    return null
  }
}

export function extractSessionModel(rec) {
  if (!rec || typeof rec !== 'object') return ''
  const direct = label(rec.options?.model || rec.model, 80)
  if (direct) return direct
  const chain = Array.isArray(rec.providerHandleChain) ? rec.providerHandleChain : []
  for (let i = chain.length - 1; i >= 0; i--) {
    const raw = chain[i]?.handle?.resumeCursor
    if (typeof raw !== 'string' || !raw.includes('model')) continue
    try {
      const cur = JSON.parse(raw)
      const m = label(cur?.model, 80)
      if (m) return m
    } catch {}
  }
  return ''
}

function parseTurnTokens(payloadStr) {
  try {
    const obj = JSON.parse(payloadStr)
    const used = obj?.body?.contextUsage?.used
    if (!used || typeof used !== 'object') return null
    if (used.kind === 'report' && Number.isFinite(used.usedTokens) && used.usedTokens > 0) {
      return {kind: 'report', tokens: Math.round(used.usedTokens)}
    }
    if (used.usage && typeof used.usage === 'object') {
      const inp = Number(used.usage.inputTokens) || 0
      const out = Number(used.usage.outputTokens) || 0
      const cache = Number(used.usage.cacheReadInputTokens) || 0
      const sum = inp + out + cache
      if (sum > 0) return {kind: 'usage', tokens: Math.round(sum)}
    }
  } catch {}
  return null
}

/**
 * Read-only local Orca SQLite telemetry:
 * - Bot default agent/model/effort/paused from profile-state.db
 * - Dispatch -> session/model/worktree/state from orchestration.db
 * - Session -> token usage from agent-session-domain.db
 * Gracefully degrades to empty maps when DBs are unavailable (e.g. unit tests).
 */
export function readLocalTelemetry(orcaDir = ORCA_DIR) {
  const bots = new Map()
  const dispatches = new Map()
  const sessionTokens = new Map()
  const sessionMeta = new Map()

  const profileDb = openRo(join(orcaDir, 'profiles', 'local-default', 'profile-state.db'))
  if (profileDb) {
    try {
      const row = profileDb.prepare('SELECT payload FROM profile_state_documents WHERE domain = ?').get('bots')
      if (row?.payload) {
        const list = JSON.parse(row.payload)
        for (const b of Array.isArray(list) ? list : []) {
          if (!b?.id) continue
          bots.set(b.id, {
            id: ref(b.id),
            name: label(b.name, 80),
            agent: ref(b.agent) || 'codex',
            model: label(b.launch?.model, 80),
            effort: ref(b.launch?.options?.effort),
            paused: b.paused === true,
            chatSessionId: ref(b.chatSessionId)
          })
        }
      }
    } catch {}
    finally { profileDb.close() }
  }

  const orchDb = openRo(join(orcaDir, 'orchestration.db'))
  if (orchDb) {
    try {
      for (const r of orchDb.prepare('SELECT origin_dispatch_id, owner_dispatch_id, endpoint_incarnation, worktree_id FROM worker_terminal_resources').all()) {
        const sid = typeof r.endpoint_incarnation === 'string' && r.endpoint_incarnation.startsWith('structured:')
          ? r.endpoint_incarnation.slice('structured:'.length) : ''
        for (const id of [r.origin_dispatch_id, r.owner_dispatch_id].filter(Boolean)) {
          const prev = dispatches.get(id) || {}
          dispatches.set(id, {
            ...prev,
            sessionId: sid || prev.sessionId || '',
            worktreeId: r.worktree_id || prev.worktreeId || ''
          })
        }
      }
      for (const r of orchDb.prepare('SELECT dispatch_id, state, model, reason FROM worker_dock_facts').all()) {
        if (!r.dispatch_id) continue
        const prev = dispatches.get(r.dispatch_id) || {}
        dispatches.set(r.dispatch_id, {
          ...prev,
          model: label(r.model, 80) || prev.model || '',
          dockState: ref(r.state) || prev.dockState || '',
          reason: label(r.reason, 120) || prev.reason || ''
        })
      }
    } catch {}
    finally { orchDb.close() }
  }

  const sessDb = openRo(join(orcaDir, 'agent-session-domain.db'))
  if (sessDb) {
    try {
      for (const r of sessDb.prepare('SELECT session_id, record_json FROM agent_session_records').all()) {
        try {
          const rec = JSON.parse(r.record_json)
          sessionMeta.set(r.session_id, {
            agent: ref(rec.provider) || '',
            model: extractSessionModel(rec),
            effort: ref(rec.options?.effort) || ''
          })
        } catch {}
      }
      const neededSessions = new Set()
      for (const d of dispatches.values()) if (d.sessionId) neededSessions.add(d.sessionId)
      for (const b of bots.values()) if (b.chatSessionId) neededSessions.add(b.chatSessionId)

      const stmt = sessDb.prepare("SELECT payload_json FROM journal_items WHERE session_id = ? AND kind = 'turn'")
      for (const sid of neededSessions) {
        let peakReport = 0, sumUsage = 0, turns = 0
        for (const row of stmt.all(sid)) {
          const parsed = parseTurnTokens(row.payload_json)
          if (!parsed) continue
          turns++
          if (parsed.kind === 'report') peakReport = Math.max(peakReport, parsed.tokens)
          else sumUsage += parsed.tokens
        }
        const total = sumUsage || peakReport
        if (total > 0) {
          sessionTokens.set(sid, {tokens: total, source: sumUsage ? 'usage' : 'context', turns})
        }
      }
    } catch {}
    finally { sessDb.close() }
  }

  for (const [id, info] of dispatches) {
    const meta = info.sessionId ? sessionMeta.get(info.sessionId) : null
    const tok = info.sessionId ? sessionTokens.get(info.sessionId) : null
    if (meta) {
      if (!info.agent && meta.agent) info.agent = meta.agent
      if (!info.model && meta.model) info.model = meta.model
      if (!info.effort && meta.effort) info.effort = meta.effort
    }
    if (!info.agent && info.model) {
      info.agent = info.model.startsWith('gemini-') || info.model.startsWith('claude-') ? 'antigravity' : 'codex'
    }
    if (tok) {
      info.tokens = tok.tokens
      info.tokenSource = tok.source
      info.turns = tok.turns
    }
    dispatches.set(id, info)
  }

  for (const [id, bot] of bots) {
    const meta = bot.chatSessionId ? sessionMeta.get(bot.chatSessionId) : null
    if (meta) {
      if (!bot.model && meta.model) bot.model = meta.model
      if (!bot.effort && meta.effort) bot.effort = meta.effort
    }
    bots.set(id, bot)
  }

  return {available: bots.size > 0 || dispatches.size > 0, bots, dispatches, sessionTokens}
}

#!/usr/bin/env node
/**
 * Zero-dependency stdio MCP Server (`company-ops`) contributed by company-monitor.
 * Exposes bounded, validated company management tools backed by orca-v4 & Orca CLI
 * without bypassing any authorization, locking, or approval rules.
 */
import {execFile} from 'node:child_process'
import {promisify} from 'node:util'
import {join} from 'node:path'
import {ROOT, loadConfig, loadModelState, loadStrategicGoals} from './company.mjs'
import {query, quotaFromAccounts} from './cli.mjs'
import {handoffWorker, switchBotAgent, switchAllBots, stopWorker, pythonBin} from './actions.mjs'

const execute = promisify(execFile)
const V4 = join(ROOT, 'orca-v4', 'v4.py')

async function runV4(args, timeout = 90000) {
  const {stdout, stderr} = await execute(pythonBin(), ['-B', V4, ...args], {
    cwd: ROOT, timeout, maxBuffer: 4 * 1024 * 1024, shell: false, encoding: 'utf8'
  })
  const text = (stdout || stderr || '').trim()
  const lines = text.split('\n').filter(Boolean)
  for (let i = lines.length - 1; i >= 0; i--) {
    try { return JSON.parse(lines[i]) } catch {}
  }
  return {output: text.slice(0, 2000)}
}

export const TOOLS = [
  {
    name: 'company_status',
    description: '只读获取 personal-ai-company 的组织规模、实时双平台额度（Codex / AGY Gemini）和总部战略目标列表。',
    inputSchema: {type: 'object', properties: {}, additionalProperties: false}
  },
  {
    name: 'company_goal_list',
    description: '列出总部战略目标（GOAL-*）、里程碑进度以及下挂到项目组的执行单索引。',
    inputSchema: {type: 'object', properties: {}, additionalProperties: false}
  },
  {
    name: 'company_goal_create',
    description: '创建新的总部战略目标（GOAL-*）并指定牵头项目。调用前请先用 company_goal_list 检查：若同项目组已存在活跃战略，应优先用 company_goal_milestone + company_goal_attach 演化新阶段，避免重复建战略（确属独立新战役才传 force_new=true）。',
    inputSchema: {
      type: 'object',
      required: ['key', 'title', 'objective', 'projects', 'lead_project'],
      properties: {
        key: {type: 'string', description: '战略目标编号，如 GOAL-2026Q4-002'},
        title: {type: 'string', description: '战略目标标题'},
        objective: {type: 'string', description: '战略目标与成功标准'},
        projects: {type: 'array', items: {type: 'string'}, description: '参与项目代码列表，如 ["SUT","CHUANGZE"]'},
        lead_project: {type: 'string', description: '牵头落地项目代码，必须在 projects 内'},
        milestones: {type: 'array', items: {type: 'string'}, description: '高层战略里程碑列表'},
        create_item: {type: 'boolean', description: '是否同时在 Commander 下创建唯一总部战略母单'},
        force_new: {type: 'boolean', description: '确属独立新战役时跳过同项目组活跃战略防重校验'}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_goal_attach',
    description: '将项目侧具体实现单关联到总部战略目标，仅作进度索引，不向总部新建实现单。',
    inputSchema: {
      type: 'object',
      required: ['key', 'project'],
      properties: {
        key: {type: 'string', description: '总部战略目标编号，如 GOAL-2026Q4-001'},
        project: {type: 'string', description: '项目代码，如 SUT / CHUANGZE / MIORVIA / MECHLENS / IDP'},
        item: {type: 'integer', description: '项目侧 Orca Item 单号'},
        ref: {type: 'string', description: '项目业务编号，如 SUT-CROSS-20261223-003'},
        note: {type: 'string', description: '简短说明'}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_goal_milestone',
    description: '更新总部战略目标下某个里程碑的状态与备注。',
    inputSchema: {
      type: 'object',
      required: ['key', 'name', 'status'],
      properties: {
        key: {type: 'string'},
        name: {type: 'string', description: '里程碑名称'},
        status: {type: 'string', enum: ['pending', 'in_progress', 'done', 'blocked']},
        note: {type: 'string'}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_handoff_worker',
    description: '停止因额度耗尽或异常停摆的 Worker，并在同一工作树无缝转交至指定 AI Agent（如 antigravity）续跑，同步维护验收回执链。',
    inputSchema: {
      type: 'object',
      required: ['bot', 'item'],
      properties: {
        bot: {type: 'string', description: '执行子单的 Bot 名称，如 SUT-Dev / chuangze-Dev'},
        item: {type: 'integer', description: '子单 Orca Item 数字单号'},
        target_agent: {type: 'string', enum: ['antigravity', 'codex'], default: 'antigravity'},
        model: {type: 'string', description: '可选模型 ID，如 gemini-4-neon / gemini-helium / gpt-6.2-sol / gpt-6.3-astra'},
        effort: {type: 'string', enum: ['low', 'medium', 'high', 'xhigh']},
        switch_bot: {type: 'boolean', description: '是否同步切换该 Bot 主聊天默认引擎'}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_switch_bot',
    description: '切换单个或全部 Bot 的默认 AI Agent 与模型（如 Codex 耗尽时切至 antigravity）。',
    inputSchema: {
      type: 'object',
      required: ['agent'],
      properties: {
        agent: {type: 'string', enum: ['antigravity', 'codex']},
        bot: {type: 'string', description: '留空则切换全部 18 位 Bot'},
        model: {type: 'string'},
        effort: {type: 'string', enum: ['low', 'medium', 'high', 'xhigh']}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_stop_worker',
    description: '停止并围栏指定的运行中 Orca Worker（ctx_*）。',
    inputSchema: {
      type: 'object',
      required: ['dispatch_id'],
      properties: {
        dispatch_id: {type: 'string', description: 'Worker Dispatch ID，如 ctx_78e545aa5a54'}
      },
      additionalProperties: false
    }
  },
  {
    name: 'company_worktrees_list',
    description: '盘点本机 Orca Git 子工作树，区分活跃、冷却中（DEV 24h）、可安全回收、含未提交改动（dirty 保护）及受保护工作树。',
    inputSchema: {type: 'object', properties: {}, additionalProperties: false}
  },
  {
    name: 'company_worktrees_prune',
    description: '回收已关单且工作区干净的受管子工作树（自动保护含未提交/未推送改动的工作树；默认 apply=false 仅预览）。',
    inputSchema: {
      type: 'object',
      properties: {
        apply: {type: 'boolean', description: '为 true 时实际执行 orca worktree rm --delete-branch 清理；默认 false 仅预览'},
        include_cooling: {type: 'boolean', description: '是否同时清理仍处于 24h 冷却期的干净 DEV 工作树'}
      },
      additionalProperties: false
    }
  }
]

export async function callTool(name, args = {}) {
  switch (name) {
    case 'company_status': {
      const [cfg, modelState, goals] = await Promise.all([loadConfig(), loadModelState(), loadStrategicGoals()])
      let liveQuota = {}
      try { liveQuota = quotaFromAccounts(await query('accounts')) } catch {}
      return {
        organization: {
          bots: cfg.roles.length,
          projects: cfg.teams.length - 1,
          groups: cfg.teams.length,
          teamList: cfg.teams.map(t => ({code: t.code, name: t.name, lead: t.lead, members: t.members.length}))
        },
        quota: {...modelState.quota, ...liveQuota},
        strategicGoals: goals
      }
    }
    case 'company_goal_list':
      return {schema: '5.3', goals: await loadStrategicGoals()}
    case 'company_goal_create': {
      const cmd = [
        'goal', 'create', String(args.key),
        '--title', String(args.title),
        '--objective', String(args.objective),
        '--projects', ...(Array.isArray(args.projects) ? args.projects.map(String) : []),
        '--lead-project', String(args.lead_project)
      ]
      for (const m of Array.isArray(args.milestones) ? args.milestones : []) cmd.push('--milestone', String(m))
      if (args.create_item) cmd.push('--create-item')
      if (args.force_new) cmd.push('--force-new')
      return await runV4(cmd)
    }
    case 'company_goal_attach': {
      const cmd = ['goal', 'attach', String(args.key), '--project', String(args.project)]
      if (Number.isSafeInteger(args.item) && args.item > 0) cmd.push('--item', String(args.item))
      if (args.ref) cmd.push('--ref', String(args.ref))
      if (args.note) cmd.push('--note', String(args.note))
      return await runV4(cmd)
    }
    case 'company_goal_milestone': {
      const cmd = ['goal', 'milestone', String(args.key), String(args.name), '--status', String(args.status)]
      if (args.note) cmd.push('--note', String(args.note))
      return await runV4(cmd)
    }
    case 'company_handoff_worker':
      return await handoffWorker({
        bot: String(args.bot),
        item: Number(args.item),
        targetAgent: args.target_agent || 'antigravity',
        model: args.model || '',
        effort: args.effort || '',
        switchBot: Boolean(args.switch_bot)
      })
    case 'company_switch_bot':
      if (args.bot) {
        return await switchBotAgent({
          bot: String(args.bot), agent: String(args.agent),
          model: args.model || '', effort: args.effort || ''
        })
      }
      return await switchAllBots({
        agent: String(args.agent), model: args.model || '', effort: args.effort || ''
      })
    case 'company_stop_worker':
      return await stopWorker({dispatchId: String(args.dispatch_id)})
    case 'company_worktrees_list':
      return await runV4(['worktrees', 'list'])
    case 'company_worktrees_prune': {
      const cmd = ['worktrees', 'prune']
      if (args.apply) cmd.push('--apply')
      if (args.include_cooling) cmd.push('--include-cooling')
      return await runV4(cmd)
    }
    default:
      throw new Error('未知工具: ' + name)
  }
}

export async function handleRpc(msg) {
  if (!msg || typeof msg !== 'object') return null
  const {id, method, params} = msg
  if (method === 'notifications/initialized' || method === 'notifications/cancelled') return null
  try {
    if (method === 'initialize') {
      return {
        jsonrpc: '2.0', id,
        result: {
          protocolVersion: params?.protocolVersion || '2024-11-05',
          capabilities: {tools: {}},
          serverInfo: {name: 'company-ops', version: '0.4.2'}
        }
      }
    }
    if (method === 'ping') return {jsonrpc: '2.0', id, result: {}}
    if (method === 'tools/list') return {jsonrpc: '2.0', id, result: {tools: TOOLS}}
    if (method === 'tools/call') {
      const data = await callTool(params?.name, params?.arguments || {})
      return {
        jsonrpc: '2.0', id,
        result: {content: [{type: 'text', text: JSON.stringify(data, null, 2)}], isError: false}
      }
    }
    if (id !== undefined) {
      return {jsonrpc: '2.0', id, error: {code: -32601, message: 'Method not found: ' + method}}
    }
    return null
  } catch (err) {
    if (method === 'tools/call' && id !== undefined) {
      return {
        jsonrpc: '2.0', id,
        result: {content: [{type: 'text', text: '执行失败：' + (err?.message || String(err))}], isError: true}
      }
    }
    if (id !== undefined) {
      return {jsonrpc: '2.0', id, error: {code: -32000, message: err?.message || String(err)}}
    }
    return null
  }
}

function startStdio() {
  let buf = ''
  process.stdin.setEncoding('utf8')
  const dispatch = async raw => {
    const trimmed = raw.trim()
    if (!trimmed) return
    try {
      const msg = JSON.parse(trimmed)
      const res = await handleRpc(msg)
      if (res) process.stdout.write(JSON.stringify(res) + '\n')
    } catch {}
  }
  process.stdin.on('data', chunk => {
    buf += chunk
    while (true) {
      if (buf.startsWith('Content-Length:')) {
        const sep = buf.indexOf('\r\n\r\n')
        if (sep === -1) break
        const m = /Content-Length:\s*(\d+)/i.exec(buf.slice(0, sep))
        const len = m ? Number(m[1]) : 0
        const bodyStart = sep + 4
        if (Buffer.byteLength(buf.slice(bodyStart), 'utf8') < len) break
        const body = buf.slice(bodyStart, bodyStart + len)
        buf = buf.slice(bodyStart + len)
        void dispatch(body)
      } else {
        const nl = buf.indexOf('\n')
        if (nl === -1) break
        const line = buf.slice(0, nl)
        buf = buf.slice(nl + 1)
        void dispatch(line)
      }
    }
  })
}

const isMain = process.argv[1] && import.meta.url.endsWith(process.argv[1].replaceAll('\\', '/'))
if (isMain) startStdio()

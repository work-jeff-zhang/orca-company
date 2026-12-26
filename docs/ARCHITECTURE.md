# Architecture · orca-company

本文档面向开发者与开源使用者，说明 `orca-company` 的分层设计、核心约束、动态派发与双门禁机制。

---

## 1. 总体分层

```mermaid
flowchart TB
    Owner["Owner (CEO)"] -->|"预算 / 扩范围确认 · 按任务暂停停止"| OrcaUI["Orca Desktop + company-monitor v0.5.1"]
    Owner -->|"战略目标 · 证据归档 · 复盘看板"| Obsidian["Obsidian / Pure Markdown Vaults"]

    subgraph Framework["开源框架层"]
        Plugin["plugins/company-monitor/<br/>UI 驾驶舱 · 双向容灾 · 按任务停控 · company-ops MCP"]
        Engine["engine/ (Python 3 零三方依赖)<br/>cli.py · daemon.py (NDJSON RPC) · 治理 / 调度 / 熔断 / 看板同步"]
        Templates["templates/<br/>company.example.json · Bot <=2KB 模板 · 无头联调夹具"]
    end

    subgraph Instance["私有实例层 (.gitignore 隔离)"]
        Data["company.json · bots/ · ai-hq/ · vaults/ · .orca-hq-v4/"]
    end

    OrcaUI <--> Plugin
    Plugin <--> Engine
    Engine <-->|"100% 公开 Orca CLI JSON"| Orca["Orca Runtime"]
    Engine -->|"零 Token 增量刷新"| Obsidian
    Engine <--> Instance
```

---

## 2. 关键设计原则

### 2.1 100% 公开 Orca API 边界
* 所有读写均通过公开 `orca` CLI / Plugin Host API 完成，**严禁直接打开 Orca 内部 SQLite 数据库**。
* 尊重 Orca 原生权限边界：仅 Bot 自身会话可修改所属 Item；插件与终端侧的按任务停控通过 `worker-stop` + `worker-release` + 受管状态 `paused_tasks.json` 实现。

### 2.2 三档动态派发（`inline` / `new_chat` / `worker`）
`smart.classify()` 按任务形态动态推荐派发方式（不写死，支持显式覆盖）：
1. **`inline`**：`simple` 且只读（问答/查状态/读 `ticket brief`）→ 当前对话直接回复。
2. **`new_chat`**：独立业务讨论、设计、文档/增长任务 → `orca orchestration send --to bot:<name> --chat new --subject <任务号>`，任务结束/静默由 Orca 自动关闭回收。
3. **`worker`**：改代码、跑测试、QA、复杂/关键任务 → 在主聊天或 `--chat new` 任务专属对话内直接拉起隔离 Worker（独立终端 + Git Worktree），回执回到发起对话，干完立刻 `worker-release` 并按四态工作树生命周期回收（脏树受保护永不误删）。

### 2.3 默认模型与动态选择的分工
* **主聊天默认模型（控底噪）**：`HQ` / `LEAD` 默认 `sol/medium` ↔ `neon/medium`，`DEV` / `QA` / `STUDIO` / `GROWTH` / `ADS` 默认 `sol/medium` ↔ `helium/medium`，`DOCS` / `OTHER` 默认 `terra/medium` ↔ `helium/medium`。
* **受管 Worker 动态选择（打硬仗与匀额度）**：`smart.py` + `meter.py` 按结构化风险标记与 `5h/7d` 时间归一化周流速（Pacing）动态选模与分流；`xhigh` 仅保留给显式 `expert` 任务；Codex 归零时限制 AGY 并发 Worker 上限保护 `5h` 窗口，Codex 恢复 ≥ 25% 自动回切默认路由。

### 2.4 双门禁与单任务熔断
* **门禁 A（预算）**：真实资金支出、新增预算上限、付费订阅或投放充值必须经CEO确认。
* **门禁 B（扩范围）**：目标创建时锁定 `scope_projects`；后续任何操作涉及范围外项目必须先暂停扩张、输出独立评估与改造目标，经CEO确认（`goal expand --confirm`）后才准修改。
* **单任务熔断（`breaker.py`）**：返工 > 2 轮、单单事件 > 30 条、单任务 Token > 300k 或空等 > 2 小时自动写入 `paused_tasks.json` 暂停该任务，防止失控烧额度。

### 2.5 SSOT 去配置漂移
* **结构权威 = `company.json`**（项目、仓库、成员、门禁策略）。
* **运行态权威 = Orca Runtime**（当前 Bot 引擎/模型、定时任务启停、在途单）。
* `engine/cli.py verify` 默认轻量校验，不再因在 Orca UI 手动切模型或开关定时任务报错阻断；全量核对使用 `--strict`。

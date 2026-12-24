# Personal AI Company · Orca Best-Practice Reference Architecture

A lean, token-efficient multi-agent company framework built on **Orca** (execution & orchestration runtime) and **Obsidian** (strategic & knowledge store).

## Core Principles
1. **Orca for Flow, Obsidian for Stock**:
   - Orca handles live tasks, isolated Git worktrees, dual-pool model pacing, and per-task pause/stop/resume.
   - Obsidian stores strategic goals (`GOAL-*`), archived delivery evidence (`05-材料与证据/`), postmortems (`06-复盘/`), and zero-token auto-synced dashboards.
2. **Token & Context Discipline**:
   - Template-rendered Bot `SOUL.md` files kept strictly under **2 KB** (no conflicting legacy rules).
   - 2-hop Lead-to-Lead collaboration instead of multi-hop HQ relay.
   - Bounded `ticket brief` reads (<= 3 KB), <= 500-char comments with externalized evidence files, zero `waiting -> waiting` churn, structured risk flags, 0-token local preflight checks, and per-task circuit breakers.
3. **Minimal Human Gates (Dual Gate Only)**:
   - **Budget Gate**: Any real financial spend or budget increase requires owner confirmation.
   - **Scope Expansion Gate**: Tasks lock `scope_projects` at creation; touching any additional project requires standalone assessment and explicit owner approval.
   - All in-scope, zero-spend engineering flows autonomously.
4. **100% Public Orca API Compliance**:
   - Zero direct reads of Orca's private SQLite databases; all interactions go through public Orca CLI / Plugin APIs.
   - Framework (`engine/`, `plugins/`, `templates/`, `docs/`) is completely decoupled from private workspace data.

## Quickstart
```bash
# 1. Initialize a clean workspace from templates
python3 -B engine/cli.py init ./workspace

# 2. Render concise <=2KB Bot SOUL.md files
python3 -B engine/cli.py render-bots --apply

# 3. Lightweight structural verification (respects Orca UI runtime switches)
python3 -B engine/cli.py verify

# 4. Zero-token Obsidian dashboard sync
python3 -B engine/cli.py kb-sync

# 5. Pre-open-source privacy & path hygiene check
python3 -B engine/cli.py oss-check
```

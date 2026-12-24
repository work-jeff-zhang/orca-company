# orca-company

**Orca Multi-Agent AI Company · Best-Practice Reference Architecture**

一个基于 **Orca**（多 Agent 运行时与编排底座）和 **Obsidian**（知识与资产沉淀层）构建的**个人 / 小团队 AI 研发公司开源参考架构**。

> 核心理念：**Orca 管「执行流」，Obsidian 管「知识存量」；低 Token 消耗、极简双门禁、按任务精准停控、100% 公开 Orca API 集成。**

---

## 核心特性

1. **Token 与上下文工程（Context Engineering）**
   - **精简 Bot 模板**：`templates/bots/` 统一渲染各岗位 `SOUL.md`（≤ 2 KB），消除多版本冲突指令与预读长手册。
   - **三档动态派发**：由 `smart.py` 按任务形态动态建议 `inline`（轻量直答）/ `new_chat`（`--chat new` 独立对话，结束由 Orca 自动关闭回收）/ `worker`（隔离终端 + Git Worktree），并支持在任意任务对话内直接拉起 Worker，回执不污染主聊天。
   - **有界读单与证据外置**：`ticket brief` 将工单读取压缩至 ≤ 3 KB；评论限 500 字，长证据自动归档至 Obsidian `05-材料与证据/`，拦截 `waiting → waiting` 空更新。
   - **防通胀分级 + 0-Token 预检 + 单任务熔断**：结构化风险标记 + 否定语境剔除；本地先检 `evidence.json` 再调用评审（默认单评，仅 `critical` 终验双评）；单任务返工 > 2 轮 / 事件 > 30 / Token > 300k / 空等 > 2h 自动熔断暂停。
2. **极简双门禁治理（Human-in-the-Loop）**
   - **仅预算支出**与**跨项目扩范围（`scope_projects` 外新增项目）**需要人类主人确认；范围内零预算研发自主闭环。
3. **「公司运行」Orca 插件 v0.5.1（`plugins/company-monitor/`）**
   - **按任务粒度一键控制**：仅暂停/冻结/停止/恢复该任务下的关联 Bot 与 Worker（`worker-stop` + `worker-release`），不影响其他任务，且屏蔽自动容灾防复活。
   - **双池双向均衡与容灾**：Codex ↔ AGY（Gemini）`5h/7d` 时间归一化 Pacing；Codex 耗尽自动带摘要转交（限制 AGY 并发上限保护 `5h` 窗口），Codex 恢复 ≥ 25% 自动回切默认路由。
4. **零 Token Obsidian 闭环 & 开源解耦**
   - 看板同步由 Python 事件驱动零 Token 刷新（`engine/cli.py kb-sync`），跨平台支持 `OBSIDIAN_HEADLESS=1` 无头模式。
   - 开源框架（`engine/`、`plugins/`、`templates/`、`docs/`）与个人私有实例数据完全解耦，内置 `oss-check` 隐私门禁。

---

## 目录结构

```text
├── engine/                     # 去版本号的 Python 治理内核（cli.py / daemon.py）
├── plugins/company-monitor/    # Orca 驾驶舱插件 v0.5.1 + company-ops MCP Server
├── templates/                  # 开源模板（company.example.json / bots / integration）
├── docs/                       # 架构文档与最佳实践（ARCHITECTURE.md / ORCA_BEST_PRACTICES.md）
└── (私有实例层，受 .gitignore 保护，不进入开源提交)
    ├── company.json / bots/ / ai-hq/ / vaults/ / OrcaProjects/ / .orca-hq-v4/
```

---

## 快速开始

```bash
# 1. 从模板初始化一个全新工作区
python3 -B engine/cli.py init ./workspace

# 2. 渲染精简版 Bot SOUL.md (<= 2KB)
python3 -B engine/cli.py render-bots --apply

# 3. 轻量结构校验（运行态模型与计划开关以 Orca 原生为准）
python3 -B engine/cli.py verify

# 4. 零 Token 刷新 Obsidian 经营看板
python3 -B engine/cli.py kb-sync

# 5. 安装并启用 Orca「公司运行」驾驶舱插件
orca plugin validate ./plugins/company-monitor
orca plugin install ./plugins/company-monitor

# 6. 开源发布前隐私与路径合规扫描
python3 -B engine/cli.py oss-check
```

更多细节请参阅：
* [架构设计文档](docs/ARCHITECTURE.md)
* [Orca 最佳实践指南](docs/ORCA_BEST_PRACTICES.md)

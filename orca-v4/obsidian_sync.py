"""Template-based Bot SOUL.md renderer and zero-token event-driven Obsidian dashboard sync."""
import json
import re
from pathlib import Path
import api as a
import breaker
import strategy

MANAGED_START = '<!-- MANAGED:START -->'
MANAGED_END = '<!-- MANAGED:END -->'


def _template_dir():
    return a.ROOT / 'templates' / 'bots'


def _role_template(bot_name, project):
    if project is None:
        return 'commander.soul.tmpl', '总部协调人'
    if bot_name == project['lead']:
        return 'lead.soul.tmpl', '项目负责人'
    stages = [k for k, v in project['stages'].items() if v == bot_name]
    if 'QA' in stages and 'DEV' not in stages:
        return 'qa.soul.tmpl', '独立 QA'
    if 'DEV' in stages:
        return 'dev.soul.tmpl', '开发工程师'
    labels = {'GROWTH': '增长专员', 'STUDIO': '内容创作', 'ADS': '投放专员', 'DOCS': '文档维护'}
    return 'specialist.soul.tmpl', ' / '.join(labels.get(s, s) for s in stages) or '项目专员'


def _bot_dir_map():
    """Map bot display name -> actual directory under bots/ by reading bot.json."""
    mapping = {}
    bots_root = a.ROOT / 'bots'
    if not bots_root.is_dir():
        return mapping
    for d in sorted(bots_root.iterdir()):
        j = d / 'bot.json'
        if d.is_dir() and j.is_file():
            try:
                info = json.loads(j.read_text(encoding='utf-8'))
                if info.get('name'):
                    mapping[info['name']] = d
            except Exception:
                continue
    return mapping


def render_bot_souls(*, apply=False):
    tdir = _template_dir()
    dirs = _bot_dir_map()
    results = []
    registry_rel = 'orca-v4/company.json' if (a.ROOT / 'orca-v4' / 'company.json').is_file() else 'company.json'
    hq_vault = a.COMPANY['hq']
    for name in a.NAMES:
        proj = next((p for p in a.PROJECTS.values() if name in p['members']), None)
        tmpl_name, role_label = _role_template(name, proj)
        tmpl = (tdir / tmpl_name).read_text(encoding='utf-8')
        content = tmpl.format(
            bot_name=name,
            hq_vault=hq_vault,
            registry_path=registry_rel,
            project_name=proj['name'] if proj else 'HQ',
            project_code=proj['code'] if proj else 'HQ',
            visibility=proj['visibility'] if proj else 'private',
            project_vault=proj['vault'] if proj else hq_vault,
            role_label=role_label,
        )
        size_bytes = len(content.encode('utf-8'))
        target_dir = dirs.get(name)
        written = False
        if apply and target_dir:
            a.atomic(target_dir / 'SOUL.md', content)
            _sync_bot_skills(target_dir, name, proj)
            written = True
        results.append({
            'bot': name,
            'template': tmpl_name,
            'dir': str(target_dir.relative_to(a.ROOT)) if target_dir else None,
            'bytes': size_bytes,
            'under_2kb': size_bytes <= 2048,
            'written': written,
        })
    return results


def _write_skill(skill_dir, skill_name, desc, body):
    path = skill_dir / skill_name / 'SKILL.md'
    if path.parent.is_dir():
        a.atomic(path, f'---\nname: {skill_name}\ndescription: {desc}\n---\n\n{body.strip()}\n')


def _sync_bot_skills(target_dir, bot_name, proj):
    """Align active bot SKILL.md files with the lean V5.3+ architecture (no V4.9/dual-review bloat)."""
    sdir = target_dir / 'skills'
    if not sdir.is_dir() or proj is None:
        return
    code = proj['code']
    vault = proj['vault']
    lead = proj['lead']
    _write_skill(
        sdir,
        'project-dispatch',
        '处理本项目的主单、派单与验收。',
        f"""在 {bot_name} 当前任务对话（主聊天或 `--chat new` 独立对话）使用 `python3 -B skills/project-dispatch/ticket.py`。
- 先查 `status` 复用已有主单；编号以 `{code}-` 开头。派 DEV 前先静默核对代码基线与知识库，将验收标准与非目标写清进子单；跨项目契约不清先 Lead 直连对齐，仅遇影响体验/架构的不可逆冲突才暂缓派工并附推荐方案上报或提 `needs_you`。
- 按任务形态动态派发：轻量直答（`inline`）；独立业务讨论用 `orca orchestration send --to bot:<name> --chat new --subject <任务号>`；改代码/QA 拉起隔离 Worker。
- 调用 Orca CLI 必须直接写字面量 `orca`（禁止变量展开）；读单用 `ticket brief <单号>`，评论 ≤ 500 字，长证据归档至 `{vault}/05-材料与证据/`。
- **收口纪律**：所有 Worker 退出后必须落态——交付完成（建 PR 不合并类单子在 `doneMeans` 写清“创建 PR 即完成，不含合并”）立即 `orca bot item done` 或 `ticket.py close`，禁止只发 `comment` 悬空 `in_progress`；等外部事件显式切 `waiting --note`。
- 仅预算支出与跨项目扩范围（新增 `scope_projects` 外项目）须CEO确认；DEV 走 0-Token 预检 + 单评，双评仅限 `critical` 最终验收。""",
    )
    _write_skill(
        sdir,
        'hq-intake',
        '核对获准的跨项目原单并推进。',
        f"""仅处理已确认 `scope_projects` 内的原主单，按 `.team.json` 的 `cross_plan` 执行 Lead-to-Lead 直连协作。
- 不得擅自修改范围外项目（如需扩范围必须先停下输出独立评估与改造目标交CEO确认）。
- 若评审提示缺证据或退回，先在原单补齐同版实测与 `evidence.json` 后再执行 `ticket.py accept` 送审（连续失败 2 次自动熔断，勿空转重抽）。
- 调用 Orca CLI 直接写字面量 `orca`；评论 ≤ 500 字，长证据放 `{vault}/05-材料与证据/`。""",
    )
    _write_skill(
        sdir,
        'project-delivery',
        '按已授权的岗位任务交付。',
        f"""仅处理 {lead} 指派且映射给自己的阶段，在隔离工作树内完成开发或独立 QA 验证。
- 收到子单后在当前任务对话（主聊天或 `--chat new` 专属对话）运行 `python3 -B ../../engine/cli.py auto item {bot_name} <子单号>` 启动隔离 Worker；已有启动回执不得重复派发。
- 关闭说明附 `commit=` 完整提交号、测试计数与证据路径（长证据写入 `{vault}/05-材料与证据/`，评论 ≤ 500 字）；禁止 `waiting → waiting` 空更新。
- 调用 Orca CLI 直接写字面量 `orca`；不扩范围到其他项目、不操作生产、不产生未批支出。""",
    )
    _write_skill(
        sdir,
        'project-meetings',
        '本项目会议归档与决议转执行。',
        f"""使用 `python3 -B ../../engine/cli.py project-meeting {code}` 处理本项目会议归档与查询。
- 群聊用于多角色讨论对齐，正式派单回到单聊或 `--chat new` 独立对话；已确认范围且零新增预算的内部决议直接拆解执行，无需多步审批卡。
- 仅预算支出与跨项目扩范围需提交CEO确认；调用 Orca CLI 直接写字面量 `orca`。""",
    )


def _replace_managed_block(path, managed_body):
    block = f'{MANAGED_START}\n{managed_body.strip()}\n{MANAGED_END}'
    if path.is_file():
        old = path.read_text(encoding='utf-8')
        if MANAGED_START in old and MANAGED_END in old:
            new = re.sub(
                re.escape(MANAGED_START) + r'.*?' + re.escape(MANAGED_END),
                block,
                old,
                flags=re.S,
            )
        else:
            new = old.rstrip() + '\n\n' + block + '\n'
    else:
        new = block + '\n'
    a.atomic(path, new)


def sync_zero_token():
    """Zero-token deterministic refresh of Obsidian HQ status & paused/breaker radar."""
    goals = strategy.load().get('goals', [])
    paused = breaker.load_paused().get('tasks', {})
    lines = [
        f'## 实时运行与战略快照（零 Token 自动同步 · {a.stamp()}）',
        '',
        f'- 活跃战略目标：{sum(1 for g in goals if g.get("status") == "active")} / 共 {len(goals)} 个',
        f'- 已暂停/熔断任务：{len(paused)} 个',
        '',
    ]
    if goals:
        lines += ['| 战略编号 | 标题 | 牵头项目 | 范围 | 状态 |', '|---|---|---|---|---|']
        for g in goals:
            lines.append(
                f'| {g.get("key")} | {g.get("title")} | {g.get("lead_project")} | {",".join(g.get("projects") or [])} | {g.get("status")} |'
            )
        lines.append('')
    if paused:
        lines += ['### 已暂停 / 熔断任务', '| 任务 | 状态 | 原因 | 关联 Bot | 时间 |', '|---|---|---|---|---|']
        for k, v in sorted(paused.items()):
            lines.append(
                f'| {k} | {v.get("state")} | {v.get("reason")} | {", ".join(v.get("bots") or [])} | {v.get("at")} |'
            )
        lines.append('')
    hq_board = a.ROOT / a.COMPANY['hq'] / '00-公司管理中心' / 'CEO经营总看板.md'
    _replace_managed_block(hq_board, '\n'.join(lines))
    return {'updated': str(hq_board.relative_to(a.ROOT)), 'goals': len(goals), 'paused': len(paused)}


def write_postmortem(project_code, task_key, summary, lessons):
    p = a.PROJECTS.get(project_code)
    a.check(bool(p), '未知项目代码: ' + str(project_code))
    folder = a.ROOT / p['vault'] / '06-复盘'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{breaker._safe_slug(task_key)}.md'
    body = (
        f'# {task_key} 结单复盘\n\n'
        f'- 时间：{a.stamp()}\n'
        f'- 项目：{p["name"]} ({project_code})\n\n'
        f'## 交付摘要\n{summary.strip()}\n\n'
        f'## 经验与避坑\n{lessons.strip()}\n'
    )
    a.atomic(path, body)
    return str(path.relative_to(a.ROOT))

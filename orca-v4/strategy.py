"""Strategic HQ goals (GOAL-*) decoupled from project-level implementation tasks.

HQ / Commander tracks only strategic objectives, milestones, participating projects,
and executive risks. Concrete cross-project implementation, DEV/QA, rework, and
integration tasks live inside project teams (coordinated Lead-to-Lead by a designated
host lead) and attach back to the HQ strategic goal by reference.
"""
import argparse
import re
from pathlib import Path
import api as a
import storage
from api import check

KEY_RE = re.compile(r'^GOAL-[A-Z0-9]+(?:-[A-Z0-9]+)*$')
STATUSES = ('active', 'completed', 'paused', 'canceled')
MILESTONE_STATUSES = ('pending', 'in_progress', 'done', 'blocked')


def ledger_path():
    return a.safe(a.runtime() / 'managed' / 'goals.json')


def board_path():
    return a.safe(a.ROOT / a.COMPANY['hq'] / '01-公司战略' / '战略目标总览.md')


def empty():
    return dict(schema='5.3', goals=[])


def load():
    f = ledger_path()
    if not f.exists():
        return empty()
    data = a.read(f)
    check(isinstance(data, dict) and data.get('schema') == '5.3' and isinstance(data.get('goals'), list),
          '战略目标台账格式异常')
    return data


def render(data):
    from dashboard import table
    goals = data.get('goals', [])
    active = [g for g in goals if g.get('status') in ('active', 'paused')]
    done = [g for g in goals if g.get('status') == 'completed']
    rows = []
    for g in goals:
        ms = g.get('milestones', [])
        ms_done = sum(1 for m in ms if m.get('status') == 'done')
        ms_text = f'{ms_done}/{len(ms)}' if ms else '—'
        lead_proj = g.get('lead_project', '')
        lead_bot = a.PROJECTS[lead_proj]['lead'] if lead_proj in a.PROJECTS else '—'
        hq_num = f"#{g['hq_item']}" if g.get('hq_item') else '—'
        attached = len(g.get('project_tasks', []))
        rows.append([
            g['key'],
            g['title'],
            ' / '.join(g.get('projects', [])),
            f'{lead_proj} ({lead_bot})',
            ms_text,
            f'{attached} 项（项目侧）',
            hq_num,
            {'active': '推进中', 'completed': '已完成', 'paused': '已暂停', 'canceled': '已取消'}.get(g.get('status'), g.get('status'))
        ])
    sections = [
        '# 战略目标总览',
        '[[CEO经营总看板]] · [[公司任务总览]] · [[模型质量看板]]',
        f'总部仅跟踪战略级目标与里程碑（当前推进中 {len(active)} 个 · 已完成 {len(done)} 个）。'
        '具体跨项目开发、联调、QA 与返工任务全部下沉至各项目组，由牵头项目负责人（Lead-to-Lead）统筹，不在总部建实现子单。',
        table(['战略编号', '战略目标', '参与项目', '牵头项目/负责人', '里程碑', '下挂项目执行单', '总部战略单', '状态'], rows, '暂无战略目标。')
    ]
    for g in goals:
        ms_lines = []
        for m in g.get('milestones', []):
            st = {'pending': '待开始', 'in_progress': '进行中', 'done': '已完成', 'blocked': '阻塞'}.get(m.get('status'), m.get('status'))
            note = f" · {m['note']}" if m.get('note') else ''
            ms_lines.append(f"- [{ 'x' if m.get('status') == 'done' else ' ' }] **{m['name']}**（{st}{note}）")
        task_lines = []
        for t in g.get('project_tasks', []):
            ref = f" · {t['ref']}" if t.get('ref') else ''
            num = f" #{t['item']}" if t.get('item') else ''
            task_lines.append(f"- {t['project']}{num}{ref}（{t.get('role', '项目侧')} · {t.get('note', '执行跟踪')}）")
        sections.append('\n'.join([
            f"## {g['key']} · {g['title']}",
            f"- **目标**：{g.get('objective', '—')}",
            f"- **参与项目**：{'、'.join(g.get('projects', []))} ｜ **牵头项目**：{g.get('lead_project', '—')}",
            f"- **状态**：{g.get('status')} ｜ **更新**：{g.get('updated_at', g.get('created_at', '—'))}",
            *( [f"- **结项/最新摘要**：{g['summary']}"] if g.get('summary') else [] ),
            '### 战略里程碑',
            '\n'.join(ms_lines) if ms_lines else '- 暂无里程碑',
            '### 关联项目执行单（仅索引，实现留在项目侧）',
            '\n'.join(task_lines) if task_lines else '- 尚未关联项目执行单'
        ]))
    return '\n\n'.join(sections) + '\n'


def save(data):
    f = ledger_path()
    b = board_path()
    body = a.dump(data) + '\n'
    md = render(data)
    storage.commit({
        f: (storage.fingerprint(f), body),
        b: (storage.fingerprint(b), md)
    })


def find_goal(data, key):
    g = next((x for x in data['goals'] if x['key'] == key), None)
    check(g is not None, f'找不到战略目标 {key}')
    return g


def create(key, title, objective, projects, lead_project, milestones=None, create_item=False, hq_item=None, force_new=False):
    check(bool(KEY_RE.fullmatch(key)) and len(key) <= 48, '战略编号须形如 GOAL-2026Q4-001')
    check(title.strip() and objective.strip(), '标题与目标说明不能为空')
    check(projects and all(p in a.PROJECTS for p in projects), '参与项目代码无效')
    projects = list(dict.fromkeys(projects))
    check(lead_project in projects, '牵头项目必须在参与项目内')
    with a.lock(a.runtime() / 'goals.lock'):
        data = load()
        check(not any(g['key'] == key for g in data['goals']), f'战略目标已存在 {key}')
        if not force_new:
            dup = next((g for g in data['goals']
                        if g.get('status') == 'active' and set(projects) <= set(g.get('projects') or [])), None)
            check(dup is None,
                  f'已存在同项目组活跃战略 {dup["key"] if dup else ""}（{dup["title"] if dup else ""}），'
                  '请优先使用 goal milestone 追加新阶段里程碑 + goal attach 挂接项目单；确属独立新战役请加 --force-new')
        ms = [dict(name=m.strip(), status='pending', note='', updated_at=a.stamp())
              for m in (milestones or []) if m.strip()]
        item_num = hq_item
        if create_item and not item_num:
            lead_bot = a.PROJECTS[lead_project]['lead']
            desc = '\n'.join([
                f'STRAT {key}',
                f'战略目标：{objective}',
                f'参与项目：{" / ".join(projects)}',
                f'牵头落地：{lead_project} ({lead_bot})',
                '边界说明：本总部单仅跟踪战略里程碑、风险升级与最终业务结果。具体研发、联调、QA 与返工任务由项目组 Lead-to-Lead 在项目内推进，不向总部建实现子单。'
            ])
            res = a.cli('bot', 'item', 'add', '--status', 'in-progress',
                        '--title', f'[{key}] {title}',
                        '--description', desc,
                        '--done-means', '全部战略里程碑达成且业务目标验收通过。')
            item_num = res['item']['number']
        now = a.stamp()
        goal = dict(
            key=key,
            title=title.strip(),
            objective=objective.strip(),
            projects=projects,
            lead_project=lead_project,
            lead_bot=a.PROJECTS[lead_project]['lead'],
            hq_item=item_num,
            status='active',
            milestones=ms,
            project_tasks=[],
            summary='',
            created_at=now,
            updated_at=now
        )
        data['goals'].append(goal)
        save(data)
        return goal


def attach(key, project, item=None, ref='', role='', note=''):
    check(project in a.PROJECTS, f'未知项目代码 {project}')
    import governance
    with a.lock(a.runtime() / 'goals.lock'):
        data = load()
        g = find_goal(data, key)
        # Gate B: never silently expand a goal's scope_projects. Any project outside
        # g['projects'] (especially rust-embedded-idp) requires standalone assessment + confirmation.
        governance.require_scope_within(key, g['projects'], [project])
        entry = dict(
            project=project,
            item=item,
            ref=ref.strip(),
            role=role.strip() or a.PROJECTS[project]['lead'],
            note=note.strip() or '项目侧执行',
            attached_at=a.stamp()
        )
        existing = next((t for t in g['project_tasks']
                         if t['project'] == project and ((item and t.get('item') == item) or (ref and t.get('ref') == ref))), None)
        if existing:
            existing.update(entry)
        else:
            g['project_tasks'].append(entry)
        g['updated_at'] = a.stamp()
        save(data)
        return g


def expand_scope(key, added_projects, *, objective, impact, confirmed=False):
    """Assess and (only when owner-confirmed) expand a goal's participating projects."""
    import governance
    with a.lock(a.runtime() / 'goals.lock'):
        data = load()
        g = find_goal(data, key)
        res = governance.check_scope_expansion(key, g['projects'], added_projects, objective=objective, impact=impact)
        if not res['blocked']:
            return dict(expanded=False, goal=g, message='所列项目均已在当前范围内')
        if not confirmed:
            return dict(expanded=False, needs_owner_confirmation=True, **res)
        for code in res['added']:
            check(code in a.PROJECTS, f'未知项目代码 {code}')
            if code not in g['projects']:
                g['projects'].append(code)
        g.setdefault('scope_expansions', []).append(dict(
            added=res['added'],
            objective=objective.strip(),
            impact=impact.strip(),
            confirmed_at=a.stamp(),
        ))
        g['updated_at'] = a.stamp()
        save(data)
        return dict(expanded=True, added=res['added'], goal=g)


def set_milestone(key, name, status, note=''):
    check(status in MILESTONE_STATUSES, '无效里程碑状态')
    with a.lock(a.runtime() / 'goals.lock'):
        data = load()
        g = find_goal(data, key)
        m = next((x for x in g['milestones'] if x['name'] == name), None)
        if not m:
            m = dict(name=name.strip(), status=status, note=note.strip(), updated_at=a.stamp())
            g['milestones'].append(m)
        else:
            m['status'] = status
            if note:
                m['note'] = note.strip()
            m['updated_at'] = a.stamp()
        g['updated_at'] = a.stamp()
        save(data)
        return g


def close_goal(key, summary, status='completed'):
    check(status in ('completed', 'canceled', 'paused', 'active'), '无效状态')
    with a.lock(a.runtime() / 'goals.lock'):
        data = load()
        g = find_goal(data, key)
        g['status'] = status
        if summary:
            g['summary'] = summary.strip()
        g['updated_at'] = a.stamp()
        save(data)
        return g


def register(modes):
    root = modes.add_parser('goal', help='总部战略目标管理（战略与项目实现分层）')
    sub = root.add_subparsers(dest='op', required=True)
    sub.add_parser('list', help='列出全部战略目标')
    sub.add_parser('board', help='刷新总部战略目标总览看板')

    c = sub.add_parser('create', help='创建总部战略目标并指定牵头项目')
    c.add_argument('key')
    c.add_argument('--title', required=True)
    c.add_argument('--objective', required=True)
    c.add_argument('--projects', nargs='+', required=True, choices=list(a.PROJECTS))
    c.add_argument('--lead-project', required=True, choices=list(a.PROJECTS))
    c.add_argument('--milestone', action='append', default=[])
    c.add_argument('--hq-item', type=int)
    c.add_argument('--create-item', action='store_true', help='同时在 Commander 下创建唯一战略母单')
    c.add_argument('--force-new', action='store_true', help='确属独立新战役时跳过同项目组活跃战略防重校验')

    at = sub.add_parser('attach', help='将项目侧具体执行单关联到总部战略目标')
    at.add_argument('key')
    at.add_argument('--project', required=True, choices=list(a.PROJECTS))
    at.add_argument('--item', type=int)
    at.add_argument('--ref', default='')
    at.add_argument('--role', default='')
    at.add_argument('--note', default='')

    ms = sub.add_parser('milestone', help='更新战略里程碑状态')
    ms.add_argument('key')
    ms.add_argument('name')
    ms.add_argument('--status', required=True, choices=MILESTONE_STATUSES)
    ms.add_argument('--note', default='')

    cl = sub.add_parser('status', help='更新战略目标状态或结项')
    cl.add_argument('key')
    cl.add_argument('--state', required=True, choices=STATUSES)
    cl.add_argument('--summary', default='')

    ex = sub.add_parser('expand', help='评估并在CEO确认后扩展目标涉及的项目范围')
    ex.add_argument('key')
    ex.add_argument('--add', nargs='+', required=True)
    ex.add_argument('--objective', required=True)
    ex.add_argument('--impact', required=True)
    ex.add_argument('--confirm', action='store_true', help='仅CEO明确确认后传入')


def command(args):
    op = args.op
    if op == 'list':
        print(a.dump(load()))
        return
    if op == 'board':
        with a.lock(a.runtime() / 'goals.lock'):
            data = load()
            save(data)
        print(board_path())
        return
    if op == 'create':
        res = create(args.key, args.title, args.objective, args.projects, args.lead_project,
                     args.milestone, create_item=args.create_item, hq_item=args.hq_item, force_new=args.force_new)
        print(a.dump(res))
        return
    if op == 'attach':
        res = attach(args.key, args.project, item=args.item, ref=args.ref, role=args.role, note=args.note)
        print(a.dump(res))
        return
    if op == 'milestone':
        res = set_milestone(args.key, args.name, args.status, note=args.note)
        print(a.dump(res))
        return
    if op == 'status':
        res = close_goal(args.key, args.summary, status=args.state)
        print(a.dump(res))
        return
    if op == 'expand':
        res = expand_scope(args.key, args.add, objective=args.objective, impact=args.impact, confirmed=args.confirm)
        print(a.dump(res))
        return

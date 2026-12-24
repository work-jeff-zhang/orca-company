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

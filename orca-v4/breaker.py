"""Per-task pause/stop state, single-task circuit breaker, bounded ticket brief, and evidence externalization."""
import json
import re
from pathlib import Path
import api as a
from api import check

DEFAULT_LIMITS = {
    'rework_rounds': 2,
    'events': 30,
    'tokens': 300000,
    'idle_hours': 2.0,
}
COMMENT_LIMIT = 500
BRIEF_DESC_LIMIT = 900


def state_path():
    return a.runtime() / 'managed' / 'paused_tasks.json'


def load_paused():
    p = state_path()
    if not p.is_file():
        return {'tasks': {}}
    try:
        data = a.read(p)
        if isinstance(data, dict) and isinstance(data.get('tasks'), dict):
            return data
    except Exception:
        pass
    return {'tasks': {}}


def _save_paused(data):
    a.atomic(state_path(), json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n')


def _task_entry(task_key):
    data = load_paused()
    return data['tasks'].get(str(task_key or '').strip())


def is_task_paused(task_key='', item=0):
    data = load_paused()['tasks']
    if task_key and task_key in data:
        return data[task_key]
    if item:
        for k, v in data.items():
            if item in (v.get('items') or []):
                return {**v, 'task_key': k}
    return None


def assert_task_active(task_key='', item=0):
    hit = is_task_paused(task_key=task_key, item=item)
    if hit:
        st = hit.get('state', 'paused')
        reason = hit.get('reason', 'manual')
        check(False, f'任务 {task_key or hit.get("task_key") or item} 当前已{("终止" if st == "stopped" else "暂停")} ({reason})，禁止新派单或转交')


def pause_task(task_key, *, items=None, bots=None, worktrees=None, reason='manual', stopped=False):
    key = str(task_key or '').strip()
    check(bool(key), '缺少 task_key')
    with a.lock(a.runtime() / 'paused_tasks.lock'):
        data = load_paused()
        prev = data['tasks'].get(key, {})
        entry = {
            'state': 'stopped' if stopped else 'paused',
            'reason': str(reason or 'manual'),
            'items': sorted({int(x) for x in (*(prev.get('items') or []), *(items or [])) if str(x).isdigit()}),
            'bots': sorted({str(x) for x in (*(prev.get('bots') or []), *(bots or [])) if x}),
            'worktrees': sorted({str(x) for x in (*(prev.get('worktrees') or []), *(worktrees or [])) if x}),
            'at': a.stamp(),
        }
        data['tasks'][key] = entry
        _save_paused(data)
        return entry


def resume_task(task_key):
    key = str(task_key or '').strip()
    check(bool(key), '缺少 task_key')
    with a.lock(a.runtime() / 'paused_tasks.lock'):
        data = load_paused()
        removed = data['tasks'].pop(key, None)
        ts = a.stamp()
        resumed = data.setdefault('resumed', {})
        resumed[key] = ts
        if removed:
            resumed_items = data.setdefault('resumed_items', {})
            for num in removed.get('items') or []:
                resumed_items[str(num)] = ts
        _save_paused(data)
        return {'resumed': bool(removed), 'task_key': key, 'resumed_at': ts, 'previous': removed}


def resumed_at(task_key='', item=0):
    data = load_paused()
    stamps = []
    if task_key:
        val = (data.get('resumed') or {}).get(str(task_key))
        if val:
            stamps.append(val)
    if item:
        val = (data.get('resumed_items') or {}).get(str(item))
        if val:
            stamps.append(val)
    return max(stamps) if stamps else ''


def limits():
    custom = (a.COMPANY.get('breaker_policy') or {}) if isinstance(a.COMPANY, dict) else {}
    return {k: custom.get(k, v) for k, v in DEFAULT_LIMITS.items()}


def check_task_breaker(task_key, *, rework_rounds=0, events=0, tokens=0, idle_hours=0.0, items=None, bots=None, apply=False):
    lim = limits()
    tripped = []
    if rework_rounds > lim['rework_rounds']:
        tripped.append(f'rework_limit({rework_rounds}>{lim["rework_rounds"]})')
    if events > lim['events']:
        tripped.append(f'event_limit({events}>{lim["events"]})')
    if tokens > lim['tokens']:
        tripped.append(f'token_limit({tokens}>{lim["tokens"]})')
    if idle_hours > lim['idle_hours']:
        tripped.append(f'idle_timeout({idle_hours:.1f}h>{lim["idle_hours"]}h)')
    result = {'task_key': task_key, 'tripped': bool(tripped), 'reasons': tripped, 'limits': lim}
    if tripped and apply:
        entry = pause_task(task_key, items=items, bots=bots, reason='breaker:' + ','.join(tripped), stopped=False)
        result['paused_entry'] = entry
    return result


def guard_status_transition(prev_status, next_status, comment=''):
    """Block no-op waiting->waiting churn that wastes tokens waking downstream bots."""
    if prev_status == 'waiting' and next_status == 'waiting':
        check(False, '禁止 waiting → waiting 空状态更新；如需补充说明请直接发评论，勿重复变更状态')


def _safe_slug(s):
    return re.sub(r'[^a-zA-Z0-9._-]+', '-', str(s or 'item')).strip('-') or 'item'


def externalize_comment(project_code, task_key, item_num, text, *, limit=COMMENT_LIMIT):
    """If comment exceeds `limit` chars, archive full body into Obsidian 05-材料与证据 & project reports."""
    body = (text or '').strip()
    if len(body) <= limit:
        return {'comment': body, 'externalized': False, 'evidence_file': None, 'vault_file': None}
    p = a.PROJECTS.get(project_code)
    slug = f'{_safe_slug(task_key)}-{item_num}'
    vault_file = None
    report_file = None
    if p:
        vdir = a.ROOT / p['vault'] / '05-材料与证据'
        vdir.mkdir(parents=True, exist_ok=True)
        vault_file = vdir / f'{slug}.md'
        header = f'# {task_key} (#{item_num}) 交付证据\n\n- 记录时间：{a.stamp()}\n- 项目：{p["name"]} ({project_code})\n\n---\n\n'
        a.atomic(vault_file, header + body + '\n')
        rdir = a.ROOT / p['data'] / 'reports' / str(item_num)
        rdir.mkdir(parents=True, exist_ok=True)
        report_file = rdir / 'evidence.md'
        a.atomic(report_file, body + '\n')
    digest = a.digest(body.encode())[:12]
    ref_path = str(vault_file.relative_to(a.ROOT)) if vault_file else (str(report_file.relative_to(a.ROOT)) if report_file else 'local')
    suffix = f'\n[完整证据已归档: {ref_path} · sha256:{digest}]'
    head = body[: max(80, limit - len(suffix) - 3)].rstrip() + '...'
    return {
        'comment': head + suffix,
        'externalized': True,
        'evidence_file': str(report_file) if report_file else None,
        'vault_file': str(vault_file) if vault_file else None,
        'sha256': digest,
    }


def ticket_brief(item, events, *, tail=5, max_comment=COMMENT_LIMIT):
    """Return a bounded <=3KB summary of an Orca Item instead of dumping the full 48KB history."""
    desc = (item.get('description') or '').strip()
    if len(desc) > BRIEF_DESC_LIMIT:
        desc = desc[:BRIEF_DESC_LIMIT].rstrip() + '...(已截断，完整要求见原单首段)'
    recent = []
    for e in (events or [])[-max(1, int(tail)):]:
        data = e.get('data') or {}
        kind = e.get('kind', '')
        summary = ''
        if kind == 'commented':
            txt = (data.get('text') or '').strip()
            summary = txt if len(txt) <= max_comment else txt[:max_comment].rstrip() + '...'
        elif kind == 'status':
            summary = f"{data.get('from', '')}->{data.get('to', '')}" + (f" ({data.get('note', '')[:120]})" if data.get('note') else '')
        else:
            raw = json.dumps(data, ensure_ascii=False)
            summary = raw[:200]
        recent.append({'id': e.get('id', ''), 'kind': kind, 'at': e.get('at'), 'summary': summary})
    return {
        'number': item.get('number'),
        'title': item.get('title', ''),
        'status': item.get('status', ''),
        'version': item.get('version'),
        'owner': (item.get('owner') or {}).get('name', ''),
        'doneMeans': (item.get('doneMeans') or '')[:300],
        'description': desc,
        'total_events': len(events or []),
        'recent_events': recent,
    }


def register(modes):
    t = modes.add_parser('ticket', help='有界工单读取与摘要')
    tsub = t.add_subparsers(dest='ticket_cmd', required=True)
    b = tsub.add_parser('brief', help='读取工单精简摘要（<=3KB）')
    b.add_argument('number', type=int)
    b.add_argument('--tail', type=int, default=5)

    tk = modes.add_parser('task', help='按任务粒度暂停/停止/恢复与熔断检查')
    tksub = tk.add_subparsers(dest='task_cmd', required=True)
    tksub.add_parser('list', help='列出已暂停/终止的任务')
    for name in ('pause', 'stop'):
        c = tksub.add_parser(name, help=f'按任务{"暂停" if name == "pause" else "终止"}')
        c.add_argument('key')
        c.add_argument('--reason', default='manual')
        c.add_argument('--items', default='')
        c.add_argument('--bots', default='')
    r = tksub.add_parser('resume', help='恢复已暂停任务')
    r.add_argument('key')


def command(args):
    if args.mode == 'ticket' and args.ticket_cmd == 'brief':
        res = a.cli('bot', 'item', 'show', args.number)
        brief = ticket_brief(res['item'], res.get('events', []), tail=args.tail)
        print(json.dumps(brief, ensure_ascii=False, indent=2))
        return
    if args.mode == 'task':
        if args.task_cmd == 'list':
            print(json.dumps(load_paused(), ensure_ascii=False, indent=2))
            return
        if args.task_cmd in ('pause', 'stop'):
            items = [int(x) for x in args.items.split(',') if x.strip().isdigit()]
            bots = [x.strip() for x in args.bots.split(',') if x.strip()]
            entry = pause_task(args.key, items=items, bots=bots, reason=args.reason, stopped=(args.task_cmd == 'stop'))
            print(json.dumps({'ok': True, 'task_key': args.key, 'entry': entry}, ensure_ascii=False))
            return
        if args.task_cmd == 'resume':
            res = resume_task(args.key)
            print(json.dumps({'ok': True, **res}, ensure_ascii=False))
            return

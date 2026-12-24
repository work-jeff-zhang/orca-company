"""Long-lived NDJSON RPC daemon for personal-ai-company.

Eliminates repeated Python cold-start latency and cross-process file-lock contention
for company-monitor UI and company-ops MCP server.
"""
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'orca-v4'))

import api as a
import breaker
import obsidian_sync
import strategy

_LOCK = threading.Lock()
_CACHE = {'company_mtime': 0.0}


def _reload_if_changed():
    cfg_path = ROOT / 'orca-v4' / 'company.json'
    if cfg_path.is_file():
        mtime = cfg_path.stat().st_mtime
        if mtime != _CACHE['company_mtime']:
            import registry
            a.configure(registry.parse(cfg_path.read_text(encoding='utf-8')))
            _CACHE['company_mtime'] = mtime


def handle_request(req):
    method = req.get('method', '')
    params = req.get('params') or {}
    with _LOCK:
        _reload_if_changed()
        if method == 'ping':
            return {'ok': True, 'pong': True, 'at': a.stamp()}
        if method == 'status':
            return {
                'ok': True,
                'projects': list(a.PROJECTS.keys()),
                'members': len(a.NAMES),
                'goals': strategy.load().get('goals', []),
                'paused': breaker.load_paused().get('tasks', {}),
            }
        if method == 'task.list':
            return {'ok': True, **breaker.load_paused()}
        if method == 'task.pause':
            entry = breaker.pause_task(
                params['taskKey'],
                items=params.get('items'),
                bots=params.get('bots'),
                worktrees=params.get('worktrees'),
                reason=params.get('reason', 'manual'),
                stopped=False,
            )
            obsidian_sync.sync_zero_token()
            return {'ok': True, 'entry': entry}
        if method == 'task.stop':
            entry = breaker.pause_task(
                params['taskKey'],
                items=params.get('items'),
                bots=params.get('bots'),
                worktrees=params.get('worktrees'),
                reason=params.get('reason', 'manual'),
                stopped=True,
            )
            obsidian_sync.sync_zero_token()
            return {'ok': True, 'entry': entry}
        if method == 'task.resume':
            res = breaker.resume_task(params['taskKey'])
            obsidian_sync.sync_zero_token()
            return {'ok': True, **res}
        if method == 'task.breaker':
            res = breaker.check_task_breaker(
                params['taskKey'],
                rework_rounds=int(params.get('rework_rounds', 0)),
                events=int(params.get('events', 0)),
                tokens=int(params.get('tokens', 0)),
                idle_hours=float(params.get('idle_hours', 0.0)),
                items=params.get('items'),
                bots=params.get('bots'),
                apply=bool(params.get('apply', False)),
            )
            return {'ok': True, **res}
        if method == 'kb.sync':
            return {'ok': True, **obsidian_sync.sync_zero_token()}
        if method == 'ticket.brief':
            res = a.cli('bot', 'item', 'show', int(params['number']))
            return {'ok': True, 'brief': breaker.ticket_brief(res['item'], res.get('events', []), tail=int(params.get('tail', 5)))}
        return {'ok': False, 'error': f'unknown method: {method}'}


def serve():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get('id')
            result = handle_request(req)
            out = {'id': req_id, **result}
        except Exception as err:
            out = {'id': req_id, 'ok': False, 'error': str(err)}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + '\n')
        sys.stdout.flush()


if __name__ == '__main__':
    serve()

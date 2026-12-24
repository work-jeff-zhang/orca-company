"""Dynamic Git worktree lifecycle: create, reuse, handoff, and safe auto-cleanup.

Policy:
- First DEV on a new task: create a fresh isolated child worktree (`new-child`) + run cap-based GC.
- DEV rework (-R1, -R2, ...) on the same task key: dynamically reuse the prior DEV
  worktree if it still exists locally, is not archived, and has no live worker.
- Handoff (quota/stall): always reuse the stopped worker's worktree.
- Independent QA: always create a fresh isolated worktree (`new-qa`); when entering QA-R1+,
  auto-reclaim the previous round's clean idle QA worktree.
- On acceptance close (`on_item_closed`):
  - Clean idle QA worktree -> immediately `worktree rm --delete-branch` (no `--force`).
  - DEV worktree -> mark `--workspace-status completed` and enter 24h cooldown before auto-GC.
- Safety invariant:
  - Never touch main, pinned, open-PR, active-worker, or unmanaged manual worktrees.
  - Inspect `git status` & unpushed commits before auto-cleanup; dirty/unpushed worktrees are
    isolated in the `dirty` bucket and NEVER deleted unless explicitly passed `--force-dirty`.
"""
import re
import subprocess
import time
from pathlib import Path
import api as a

ACTIVE_WORKER_STATES = {'working', 'running', 'in_progress', 'active', 'ready', 'starting', 'pending', 'queued', 'waiting', 'blocked'}
DEFAULT_DEV_COOLDOWN_HOURS = 24.0
DEFAULT_QA_COOLDOWN_HOURS = 0.0
DEFAULT_MAX_PER_PROJECT = 3
DEFAULT_MAX_TOTAL = 10


def _receipts():
    folder = a.runtime() / 'models' / 'workers'
    if not folder.is_dir():
        return []
    rows = []
    for f in sorted(folder.glob('*.json')):
        try:
            d = a.read(f)
            if isinstance(d, dict):
                rows.append(d)
        except Exception:
            continue
    return rows


def _live_worker_worktrees(workers):
    busy = set()
    by_dispatch = {}
    for w in workers or []:
        did = w.get('dispatchId')
        wt = (w.get('resource') or {}).get('worktreeId') or ((w.get('projection') or {}).get('workspace') or {}).get('id') or ''
        if did:
            by_dispatch[did] = (w, wt)
        st = (w.get('workerState') or w.get('state') or w.get('dispatchStatus') or '').lower()
        act = ((w.get('projection') or {}).get('stage') or {}).get('activity', '').lower()
        out = ((w.get('projection') or {}).get('outcome') or w.get('outcome') or '').lower()
        if wt and (st in ACTIVE_WORKER_STATES or act == 'working' or out == 'in_progress'):
            busy.add(wt)
    return busy, by_dispatch


def _wt_id(w):
    return w.get('id') or w.get('worktreeId') or ''


def _is_local_git_wt(w):
    if w.get('hostId') != 'local' or w.get('isArchived'):
        return False
    kind = w.get('workspaceKind')
    if kind and kind != 'git':
        return False
    return bool(kind == 'git' or w.get('git') or w.get('branch'))


def _valid_local_worktrees(wt_list):
    valid = {}
    for w in wt_list or []:
        if not _is_local_git_wt(w) or w.get('isMainWorktree'):
            continue
        wid = _wt_id(w)
        if wid and '::' in wid:
            valid[wid] = w
    return valid


def inspect_git_safety(path):
    """Check uncommitted changes and unpushed local commits before allowing auto-cleanup."""
    if not path:
        return dict(checked=False, dirtyCount=0, unpushedCount=0, clean=True)
    p = Path(path)
    if not p.is_dir():
        return dict(checked=False, dirtyCount=0, unpushedCount=0, clean=True)
    try:
        st = subprocess.run(['git', '-C', str(p), 'status', '--porcelain'],
                            text=True, capture_output=True, timeout=5, check=True)
        dirty_lines = [ln for ln in st.stdout.splitlines() if ln.strip()]
        dirty_count = len(dirty_lines)
    except Exception:
        return dict(checked=True, dirtyCount=0, unpushedCount=0, clean=False, error='git status failed')

    unpushed = 0
    for rev_range in ('@{u}..HEAD', 'origin/main..HEAD', 'origin/master..HEAD', 'main..HEAD', 'master..HEAD'):
        try:
            r = subprocess.run(['git', '-C', str(p), 'rev-list', '--count', rev_range],
                               text=True, capture_output=True, timeout=5, check=True)
            val = r.stdout.strip()
            if val.isdigit():
                unpushed = int(val)
                break
        except Exception:
            continue
    return dict(
        checked=True,
        dirtyCount=dirty_count,
        unpushedCount=unpushed,
        clean=(dirty_count == 0 and unpushed == 0),
    )


def _remove_worktree(wid, *, force=False):
    cmd = ['worktree', 'rm', '--worktree', 'id:' + wid, '--delete-branch']
    if force:
        cmd.append('--force')
    return a.cli(*cmd, timeout=30)


def _mark_completed(wid):
    return a.cli('worktree', 'set', '--worktree', 'id:' + wid, '--workspace-status', 'completed', timeout=15)


def cleanup_prior_qa(p, base_key, current_round, ids):
    """When entering QA-R1+, safely reclaim prior round's clean idle QA worktree."""
    qa_bot = p['stages'].get('QA')
    if not qa_bot or current_round <= 0:
        return []
    prior_items = []
    try:
        for it in a.items(qa_bot, ids, '[' + base_key + '/QA'):
            pm = re.match(r'^\[' + re.escape(base_key) + r'/QA(?:-R(\d+))?\]', it.get('title', ''))
            if pm:
                rnd = int(pm.group(1)) if pm.group(1) else 0
                if rnd < current_round:
                    prior_items.append((rnd, it))
    except Exception:
        return []
    if not prior_items:
        return []
    try:
        workers = a.cli('orchestration', 'worker-list', '--full', '--environment', 'local').get('workers', [])
        wt_list = a.cli('worktree', 'list').get('worktrees', [])
    except Exception:
        return []
    busy_wts, by_dispatch = _live_worker_worktrees(workers)
    valid_wts = _valid_local_worktrees(wt_list)
    receipts = _receipts()
    cleaned = []
    for _, prev_item in sorted(prior_items, key=lambda x: x[0]):
        dids = []
        for link in prev_item.get('links') or []:
            if link.get('kind') == 'dispatch':
                if link.get('latest'):
                    dids.append(link['latest'])
                if link.get('ref'):
                    dids.append(link['ref'])
        for rc in receipts:
            if rc.get('item') == prev_item['number'] and rc.get('dispatch'):
                dids.append(rc['dispatch'])
        for did in dict.fromkeys(dids):
            info = by_dispatch.get(did)
            if not info:
                continue
            _, wid = info
            if not wid or wid not in valid_wts or wid in busy_wts:
                continue
            w = valid_wts[wid]
            if w.get('isPinned') or w.get('linkedPR') or w.get('liveTerminalCount', 0) > 0:
                continue
            safety = inspect_git_safety(w.get('path', ''))
            if not safety['clean']:
                continue
            try:
                _remove_worktree(wid, force=False)
                cleaned.append(wid)
            except Exception:
                continue
    return cleaned


def opportunistic_gc(project_id=None, *, apply=True, max_per_project=DEFAULT_MAX_PER_PROJECT,
                     max_total=DEFAULT_MAX_TOTAL, dev_cooldown_hours=DEFAULT_DEV_COOLDOWN_HOURS, now_ms=None):
    """LRU garbage collection for excess clean, past-cooldown, closed child worktrees."""
    report = audit_worktrees(now_ms=now_ms, dev_cooldown_hours=dev_cooldown_hours)
    reclaimable = sorted(report['reclaimable'], key=lambda e: e.get('lastActivityAt') or 0)
    targets = []
    seen = set()

    if project_id:
        proj_rows = [e for e in reclaimable if e.get('repo') == project_id]
        if len(proj_rows) > max_per_project:
            for e in proj_rows[:len(proj_rows) - max_per_project]:
                targets.append(e)
                seen.add(e['worktreeId'])

    remaining = [e for e in reclaimable if e['worktreeId'] not in seen]
    if len(remaining) > max_total:
        for e in remaining[:len(remaining) - max_total]:
            targets.append(e)
            seen.add(e['worktreeId'])

    removed = []
    failed = []
    if apply:
        for e in targets:
            wid = e['worktreeId']
            try:
                _remove_worktree(wid, force=False)
                removed.append(wid)
            except Exception as exc:
                failed.append(dict(worktreeId=wid, error=str(exc)))
    return dict(
        applied=apply,
        projectId=project_id,
        maxPerProject=max_per_project,
        maxTotal=max_total,
        excessCount=len(targets),
        removedCount=len(removed),
        removed=removed,
        failed=failed,
        candidates=targets,
    )


def on_item_closed(p, row, step):
    """Lifecycle close hook: clean QA worktrees immediately; mark DEV worktrees completed for 24h cooldown."""
    num = row.get('number')
    if not num or step not in ('DEV', 'QA'):
        return dict(action='noop', reason='非代码阶段')
    try:
        workers = a.cli('orchestration', 'worker-list', '--full', '--environment', 'local').get('workers', [])
        wt_list = a.cli('worktree', 'list').get('worktrees', [])
    except Exception:
        return dict(action='skip', reason='无法连接 Orca 工作树服务')
    busy_wts, by_dispatch = _live_worker_worktrees(workers)
    valid_wts = _valid_local_worktrees(wt_list)

    wids = []
    for rc in _receipts():
        if rc.get('item') != num:
            continue
        for did in [rc.get('dispatch'), *(h.get('dispatch') for h in rc.get('handoffs', []) if isinstance(h, dict))]:
            if did and did in by_dispatch and by_dispatch[did][1]:
                wids.append(by_dispatch[did][1])
        if rc.get('worktree'):
            wids.append(rc['worktree'])
    for link in row.get('links') or []:
        if link.get('kind') == 'dispatch':
            for key in ('latest', 'ref'):
                did = link.get(key)
                if did and did in by_dispatch and by_dispatch[did][1]:
                    wids.append(by_dispatch[did][1])

    results = []
    for wid in dict.fromkeys(wids):
        if wid not in valid_wts or wid in busy_wts:
            continue
        w = valid_wts[wid]
        if w.get('isPinned') or w.get('linkedPR') or w.get('liveTerminalCount', 0) > 0:
            continue
        safety = inspect_git_safety(w.get('path', ''))
        if step == 'QA' and safety['clean']:
            try:
                _remove_worktree(wid, force=False)
                results.append(dict(worktreeId=wid, action='removed', reason='QA 关单且工作区干净，自动回收'))
            except Exception as exc:
                results.append(dict(worktreeId=wid, action='skip', reason=str(exc)))
        else:
            try:
                _mark_completed(wid)
            except Exception:
                pass
            if not safety['clean']:
                results.append(dict(worktreeId=wid, action='marked-dirty',
                                    reason=f'含未提交/未推送改动(dirty={safety["dirtyCount"]},unpushed={safety["unpushedCount"]})，仅标记完成不删除'))
            else:
                results.append(dict(worktreeId=wid, action='cooling', reason='DEV 关单标记完成，进入 24h 冷却期'))
    return dict(action='closed', step=step, item=num, results=results)


def resolve_worktree(p, master, row, step, ids):
    """Decide whether to reuse a prior DEV worktree or create a fresh child worktree, with auto-GC."""
    title = row.get('title', '')
    if step == 'QA':
        qm = re.match(r'^\[([A-Z0-9-]+)/(QA(?:-R(\d+))?)\]', title)
        cleaned = []
        if qm and qm.group(3):
            try:
                cleaned = cleanup_prior_qa(p, qm.group(1), int(qm.group(3)), ids)
            except Exception:
                cleaned = []
        gc_removed = []
        try:
            gc_removed = opportunistic_gc(project_id=p.get('project_id'), apply=True).get('removed', [])
        except Exception:
            gc_removed = []
        return dict(mode='new-qa', worktree=None, cleaned=cleaned, gcRemoved=gc_removed,
                    reason='独立 QA 始终使用全新隔离工作树，避免受 DEV 未提交文件干扰')

    if step != 'DEV':
        return dict(mode='new-child', worktree=None, reason='默认新建隔离工作树')

    m = re.match(r'^\[([A-Z0-9-]+)/(DEV(?:-R(\d+))?)\]', title)
    if not m:
        return dict(mode='new-child', worktree=None, reason='未匹配标准阶段键，新建工作树')

    base_key = m.group(1)
    rework_round = int(m.group(3)) if m.group(3) else 0
    if rework_round == 0:
        gc_removed = []
        try:
            gc_removed = opportunistic_gc(project_id=p.get('project_id'), apply=True).get('removed', [])
        except Exception:
            gc_removed = []
        return dict(mode='new-child', worktree=None, gcRemoved=gc_removed,
                    reason='新任务首次 DEV，新建独立工作树隔离开发')

    # Rework DEV (-R1, -R2, ...): try to locate the most recent prior DEV item & worktree for the same base_key
    dev_bot = p['stages'].get('DEV')
    prior_items = []
    try:
        for it in a.items(dev_bot, ids, '[' + base_key + '/DEV'):
            if it['number'] == row['number']:
                continue
            pm = re.match(r'^\[' + re.escape(base_key) + r'/DEV(?:-R(\d+))?\]', it['title'])
            if pm:
                rnd = int(pm.group(1)) if pm.group(1) else 0
                if rnd < rework_round:
                    prior_items.append((rnd, it))
    except Exception:
        prior_items = []

    if not prior_items:
        return dict(mode='new-child', worktree=None, reason='未找到上一轮 DEV 单据，新建工作树')

    prior_items.sort(key=lambda x: x[0], reverse=True)
    _, prev_item = prior_items[0]
    candidate_dispatches = []
    for link in prev_item.get('links') or []:
        if link.get('kind') == 'dispatch':
            if link.get('latest'):
                candidate_dispatches.append(link['latest'])
            if link.get('ref'):
                candidate_dispatches.append(link['ref'])
    for rc in reversed(_receipts()):
        if rc.get('item') == prev_item['number'] and rc.get('dispatch'):
            candidate_dispatches.append(rc['dispatch'])

    if not candidate_dispatches:
        return dict(mode='new-child', worktree=None, reason='上一轮 DEV 无 Worker 记录，新建工作树')

    try:
        workers = a.cli('orchestration', 'worker-list', '--full', '--environment', 'local').get('workers', [])
        wt_list = a.cli('worktree', 'list').get('worktrees', [])
    except Exception:
        return dict(mode='new-child', worktree=None, reason='无法核对现存工作树状态，安全降级新建工作树')

    busy_wts, by_dispatch = _live_worker_worktrees(workers)
    valid_wts = _valid_local_worktrees(wt_list)

    for did in candidate_dispatches:
        info = by_dispatch.get(did)
        if not info:
            continue
        _, wt_id = info
        if not wt_id or wt_id not in valid_wts:
            continue
        if wt_id in busy_wts:
            return dict(mode='new-child', worktree=None, reason=f'上一轮工作树 {wt_id.split("::")[-1]} 仍有活跃 Worker 占用，改建新工作树')
        return dict(
            mode='reuse-rework',
            worktree=wt_id,
            prior_item=prev_item['number'],
            prior_dispatch=did,
            reason=f'返工第 {rework_round} 轮：动态沿用上一轮 DEV (#{prev_item["number"]}) 工作树，保留分支与编译缓存'
        )

    return dict(mode='new-child', worktree=None, reason='上一轮 DEV 工作树已清理或不存在，新建工作树')


def audit_worktrees(*, now_ms=None, dev_cooldown_hours=DEFAULT_DEV_COOLDOWN_HOURS,
                    qa_cooldown_hours=DEFAULT_QA_COOLDOWN_HOURS):
    """Classify local Orca git child worktrees into active / cooling / reclaimable / dirty / protected."""
    wt_list = a.cli('worktree', 'list').get('worktrees', [])
    workers = a.cli('orchestration', 'worker-list', '--full', '--environment', 'local').get('workers', [])
    busy_wts, by_dispatch = _live_worker_worktrees(workers)
    now_val = now_ms if now_ms is not None else int(time.time() * 1000)

    wt_to_receipts = {}
    wt_to_workers = {}
    for w in workers or []:
        wt = (w.get('resource') or {}).get('worktreeId') or ((w.get('projection') or {}).get('workspace') or {}).get('id') or ''
        if wt:
            wt_to_workers.setdefault(wt, []).append(w)
    for rc in _receipts():
        matched = False
        for did in [rc.get('dispatch'), *(h.get('dispatch') for h in rc.get('handoffs', []) if isinstance(h, dict))]:
            if not did or did not in by_dispatch:
                continue
            _, wt = by_dispatch[did]
            if wt:
                wt_to_receipts.setdefault(wt, []).append(rc)
                matched = True
        if not matched and rc.get('worktree'):
            wt_to_receipts.setdefault(rc['worktree'], []).append(rc)

    item_info = {}
    for rcs in wt_to_receipts.values():
        for rc in rcs:
            num = rc.get('item')
            if num and num not in item_info:
                try:
                    it = a.cli('bot', 'item', 'show', str(num))['item']
                    item_info[num] = dict(status=it['status'].replace('-', '_'), title=it.get('title', ''))
                except Exception:
                    item_info[num] = dict(status='unknown', title='')

    active = []
    cooling = []
    reclaimable = []
    dirty = []
    protected = []

    def _classify_closed(entry, stage, age_hours, closed_label):
        safety = inspect_git_safety(entry.get('path', ''))
        entry['stage'] = stage
        entry['ageHours'] = round(age_hours, 2) if age_hours is not None else None
        entry['gitSafety'] = safety
        if not safety['clean']:
            parts = []
            if safety.get('dirtyCount'):
                parts.append(f'{safety["dirtyCount"]} 处未提交改动')
            if safety.get('unpushedCount'):
                parts.append(f'{safety["unpushedCount"]} 个未推送提交')
            if safety.get('error'):
                parts.append(safety['error'])
            entry['reason'] = f'{closed_label}，但存在{"、".join(parts) or "未清理改动"}，禁止自动删除'
            dirty.append(entry)
            return
        cooldown = qa_cooldown_hours if stage == 'QA' else dev_cooldown_hours
        if age_hours is not None and age_hours < cooldown:
            left = round(cooldown - age_hours, 1)
            entry['reason'] = f'{closed_label}且工作区干净，处于冷却期（约 {left}h 后可自动回收）'
            cooling.append(entry)
            return
        entry['reason'] = f'{closed_label}且工作区干净，可安全回收'
        reclaimable.append(entry)

    for w in wt_list:
        if not _is_local_git_wt(w):
            continue
        wid = _wt_id(w)
        branch = (w.get('branch') or '').removeprefix('refs/heads/')
        last_at = w.get('lastActivityAt') or w.get('createdAt') or 0
        age_hours = max(0.0, (now_val - last_at) / 3600000.0) if last_at else None
        entry = dict(
            worktreeId=wid,
            repo=w.get('projectId') or w.get('repo', ''),
            branch=branch,
            displayName=w.get('displayName', ''),
            path=w.get('path', ''),
            lastActivityAt=last_at,
            isMain=bool(w.get('isMainWorktree')),
            isPinned=bool(w.get('isPinned')),
            hasOpenPr=bool(w.get('linkedPR')),
            botOwned=bool(w.get('botOwner') or w.get('orchestrationProvenance'))
        )
        if w.get('isMainWorktree') or w.get('isPinned') or w.get('linkedPR'):
            entry['reason'] = '主工作树、已置顶或关联 PR，受保护'
            protected.append(entry)
            continue
        if wid in busy_wts or w.get('liveTerminalCount', 0) > 0:
            entry['reason'] = '存在活跃 Worker 或终端'
            active.append(entry)
            continue
        rcs = wt_to_receipts.get(wid, [])
        if rcs:
            nums = sorted({rc.get('item') for rc in rcs if rc.get('item')})
            statuses = [item_info.get(n, {}).get('status', 'unknown') for n in nums]
            stages = {rc.get('stage') for rc in rcs if rc.get('stage')}
            if not stages:
                for n in nums:
                    t = item_info.get(n, {}).get('title', '')
                    if '/QA' in t:
                        stages.add('QA')
                    elif '/DEV' in t:
                        stages.add('DEV')
            stage = 'QA' if stages == {'QA'} else 'DEV'
            entry['items'] = nums
            entry['itemStatuses'] = statuses
            if statuses and all(st in ('done', 'canceled', 'cancelled') for st in statuses):
                _classify_closed(entry, stage, age_hours, f'关联工单 #{",#".join(map(str, nums))} 已关单')
            else:
                entry['reason'] = f'关联工单 #{",#".join(map(str, nums))} 仍在途，保留供返工/转交复用'
                active.append(entry)
        elif w.get('orchestrationProvenance') or w.get('botOwner'):
            w_rows = wt_to_workers.get(wid, [])
            outcomes = {((r.get('projection') or {}).get('outcome') or r.get('outcome') or r.get('workerState') or '').lower() for r in w_rows}
            if w_rows and outcomes and outcomes.issubset({'completed', 'done', 'succeeded', 'failed', 'stopped', 'canceled', 'cancelled', 'interrupted'}):
                _classify_closed(entry, 'DEV', age_hours, f'Bot 编排工作树（{len(w_rows)} 个 Worker 均已结束）')
            else:
                entry['reason'] = 'Bot 创建工作树（未关联已结束回执），暂保留'
                protected.append(entry)
        else:
            entry['reason'] = '非受管手工工作树，默认保留'
            protected.append(entry)

    return dict(
        total=len(active) + len(cooling) + len(reclaimable) + len(dirty) + len(protected),
        activeCount=len(active),
        coolingCount=len(cooling),
        reclaimableCount=len(reclaimable),
        dirtyCount=len(dirty),
        protectedCount=len(protected),
        active=active,
        cooling=cooling,
        reclaimable=reclaimable,
        dirty=dirty,
        protected=protected
    )


def prune_worktrees(apply=False, *, include_cooling=False, force_dirty=False, now_ms=None):
    report = audit_worktrees(now_ms=now_ms)
    clean_targets = list(report['reclaimable']) + (list(report['cooling']) if include_cooling else [])
    dirty_targets = list(report['dirty']) if force_dirty else []
    removed = []
    failed = []
    if apply:
        for entry in clean_targets:
            wid = entry['worktreeId']
            try:
                _remove_worktree(wid, force=False)
                removed.append(wid)
            except Exception as exc:
                failed.append(dict(worktreeId=wid, error=str(exc)))
        for entry in dirty_targets:
            wid = entry['worktreeId']
            try:
                _remove_worktree(wid, force=True)
                removed.append(wid)
            except Exception as exc:
                failed.append(dict(worktreeId=wid, error=str(exc)))
    return dict(
        applied=apply,
        includeCooling=include_cooling,
        forceDirty=force_dirty,
        reclaimableCount=report['reclaimableCount'],
        coolingCount=report['coolingCount'],
        dirtyCount=report['dirtyCount'],
        targetCount=len(clean_targets) + len(dirty_targets),
        removedCount=len(removed),
        removed=removed,
        failed=failed,
        candidates=clean_targets + dirty_targets,
        dirtySkipped=report['dirty'] if not force_dirty else []
    )


def register(modes):
    root = modes.add_parser('worktrees', help='动态工作树盘点、自动 GC 与已关单工作树回收')
    sub = root.add_subparsers(dest='op', required=True)
    sub.add_parser('list', help='查看活跃、冷却中、可回收、含未提交改动及受保护工作树')
    p = sub.add_parser('prune', help='回收已关单且干净的受管子工作树（默认预览）')
    p.add_argument('--apply', action='store_true', help='实际执行 orca worktree rm --delete-branch 清理')
    p.add_argument('--include-cooling', action='store_true', help='同时回收仍处于 24h 冷却期的干净 DEV 工作树')
    p.add_argument('--force-dirty', action='store_true', help='强制清理含未提交/未推送改动的工作树（谨慎使用）')
    g = sub.add_parser('gc', help='按单项目/全公司配额上限执行 LRU 自动回收（默认预览）')
    g.add_argument('--apply', action='store_true', help='实际执行超限工作树回收')
    g.add_argument('--project', default=None, help='按指定 projectId 检查单项目上限')
    g.add_argument('--max-per-project', type=int, default=DEFAULT_MAX_PER_PROJECT)
    g.add_argument('--max-total', type=int, default=DEFAULT_MAX_TOTAL)


def command(args):
    if args.op == 'list':
        print(a.dump(audit_worktrees()))
        return
    if args.op == 'prune':
        print(a.dump(prune_worktrees(apply=args.apply, include_cooling=args.include_cooling, force_dirty=args.force_dirty)))
        return
    if args.op == 'gc':
        print(a.dump(opportunistic_gc(project_id=args.project, apply=args.apply,
                                      max_per_project=args.max_per_project, max_total=args.max_total)))
        return

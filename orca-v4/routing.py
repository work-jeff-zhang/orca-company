"""Bound multi-model routes. Uses public Orca CLI only (zero direct SQLite reads)."""
import json
import api as a
from api import check

LEVELS=('simple','standard','complex','critical')
def policy():
    return a.COMPANY['model_policy']

def selection(key):
    alias,level=key.split('/')
    model=policy()['catalog'][alias]
    check(level in ('medium','high','xhigh') and model.startswith(('gpt-','gemini-')),'未知模型或强度')
    return dict(agent='codex' if model.startswith('gpt-') else 'antigravity',model=model,effort=level)

def setup(key):
    x=selection(key)
    return dict(agent=x['agent'],launch=dict(model=x['model'],options=dict(effort=x['effort'])))

def flags(x):
    return ['--agent',x['agent'],'--model',x['model'],'--effort',x['effort']]

def project(n):
    check(n in a.NAMES,'未登记的 Bot')
    return next((p for p in a.PROJECTS.values() if n in p['members']),None)

def role(n,p=None,stage=None):
    if p is None:p=project(n)
    if p is None or n==p['lead']:
        check(not stage,'负责人不能代替执行岗位')
        return 'HQ' if p is None else 'LEAD'
    steps=[k for k,v in p['stages'].items() if v==n]
    if stage:check(stage in steps,'阶段与原单执行人不符')
    return next((k for k in ('ADS','DEV','QA','DOCS','STUDIO','GROWTH') if k in ([stage] if stage else steps)),'OTHER')

def failover():
    return policy().get('failover', {})

def agy_fallback_enabled(kind='any'):
    f = failover()
    if not f.get('enabled'):
        return False
    if kind == 'repo':
        return bool(f.get('allow_repo_agy'))
    if kind == 'home':
        return bool(f.get('allow_home_agy'))
    if kind == 'review':
        return bool(f.get('allow_review_agy'))
    return True

def home(n,p=None,agent=None):
    cfg=policy()
    r=role(n,p)
    if agent=='antigravity':
        check(agy_fallback_enabled('home'),'未启用主聊天 AGY 切换')
        fb=cfg.get('home_fallback',{})
        return fb.get(r,'neon/high')
    key=cfg['bots'].get(n,{}).get('home',cfg['home'][r])
    allowed=('codex','antigravity') if agy_fallback_enabled('home') else ('codex',)
    check(selection(key)['agent'] in allowed,'现有权限绑定不允许替换主聊天引擎')
    return key

def load_balance_enabled():
    f = failover()
    return bool(f.get('enabled') and f.get('load_balance'))

def balance_gap():
    return int(failover().get('balance_gap', 30))

def pacing_policy():
    raw = failover().get('pacing') or {}
    return dict(
        enabled=bool(raw.get('enabled', True)),
        short_warn=float(raw.get('short_warn', 20)),
        short_cooldown_mins=float(raw.get('short_cooldown_mins', 45)),
        short_use_min=float(raw.get('short_use_min', 35)),
        short_use_window_mins=float(raw.get('short_use_window_mins', 90)),
        weekly_expiry_hours=float(raw.get('weekly_expiry_hours', 24)),
        weekly_expiry_min=float(raw.get('weekly_expiry_min', 15)),
    )

def home_candidates(n,p=None):
    keys=[home(n,p)]
    if agy_fallback_enabled('home'):
        fb=home(n,p,agent='antigravity')
        if fb not in keys:keys.append(fb)
        if 'neon/high' not in keys:keys.append('neon/high')
    if 'astra/high' not in keys:
        keys.append('astra/high')
    return keys

def route(n,level,kind='text',stage=None,scope='internal',agent=None):
    cfg=policy()
    check(level in LEVELS and kind in ('text','repo','review') and scope in ('internal','public','redacted','synthetic'),'任务参数非法')
    r=role(n,stage=stage)
    lane=cfg['bots'].get(n,{}).get('worker',cfg['roles'][r])
    if kind=='repo':
        check(r in ('DEV','QA','DOCS'),'此岗位不使用代码工作树')
        lane='verification' if r=='QA' else 'engineering'
    if kind=='review':
        check(scope!='internal' or agy_fallback_enabled('review'),'独立评审需要已授权的公开或脱敏摘要')
        lane='verification'
    if lane=='creative' and scope=='internal':lane='analysis'
    if agent=='antigravity':
        check(agy_fallback_enabled('repo' if kind=='repo' else 'review' if kind=='review' else 'any'),'未启用 AGY 容灾')
        keys=[cfg['workers']['second'][LEVELS.index(level)]]
        if kind=='review':
            sec=a.COMPANY['automation_policy']['secondary'][level]
            first=sec[0]
            second=next((k for k in sec if selection(k)['model']!=selection(first)['model']),sec[-1])
            keys=[first,second]
        return [selection(k) for k in keys]
    keys=[cfg['workers'][k][LEVELS.index(level)] for k in ([lane,'second'] if kind=='review' else [lane])]
    choices=[selection(key) for key in keys]
    if (kind=='repo' or scope=='internal') and not agy_fallback_enabled('repo' if kind=='repo' else 'any'):
        check(all(x['agent']=='codex' for x in choices),'不得传递内部输入或仓库')
    if kind=='review' and not agy_fallback_enabled('review'):
        check([r['agent'] for r in choices]==['codex','antigravity'],'双评审须独立使用两家模型')
    return choices

def home_options(ref):
    """Read Bot model/effort via public Orca CLI (`orca bot list --json`) instead of private SQLite."""
    out={}
    try:
        rows={b.get('name'):b for b in a.cli('bot','list').get('bots',[])}
    except Exception:
        rows={}
    for n in ref:
        b=rows.get(n) or {}
        launch=b.get('launch') or {}
        opts=launch.get('options') or {}
        out[n]=(launch.get('model') or b.get('model'), opts.get('effort') or b.get('effort'))
    return out

def match(row,key):
    return all(row.get(k)==v for k,v in setup(key).items())

def switch_bot(n,agent,model=None,effort=None):
    check(n in a.NAMES,'未登记的 Bot')
    check(agent in ('codex','antigravity','default'),'目标引擎须为 codex、antigravity 或 default')
    if agent=='default':
        x=selection(home(n))
        agent=x['agent'];model=model or x['model'];effort=effort or x['effort']
    elif not model:
        x=selection(home(n,agent=agent if agent=='antigravity' else None))
        model=x['model']
        effort=effort or x['effort']
    cmd=['bot','set','--bot',n,'--agent',agent,'--model',model]
    if effort:cmd+=['--effort',effort]
    return a.cli(*cmd)

def audit(ref):
    import native
    rows={b['name']:b for b in native.profile('bots')}
    options=home_options(ref)
    cfg=policy()
    check(set(cfg['bots'])<=set(a.NAMES) and 0<=cfg['stop']<cfg['warn']<100,'错误的成员或额度策略')
    check(all(len(items)==len(LEVELS) for items in cfg['workers'].values()),'任务分级策略缺失')
    for n in a.NAMES:
        candidates=home_candidates(n)
        ok=False
        for key in candidates:
            x=selection(key)
            if match(rows[n],key) and (options[n]==(x['model'],x['effort']) or rows[n].get('agent')==x['agent']):
                ok=True;break
        check(ok,'Bot 默认模型或主聊天模型偏离配置 '+n)
        for level in LEVELS:
            route(n,level)
            route(n,level,'text',scope='redacted')
            route(n,level,'review',scope='redacted')
    print(len(ref),'位 Bot 和主聊天模型一致，已核对四级 Worker 和双评审策略')

def directive(n):
    return f"""
## 动态调度与上下文纪律

默认模型为 {home(n)}。受管入口为 python3 -B {a.ROOT}/engine/cli.py auto。
按任务形态动态派发：轻量问答当前对话直答；独立业务讨论优先 `--chat new --subject <任务号>`；改代码/测试/QA 在主聊天或任务专属对话内运行 `auto item {n} <子单号>` 拉起隔离 Worker（回执留在原对话，不污染主聊天）。
读单用 `ticket brief <单号>`，评论 ≤ 500 字，长证据存 `05-材料与证据/`，禁止 `waiting → waiting` 空更新。调用 Orca CLI 直接写字面量 `orca`。
仅预算支出与跨项目扩范围需CEO确认；DEV 走本地预检 + 单评，双评仅用于 critical 最终验收。
"""

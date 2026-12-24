"""The only reader of the Orca CLI. No direct access to Orca storage."""
import json
import re
from pathlib import Path
import api
from api import check, cli, atomic, lock
BIND=api.binding()
HOME=Path.cwd().resolve()
PROJECT,=[p for p in api.PROJECTS.values() if HOME==api.ROOT/'bots'/BIND['folders'][p['lead']]]
PID=PROJECT['code']
LEAD=PROJECT['lead']
ROLES=PROJECT['members']
STAGES=PROJECT['stages']
KEY=PID+r'-[A-Z0-9]+(?:-[A-Z0-9]+)*'
TITLE = re.compile(r'^\[(' + KEY + r')(?:/([A-Z0-9-]+))?\]\s*(.*)$', re.S)
STATUS = dict(planned='待执行',in_progress='执行中',waiting='等待外部',needs_you='待你决定',done='已关闭',canceled='已取消')
MARKER=PID+'FLOW '

def roster():
    rows=api.roster(BIND['ids'],LEAD)
    return {name:rows[name] for name in ROLES}

def items(bots, include_closed=True):
    seen={}
    for role in ROLES:
        args=['bot','item','list','--bot',role,'--limit','100']
        if include_closed:
            args.append('--all')
        cursor=None
        pages=set()
        while True:
            response=cli(*args,*(['--cursor',cursor] if cursor else []))
            check(response.get('botId',bots[role]['id'])==bots[role]['id'], 'Bot 身份变化，请重新同步')
            check(isinstance(response['items'],list),'Items 返回格式不兼容')
            for row in response['items']:
                m=TITLE.fullmatch(row['title'])
                if not m:
                    continue
                n=row['number']
                check(type(n) is int and n>0 and row['uid'], 'Item 缺少唯一标识')
                check(row['owner']['botId']==bots[role]['id'],f'Item {n} 归属不符')
                check(n not in seen, f'Item {n} 在翻页时变化，保留旧快照，稍后重试')
                status=row['status'].replace('-','_')
                if status=='working':
                    status='in_progress'
                check(status in STATUS,'存在未知状态，暂停同步')
                out={**row, 'role':role,'status':status,'key':m[1],'step':m[2] or '', 'name':m[3]}
                if role==LEAD and not m[2] and not row.get('description'):
                    full=cli('bot','item','show',n)['item']
                    check(full['uid']==row['uid'] and full['version']==row['version'],'任务在同步时变化')
                    out['description']=full.get('description')
                seen[n]=out
            cursor=response.get('nextCursor')
            if not cursor:
                break
            check(cursor not in pages, 'Items 分页游标重复')
            pages.add(cursor)
    return list(seen.values())

def flow(item):
    text=(item.get('description') or '').splitlines()
    if not text or not text[0].startswith(MARKER):
        return None
    state=json.loads(text[0][len(MARKER):])
    check(isinstance(state,dict) and state.get('plan') and set(state['plan'])<=STAGES.keys()
          and isinstance(state.get('accepted'),dict), '主单计划格式异常')
    api.registry.check_plan(PROJECT,state['plan'])
    check(set(state['accepted'])<=set(state['plan']),'计划以外的验收记录')
    return state

def accepted(state, child):
    return bool(state and child['status']=='done' and child['role']==STAGES.get(child['step'])
                and state['accepted'].get(child['step'])==[child['uid'],child['version']])


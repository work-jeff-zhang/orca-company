"""Copied beside the original ticket.py. A cross-product root must already exist."""
import json
import re
from pathlib import Path
import hashlib
def digest(x):
    data=json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()
def verify(b,action,key,bots,master,children):
    pid=key.split('-')[0]
    if not key.startswith(pid+'-CROSS-') or action=='status':return
    code=key[len(pid)+1:]
    b.check(action!='new' and master and re.fullmatch(r'CROSS-[A-Z0-9]+(?:-[A-Z0-9]+)*',code),'跨产品必须使用 Commander 派来的原主单')
    home=b.api.runtime()
    def get(path):
        b.check(not path.is_symlink() and not home.is_symlink(),'绑定文件异常')
        return b.api.read(path)
    conf=get(home/'binding.json')
    ids=conf['ids']
    b.check(pid==b.PID and all(ids[k]==v['id'] for k,v in bots.items()),'产品团队未启用或 ID 变化')
    b.check((master.get('madeBy') or {}).get('botId')==ids['Commander'],'来源不是已绑定的 Commander')
    rec=get(home/'decisions'/(code+'-contract.json'))
    req=get(home/'requests'/(code+'_'+pid+'.json'))
    b.check(master['uid']==req.get('uid') and master['number']==req.get('number'),'派单回执未确认')
    lead=b.LEAD
    b.check(all(x['step'] in b.PROJECT['cross_plan'] and x['role']==b.STAGES[x['step']] and
                (x.get('madeBy') or {}).get('botId')==ids[lead] for x in children if x['step']),'产品子单身份异常')
    b.check(b.flow(master)['plan']==b.PROJECT['cross_plan'] and
            rec['brief_hash'][pid]==digest(master['description'].partition('\n')[2]),'协议或计划变化')
    # Verify receipt without reading the other product's tasks.
    root=b.cli('bot','item','show',rec['number'])['item']
    b.check(root['uid']==rec['root'] and root['owner']['botId']==ids['Commander'] and
            root['status'].replace('-','_') in ('planned','in_progress','working','waiting') and
            (root.get('assignee') or {}).get('kind')!='owner','总单暂不可用')
    import cross
    s=cross.spec(root)['spec']
    b.check(pid in cross.slots(s) and rec['stage']=='contract' and rec['key']==code,'审批项目或协议不符')
    import federation,automation
    if federation.scope(s):
        b.check(automation.joint(root,s,'协作计划'),'当前授权版本缺失计划双评')
    b.check(s['key']==code and b.api.approval_scope(root['uid'],s,ids)==rec['token'] and cross.approved(code,'contract',rec['token']),'批准范围已变化')

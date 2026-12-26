"""Run only in the Commander's home chat. JSON in Orca Items is authoritative."""
import argparse
import json
from pathlib import Path
import re
import sys
import api as a
import automation
import federation as fed

TAG='HQ4 '
KEY=r'CROSS-[A-Z0-9]+(?:-[A-Z0-9]+)*'


def slots(s):
    return tuple(p for p in a.PROJECTS if p in s)

REQUIRED={'key','title','mode','contract_version','contract','acceptance'}

def validate(s):
    a.check(len(slots(s))>=2 and set(s)==REQUIRED|set(slots(s)) and all(isinstance(x,str) and x.strip() and '待填写' not in x and '\x00' not in x for x in s.values()),'请补全项目字段')
    a.check(all(a.PROJECTS[pid]['cross_plan'] for pid in slots(s)),'参与项目尚未配置跨项目交付计划')
    a.check(re.fullmatch(KEY,s['key']) and len(s['key'])<=48,'编号如 CROSS-001')
    a.check(s['mode'] in ['exercise','production'] and re.fullmatch(r'[a-zA-Z0-9._-]{1,50}',s['contract_version']),'协议版本或模式错误')
    a.check(len(a.dump(s))<=6500 and len(s['title'])<=85 and s['title'].isprintable(),'请缩短协议或标题')
    return s

def spec(row):
    raw=row['description']
    a.check(raw.startswith(TAG),'旧主单或非法格式')
    data=json.loads(raw[len(TAG):])
    s=validate(data['spec'])
    a.check(row['title']=='['+s['key']+'] '+s['title'] and not (row.get('madeBy') or {}).get('botId'),'总单身份不符')
    return data

def header(s):
    return 'HQ4 '+a.dump(s)

def brief(s,p,root):
    note='演练，只交纸面样例，不读真实项目，不启动 Worker。' if s['mode']=='exercise' else '只改本项目获准的工作树，QA 需独立复核，启动 Worker 须有授权。'
    return '\n'.join([f"HQ4 {s['key']} #{root['number']} | {s['mode']} | {s['contract_version']}",
           '只负责 '+p+'。先读 skills/hq-intake/SKILL.md，复用本单，禁止新建主单。'+note,
           '接口约定 '+s['contract'],'本项目交付 '+s[p],'验收 '+s['acceptance'],
           '禁止越权、外发、合并、上线及付费。按 '+ ' → '.join(a.PROJECTS[p]['cross_plan'])+' 分阶段验收后提交版本和证据。'])

def fmt_token(root,s,ids):
    return a.approval_scope(root['uid'],s,ids)
def receipt(key,stage):
    return a.safe(a.runtime()/'decisions'/f'{key}-{stage}.json')
def approved(key,stage,token):
    file=receipt(key,stage)
    if not file.is_file():return False
    data=a.read(file)
    if data.get('token')!=token:return False
    import approvals
    return data.get('stage')==stage and data.get('key')==key and approvals.receipt_valid(data)

def collect(ids,cache=None):
    groups={}
    for p in ('HQ',*a.PROJECTS):
        for role in (['Commander'] if p=='HQ' else a.TEAMS[p]):
            prefix='['+('' if p=='HQ' else p+'-')
            for r in (cache[role] if cache is not None else a.items(role,ids,prefix+'CROSS-')):
                m=re.fullmatch(re.escape(prefix)+'('+KEY+r')(?:/([A-Z0-9-]+))?\]\s*.*',r['title'],re.S)
                if not m:continue
                k,step=m.groups()
                g=groups.setdefault(k,{})
                slot=p+('/'+step if step else '')
                a.check(slot not in g,'重复任务，停止 '+k+' '+slot)
                a.check((not step and (p=='HQ' or role==a.PROJECTS[p]['lead'])) or
                        (p!='HQ' and fed.base_step(step) in a.PROJECTS[p]['cross_plan'] and role==a.PROJECTS[p]['stages'][fed.base_step(step)]),'异常环节 '+slot)
                g[slot]=r
    return groups

def link_file(key,slot):
    return a.safe(a.runtime()/'requests'/(key+'_'+slot+'.json'))
def check_link(key,slot,row):
    f=link_file(key,slot)
    a.check(f.exists(),'本地派单记录缺失 '+slot)
    status=a.read(f)
    a.check(status.get('uid')==row['uid'] and status.get('number')==row['number'],'派单回执待核对 '+slot)

def state(g,ids):
    root=g['HQ']
    d=spec(root)
    s=d['spec']
    key=s['key']
    check_link(key,'HQ',root)
    token=fmt_token(root,s,ids)
    ok=approved(key,'contract',token)
    stages={}
    versions={}
    a.check(all(k=='HQ' or k.partition('/')[0] in slots(s) for k in g),'未授权的项目单')
    for p in slots(s):
        if p not in g:
            a.check(not any(x.startswith(p+'/') for x in g),'已有孤立子单，请先核对')
            a.check(not link_file(key,p).exists(),'派单未确认或记录消失 '+p)
            stages[p]='未派发'
            continue
        r=g[p]
        check_link(key,p,r)
        first,_,rest=r['description'].partition('\n')
        a.check((r.get('madeBy') or {}).get('botId')==ids['Commander'] and first.startswith(p+'FLOW ') and rest==brief(s,p,root),'项目归属或协议不符 '+p)
        flow=json.loads(first[len(p+'FLOW '):])
        a.check(flow['plan']==a.PROJECTS[p]['cross_plan'],'产品计划异常')
        ready=r['status']=='done'
        for step in flow['plan']:
            slot=p+'/'+fed.current(flow,step)
            child=g.get(slot)
            if child:
                a.check((child.get('madeBy') or {}).get('botId')==ids[a.PROJECTS[p]['lead']],'子单派发人不符')
            valid=bool(child and child['status']=='done' and flow['accepted'].get(step)==[child['uid'],child['version']])
            if valid and s['mode']=='production':valid=automation.valid(a.PROJECTS[p],r,child,step,flow)
            if valid: versions[slot]=[child['uid'],child['version']]
            ready=ready and valid
        if ready:
            versions[p]=[r['uid'],r['version']]
        stages[p]='已验收' if ready else ('待核对' if r['status']=='done' else '待决定' if a.owner_wait(r) else {'canceled':'已取消','planned':'待执行','waiting':'等待外部'}.get(r['status'],'执行中'))
    complete=len(versions)==sum(1+len(a.PROJECTS[p]['cross_plan']) for p in slots(s))
    snapshot=a.digest([token,versions]) if complete else None
    test=d.get('test')
    current=bool(snapshot and test and test['snapshot']==snapshot)
    passed=current and test['result']=='pass' and automation.joint(root,s,'联合验收',test)
    final=a.digest([token,snapshot,test]) if passed else None
    delegated=ok and fed.scope(s)
    accepted=bool(final and (approved(key,'accept',final) or (delegated and fed.accepted(s,root,token,snapshot,final))))
    import approvals
    if not ok:phase=approvals.held(key,'contract',token) or '待确认协议'
    elif not complete:phase='产品交付待复核' if test else '等待各方交付'
    elif not current:phase='需重新联测' if test else '待联合测试'
    elif not passed:phase='联测未通过'
    elif not accepted:phase=approvals.held(key,'accept',final) or ('待总部验收' if delegated else '待CEO验收')
    else:phase='可关闭'
    if root['status']=='done':phase='已验收' if ok and accepted else '关闭后发生变化'
    if root['status']=='canceled':phase='已取消'
    if a.owner_wait(root):phase='总单待决定'
    return dict(key=key,mode=s['mode'],contract=s['contract_version'],contract_ok=ok,phase=phase,products=stages,
                items={k:x['number'] for k,x in g.items()},snapshot=snapshot,contract_token=token,final_token=final)

def rows(groups,ids):
    for key,g in sorted(groups.items()):
        try:yield state(g,ids)
        except (ValueError,KeyError,TypeError,AttributeError,IndexError):
            yield dict(key=key,phase='数据异常，需核对',items={k:r['number'] for k,r in g.items()},products={},mode='unknown',contract='—')

def add(key,slot,title,desc,done,ids):
    f=link_file(key,slot)
    a.check(not f.exists(),'已有派单记录，需人工核对，禁止自动重发')
    role='Commander' if slot=='HQ' else a.PROJECTS[slot]['lead']
    bots=a.roster(ids,'Commander')
    a.check(not bots[role].get('paused'),'目标暂停')
    args=['--status','in-progress'] if slot=='HQ' else ['--for','bot:'+role]
    rec={'title':title,'role':role,'at':a.stamp()}
    a.atomic(f,a.dump(rec))
    x=a.cli('bot','item','add',*args,'--title',title,'--description',desc,'--done-means',done)['item']
    a.check(x['title']==title and x['owner']['botId']==ids[role] and x['uid'] and type(x['number']) is int,'回执异常，请核查')
    a.atomic(f,a.dump({**rec,'uid':x['uid'],'number':x['number']}))
    print('已建单',slot,x['number'])

def run(cmd,arg=None,file=None):
    import approvals
    bind=a.binding()
    ids=bind['ids']
    approvals.actor('Commander',bind)
    groups=collect(ids)
    if cmd=='scan':return list(rows(groups,ids))
    if cmd=='open':
        s=validate(a.read(Path(arg).absolute()))
        key=s['key']
        if key not in groups:
            add(key,'HQ','['+key+'] '+s['title'],header({'spec':s}),('各项目开发与独立 QA、同版联测双评及 Commander 内部验收通过。' if fed.scope(s) else '各项目分别验收约定阶段，联合测试及CEO验收通过。'),ids)
            approvals.offer('contract',key)
            return {'key':key,'phase':'待确认协议'}
        a.check(spec(groups[key]['HQ'])['spec']==s,'同键请求有变化，请用新编号')
    else:key=arg
    a.check(re.fullmatch(KEY,key),'编号格式错误')
    g=groups[key]
    st=state(g,ids)
    if cmd=='open' and st['phase']=='待确认协议':approvals.offer('contract',key)
    if cmd in ('open','status'):return st
    root=g['HQ']
    d=spec(root)
    a.check(root['status'] in a.OPEN and not a.owner_wait(root) and st['contract_ok'],'总单未开放或协议未确认')
    if cmd=='repair':return fed.repair(key,root,ids)
    if cmd=='dispatch':
        a.check(automation.joint(root,d['spec'],'协作计划',perform=True),'协作计划双评未通过')
        fed.dispatched(d['spec'],root,ids)
        fed.amend(root,d['spec'],ids)
        for p in slots(d['spec']):
            fresh=collect(ids)[key]
            a.check(fresh['HQ']['version']==root['version'] and state(fresh,ids)['contract_ok'] and spec(fresh['HQ'])==d,'总单变化')
            if p in fresh:continue
            a.check(all(r['status']!='canceled' and not a.owner_wait(r) for r in fresh.values()),'有取消或待决任务')
            desc=p+'FLOW '+a.dump({'plan':a.PROJECTS[p]['cross_plan'],'accepted':{}})+'\n'+brief(d['spec'],p,root)
            add(key,p,'['+p+'-'+key+'] '+p+' 接口协作',desc,'仅本项目，按本单的阶段计划依次交付、验收并回复总单。',ids)
    elif cmd=='test':
        t=a.read(Path(file).absolute())
        a.check(set(t)=={'snapshot','result','evidence','environment'}|set(slots(d['spec'])) and t['result'] in ['pass','fail'] and
                all(isinstance(v,str) and v.strip() and '待填写' not in v for v in t.values()) and len(a.dump(t))<3000,'测试记录字段不完整')
        a.check(st['snapshot'] and t['snapshot']==st['snapshot'],'待各方交付或版本已变化')
        if d['spec']['mode']=='production':
            a.check(all(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',t[p]) for p in slots(d['spec'])) and t['environment']=='staging','生产需求需各方完整提交号及 staging 联测')
        else:a.check(t['environment']=='exercise','演练只接受纸面推演')
        if d.get('test',{}).get('snapshot')==t['snapshot'] and all(d['test'].get(k)==v for k,v in t.items()):
            if st['phase'] in ('待CEO验收','待总部验收'):fed.conclude(d['spec'],root,ids)
            return state(collect(ids)[key],ids)
        if t['result']=='pass':fed.evidence(g,d['spec'],ids,t)
        if fed.scope(d['spec']):fed.joint_text(d['spec'],t)
        d['test']={**t,'at':a.stamp()}
        if t['result']=='pass':a.check(automation.joint(root,d['spec'],'联合验收',d['test'],perform=True),'联测证据未通过双评')
        a.check(state(collect(ids)[key],ids)==st,'测试期间有变化')
        a.cli('bot','item','set',root['number'],'--expected-version',root['version'],'--description',header(d))
        updated=a.cli('bot','item','show',root['number'])['item']
        a.check(updated['uid']==root['uid'] and updated['description']==header(d) and updated['version']>root['version'],'联合验证回读不符')
        a.cli('bot','item','comment',root['number'],'--text','联合验证 '+a.dump(d['test']))
        if t['result']=='pass':fed.conclude(d['spec'],root,ids)
        elif fed.scope(d['spec']):
            fed.record(key,root['number'],'联测退回','Commander',snapshot=t['snapshot'],evidence=a.digest(t))
            fed.retry_joint(collect(ids)[key],d['spec'],ids,d['test'])
    elif cmd=='close':
        a.check(st['phase']=='可关闭' and state(collect(ids)[key],ids)==st,'未取得当前版本的最终验收')
        a.cli('bot','item','set',root['number'],'--expected-version',root['version'],'--status','done','--comment','记录联合验收 '+st['final_token'][:12]+'。不包含发布授权。')
    else:raise ValueError('未知操作')
    return state(collect(ids)[key],ids)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='cmd',required=True)
    for name in ('scan','open','dispatch','status','test','close','repair'):
        q=sub.add_parser(name)
        if name!='scan':q.add_argument('arg')
        if name=='test':q.add_argument('file')
    try:
        with a.lock(a.safe(a.runtime()/'cross.lock')):
            print(json.dumps(run(**vars(parser.parse_args())),ensure_ascii=False,indent=2))
    except Exception as e:sys.exit('未确认操作，查真实 Items 和请求记录，勿盲重发。'+str(e))

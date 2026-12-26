"""Commander Home Chat project admission. No decision text can be provided by a caller."""
import os,re,subprocess,sys
from pathlib import Path
import api as a, approvals as ap, onboard, registry, storage, scheduler
import admission_native as resources
from api import check

STAGES=('launch','handover')
CLOSED={'已验收','已取消','待调整','已失效'}
ACTOR='Commander'
BOARD='11-项目接入管理/项目接入总看板.md'
DEMO=dict(code='DEMO46',name='示例项目46',repo='example-org/demo46',description='验证新项目接入流程，不创建正式成员。',visibility='private',team='standard')

def ledger():return a.safe(a.runtime()/'managed/intake.json')
def board():return a.safe(a.ROOT/a.COMPANY['hq']/BOARD)
def render(rows):
    from dashboard import table
    parts=['# 项目接入总看板','[[CEO经营总看板]] · [[待我审批]]',
           '请在 Commander 主聊天发起或继续接入，在 Orca Items 的「需要你」立项与验收。Bot 创建卡由本人确认。所有新计划保持暂停。']
    for label,drill in [('项目接入',False),('隔离演练',True)]:
        lines=[]
        for x in reversed(rows):
            if x['drill']!=drill:continue
            p=x['project']
            def outcome(stage):
                y=x.get(stage,{})
                return '#'+str(y['number'])+' '+y.get('choice','待本人选择') if y else '—'
            lines.append([x['key'],p['name'],p['repo'],p['lead'],x['state'],outcome('launch'),outcome('handover'),x['updated']])
        parts+=['## '+label,table(['编号','项目','仓库','负责人','进度','立项','验收','更新时间'],lines,'暂无记录。')]
    for x in reversed(rows):
        p=x['project']
        parts+=['## '+x['key']+' · '+p['name'],'、'.join(p['members'])+' · '+p['visibility']+' · '+p['group']+' · '+p['vault']]
        if x.get('backup'):parts.append('备份路径 '+x['backup'])
        parts+=['- '+s for s in x['history']]
    return '\n\n'.join(parts)+'\n'

def read():
    f=ledger();raw=f.read_bytes()
    obj=registry.parse(raw.decode())
    rows=obj['rows']
    check(obj['schema']=='4.6' and obj['page']==storage.fingerprint(board())==a.digest(render(rows).encode()),'接入台账或看板被修改，已停止')
    check(len(rows)==len({x['key'] for x in rows}),'接入编号重复')
    for x in rows:
        check(x['plan']==fingerprint(x),'接入方案变化，禁止继续')
    return rows,(a.digest(raw),obj['page'])

def write(rows,prior):
    body=render(rows)
    storage.commit({ledger():(prior[0],a.dump(dict(schema='4.6',rows=rows,page=a.digest(body.encode())))),board():(prior[1],body)})
    return read()[1]

def init():
    check(not ledger().exists() and not board().exists(),'已有同名接入台账或看板')
    write([],(None,None))

def fingerprint(x):
    return a.digest({k:x[k] for k in ('key','project','drill','github','baseline','rules','schedules','location','policy') if k in x})

def find(rows,key):
    matches=[x for x in rows if x['key']==key]
    check(len(matches)==1,'未找到该接入编号')
    return matches[0]

class Run:
    def __init__(self,key):
        self.rows,self.prior=read()
        self.x=find(self.rows,key)
    def mark(self,state,detail=''):
        x=self.x
        msg=state+(' · '+detail if detail else '')
        if not x['history'] or x['history'][-1].split(' ',1)[1]!=msg:
            x['updated']=a.stamp()
            x['history'].append(x['updated']+' '+msg)
        x['state']=state
        self.prior=write(self.rows,self.prior)
        print(x['key'],msg)

def project(raw):
    raw=dict(raw)
    if 'team' in raw:
        template=raw.pop('team')
        roles={'manage':[], 'dev':['Dev'], 'standard':['Dev','QA'],
               'market':['Dev','Growth','Studio','Ads'], 'oss':['Dev','Docs']}[template]
        raw.setdefault('kind','open_source' if raw['visibility']=='public' else 'general')
        check(set(raw)=={'kind','name','code','repo','description','visibility'},'模板和自定义团队不能混用')
        lead=raw['name']+('-Maintainer' if template=='oss' else '-Lead')
        stages={s.upper():raw['name']+'-'+s for s in roles}
        members=[lead,*stages.values()]
        if 'DEV' in stages:stages.setdefault('QA',stages['DEV'])
        raw.update(lead=lead,members=members,stages=stages)
    check(raw['code'] not in a.PROJECTS and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+',raw['repo']),'已有项目或 GitHub 仓库格式错误')
    c,p=registry.candidate(a.COMPANY,raw)
    check(len(p['description'])<=300 and len(p['name'])<=50 and len(a.dump(p))<4400,'请精简项目方案')
    check(all(not n.startswith('.') for n in p['members']),'成员名错误')
    return c,p

def schedule_names(c,p):
    previous=a.COMPANY
    try:
        a.configure(c)
        jobs=scheduler.render(dict(ids={n:n for n in a.NAMES}))
        check(scheduler.spec()['pause_all'] and all(not x['native']['enabled'] for x in jobs.values()),'项目接入要求所有定时任务暂停')
        return sorted(k for k,row in jobs.items() if row['code']==p['code'])
    finally:a.configure(previous)

def getcard(x,stage):
    return next((r for r in reversed(ap.load()[0]) if r['stage']==stage and r['key']==x['key'] and r['drill']==x['drill']),None)

def details(stage,key,drill):
    x=find(read()[0],key)
    check(x['drill']==drill and stage in STAGES,'接入审批类型不匹配')
    p=x['project']
    final=stage=='handover'
    summary=[key+' · '+p['repo']+' · '+p['visibility'],p['description'],
             '负责人 '+p['lead']+' · 成员 '+'、'.join(p['members']),
             '阶段分工 '+a.dump(p['stages'])+' · 依赖 '+a.dump(p['depends_on']),
             '跨项目阶段 '+(' → '.join(p['cross_plan']) or '不参与跨项目派单'),
             '项目群 '+p['group']+' · 负责人加入公司经营管理群',
             '知识库 '+p['vault']+' · 资料 '+p['data'],
             '新增暂停计划 '+str(len(x['schedules']))+' 条。无密钥、外部连接器、发布或支付权限。']
    if 'policy' in x:
        summary.append('类型与审核方式 '+x['policy']+'。仅限授权工作区内的内部任务，业务审批仍须本人决定。'+('' if drill else '批准后按本地提交初始化资料索引，并向本次新成员主聊天各发一次只读自检。'))
    if drill:summary.append('仅验证真实审批交互和外置卷隔离演练，不创建正式项目、成员、群聊或知识库。')
    else:
        summary.append('仓库 '+x['location']+'。批准后先备份，再初始化项目和团队，原生创建卡仍需本人确认。')
    if final:
        check(x.get('evidence') and x.get('launch',{}).get('index')==0,'没有已核验的接入结果')
        summary.append(x['evidence']['summary'])
        summary.append('验收只确认接入结果，定时任务继续暂停。')
    question=('仅演练，' if drill else '')+ap.QUESTIONS[stage]
    title=('【接入演练】' if drill else '【项目接入】')+ap.LABEL[stage]+' · '+p['name']
    public=p['visibility']=='public'
    choices=ap.options(dict(stage=stage,public=public))
    body='\n\n'.join(summary)
    source=a.digest([x['plan'],x['evidence'] if final else None,x.get('round',0) if final else 0])
    return dict(role=ACTOR,paper=False,public=public,title=title,description=body,question=question,
                options=choices,source=source,scope=a.digest([stage,source,title,body,choices,question]))

def confirm(x,r):
    check(r and r['state']=='已登记' and r.get('closed') and r['role']==ACTOR and r['bot']==a.binding()['ids'][ACTOR]
          and r['home']==a.read(a.runtime()/'managed/identities.json')[ACTOR]['home'] and
          r['scope']==details(r['stage'],x['key'],x['drill'])['scope'],'审批未完成或版本已失效')
    item,events=ap.show(r)
    check(item['status']=='done' and a.digest(events)==r['closed'] and ap.answer(r,events)==r['answer'],'本人回复、原问题或凭证失效')
    return r['answer']['index']

def issue(run,stage):
    x=run.x
    ap.offer(stage,x['key'],x['drill'])
    r=getcard(x,stage)
    check(r and r['state']=='待CEO确认','原审批单待核对')
    x[stage]=dict(number=r['number'])
    run.mark('待接入验收' if stage=='handover' else '待批准立项','Orca Item #'+str(r['number']))

def propose(raw,drill):
    c,p=project(raw)
    rows,prior=read()
    active=[x for x in rows if x['state'] not in CLOSED]
    if active:
        x,=active
        check(p==x['project'] and drill==x['drill'],'请先处理在途接入 '+x['key'])
        print('沿用',x['key'],x['state'])
        if not getcard(x,'launch') or getcard(x,'launch')['state']=='创建中':return issue(Run(x['key']),'launch')
        return
    uid='isolated' if drill else resources.github(p)
    if not drill:resources.absent(p)
    location='隔离演练' if drill else '复用现有 Orca 项目' if resources.listed(p) else '核对本地仓库，缺失时克隆至 '+str(resources.local_path(p))
    key='JOIN-'+p['code']+'-'+str(len(rows)+1).zfill(3)
    x=dict(key=key,project=p,drill=drill,github=uid,location=location,baseline=a.digest(a.COMPANY),
           rules=a.digest(scheduler.spec()),schedules=schedule_names(c,p),state='待提问',updated=a.stamp(),history=[],offers={},bots={})
    x['policy']=policy(p)
    x['plan']=fingerprint(x)
    rows.append(x)
    write(rows,prior)
    issue(Run(key),'launch')

def paused():
    check(scheduler.spec()['pause_all'] and all(not j['enabled'] for j in scheduler.audit()),'发现启用计划或调度漂移，本次接入停止')

def evidence(x):
    import v4
    p=x['project'];bind=a.binding()
    check(a.PROJECTS.get(p['code'])==p and resources.listed(p) and resources.github(p)==x['github'],'项目或仓库身份变动')
    check(all(bind['ids'][n]==x['bots'][n] for n in p['members']),'成员身份变化')
    v4.verify(actor=ACTOR,check_cards=False)
    paused()
    actual=scheduler.manifest()
    schedules={name:actual[name]['id'] for name in x['schedules']}
    sidebar=a.read(a.runtime()/'managed/sidebar.json')
    group,=[g for g in sidebar if g['group']==p['group']]
    home=a.read(a.runtime()/'managed/identities.json')
    roles={}
    for n in p['members']:
        f=a.ROOT/'bots'/bind['folders'][n]
        roles[n]=[home[n],storage.fingerprint(f/'SOUL.md'),{k:storage.fingerprint(f/'skills'/k/'SKILL.md') for k in home[n]['skills']}]
    import readiness
    receipt=readiness.test(p['members'],x['key'],ACTOR)
    check(receipt,'主聊天运行自检未通过')
    import knowledge
    doc=storage.fingerprint(a.ROOT/p['vault']/knowledge.INDEX)
    return dict(summary=f"已完成本项目各主聊天的只读自检与仓库资料初始化。已核对 {len(roles)} 位新成员的 ID、主聊天、项目、角色、工具权限、群成员、默认回复人、目录、独立知识库、会议管理及总部看板。新增 {len(schedules)} 条计划均暂停。",
                proof=a.digest([x['plan'],x['bots'],group,roles,schedules,bind['config_hash'],receipt,doc]))

def rehearse():
    # The child process creates a separate home/company in a TemporaryDirectory and only uses fixture APIs.
    import paths as pmod
    scratch=pmod.scratch_dir()
    check(scratch.parent.is_mount() and scratch.is_dir(),'演练需要挂载外置工作卷')
    child=subprocess.run([sys.executable,'-B',str(a.BASE/'test_v46.py'),'--sample'],capture_output=True,
                         env={**os.environ,'TMPDIR':str(scratch)},timeout=180,text=True,stdin=subprocess.DEVNULL)
    check(child.returncode==0 and child.stdout.rstrip().endswith('PASS admission isolated'),'隔离注册测试未通过，暂停验收')
    return dict(summary='已在临时公司目录验证 3 位模拟成员、群聊及文件夹绑定、知识库与会议文件、暂停任务和登记回读。原生创建卡、群聊和 Obsidian 登记采用模拟接口。临时目录已清理。',
                proof=a.digest((a.BASE/'test_v46.py').read_bytes()))

def policy(p):
    t=a.COMPANY['policies']['types'][p['kind']]
    import routing
    return t['label']+' · V5.1 授权经营、跨项目单次授权、零初始预算、独立QA、自动分级、按额度与历史选模、关键任务强制双评、暂停计划 · '+'、'.join(n+' '+routing.home(n,p)+(' 替我批准' if v=='auto' else ' 请求批准') for n,v in registry.access(a.COMPANY,p).items())

def check_plan(x):
    check(x.get('policy')==policy(x['project']),'接入授权策略变化')
    check(fingerprint(x)==x['plan'] and x['rules']==a.digest(scheduler.spec()),'接入计划或调度模板发生变化')
    if x['drill']:
        check(x['project']==project(DEMO)[1],'演练内容异常')
        return
    p=x['project']
    check(resources.github(p)==x['github'],'仓库 ID 或可见性变化')
    if p['code'] not in a.PROJECTS:
        check(a.digest(a.COMPANY)==x['baseline'],'公司注册表已改变，请重新核对立项方案')
        c,_=project(p)
        check(schedule_names(c,p)==x['schedules'],'新增计划变化')
    else:check(a.PROJECTS[p['code']]==p,'项目已被其他方案登记')

def proof(x):
    r=getcard(x,'launch')
    check(confirm(x,r)==0 and r['number']==x['launch']['number'],'未获本项目立项授权')
    check_plan(x)

def prepare(run):
    import admission_backup
    x=run.x;p=x['project']
    proof(x)
    check(not x['drill'],'演练不能创建正式资源')
    paused()
    if p['code'] in a.PROJECTS:
        check(x.get('backup') and x['bots'],'无本次接入的身份凭证')
        return True
    if not x.get('backup'):
        run.mark('备份前核对')
        resources.absent(p)
        x['backup']=admission_backup.backup(x['key'])
        run.mark('已备份')
    if x['location']=='复用现有 Orca 项目':check(resources.listed(p),'原有仓库未找到，请恢复原绑定后再继续')
    resources.ensure_repo(p)
    onboard.prepare(p)
    found=resources.roster(p)
    for n in p['members']:
        if n in found:
            check(n in x['offers'],'发现未通过本次提议建立的同名成员，停止')
            uid=found[n]['id']
            check(x['bots'].get(n,uid)==uid,'新成员 ID 改变')
            x['bots'][n]=uid
        else:
            check(n not in x['bots'],'已登记成员消失，不重复创建')
            if n not in x['offers']:
                check(n not in resources.roster(p),'成员在创建前发生变化，暂停核对')
                x['offers'][n]='等待核对回执'
                run.mark('创建提议中',n)
                resources.offer(p,n)
                x['offers'][n]='已提议'
                run.mark('待本人创建 Bot',n)
    missing=[n for n in p['members'] if n not in x['bots']]
    if missing:
        run.mark('待本人创建 Bot','、'.join(missing))
        print('请本人在主聊天核对创建卡。回执不明时禁止重复创建。创建后继续接入。')
        return False
    checks=resources.desktop(p,x['bots'])
    if checks:
        run.mark('待界面配置','、'.join(i['action'] for i in checks))
        print('下一步由 Commander 根据 project-onboarding 技能操作原生界面，完成后继续接入。')
        print(a.dump(checks))
        return False
    run.mark('核验并登记')
    import v4
    proof(x)
    c,p=project(p)
    paused()
    onboard.apply(c,p,lambda:v4.verify(actor=ACTOR),admission=x)
    return True

def advance(run):
    x=run.x
    if x['state'] in CLOSED:
        print(x['key'],x['state']);return
    launch=getcard(x,'launch')
    if not launch or launch['state'] in ('创建中','需重新确认'):return issue(run,'launch')
    if launch['state'] in ('待CEO确认','登记中'):
        print('待处理立项单',launch['number']);return
    decision=confirm(x,launch)
    x['launch']=dict(number=launch['number'],**launch['answer'])
    if decision!=0:return run.mark('待调整' if decision==1 else '已取消',launch['answer']['choice'])
    if x['state'] in ('待批准立项','待提问'):run.mark('已批准立项','本人事件 '+x['launch']['event'])
    proof(x)
    final=getcard(x,'handover')
    if final and x.get('handover',{}).get('number')==final.get('number'):
        if final['state'] in ('待CEO确认','登记中'):
            print('待处理验收单',final['number']);return
        if final['state']=='已登记':
            index=confirm(x,final)
            x['handover']=dict(number=final['number'],**final['answer'])
            if index==0:
                if not x['drill']:check(evidence(x)==x['evidence'],'验收期间绑定变化，停止接入')
                if not x['drill']:
                    import readiness
                    p=x['project']
                    f=readiness.acceptance(p)
                    done=readiness.accepted_text(p,'Orca Item #'+str(final['number']))
                    waiting='# '+p['name']+' · 接入状态\n\n待本人验收，保持只读。\n'
                    if f.read_text()!=done:storage.commit({f:(a.digest(waiting.encode()),done)})
                return run.mark('已验收','本人事件 '+final['answer']['event'])
            if x['state']!='待整改':return run.mark('待整改','验收退回，不自动重提')
            x['round']=x.get('round',0)+1
            x.pop('handover')
            x.pop('evidence',None)
            run.mark('重新核验')
    if 'evidence' not in x:
        if x['drill']:
            run.mark('隔离演练中')
            result=rehearse()
        else:
            if not prepare(run):return
            import readiness
            run.mark('核对团队主聊天')
            if not readiness.test(x['project']['members'],x['key'],ACTOR,issue=True,seconds=45):
                print('请核对原主聊天，随后 resume 同一接入编号。不得重复发送。')
                return
            result=evidence(x)
        x['evidence']=result
        run.mark('已核验',result['summary'])
    issue(run,'handover')

def sync(number):
    r,=[r for r in ap.load()[0] if r.get('number')==number and r['stage'] in STAGES]
    run=Run(r['key'])
    x=run.x
    check(r['id']==getcard(x,r['stage'])['id'],'该单已被后续版本替代')
    if r.get('closed') and x.get(r['stage'],{}).get('event')==r['answer']['event']:
        print('此决定已处理。如需接续，请用 resume',x['key'])
        return
    if r['stage']=='handover' and not x['drill']:
        proof(x)
        check(evidence(x)==x['evidence'],'验收前现场有变，请先核对并恢复登记内容')
    ap.sync(number)
    advance(run)

def verify():
    rows,_=read()
    for x in rows:
        if x['state']=='已验收':
            if not x['drill']:
                p=x['project']
                current=a.PROJECTS.get(p['code'])
                check(current and current['repo']==p['repo'] and current['lead']==p['lead'] and
                      all(a.binding()['ids'].get(n)==uid for n,uid in x['bots'].items()),'已接入项目或角色绑定漂移')
            for stage in STAGES:
                r=getcard(x,stage)
                check(confirm(x,r)==0 and x[stage]['event']==r['answer']['event'],'接入审批凭据异常')
    print('项目接入台账已核对，正式',sum(not x['drill'] for x in rows),'演练',sum(x['drill'] for x in rows))

def register(modes):
    sub=modes.add_parser('intake',help='Commander 主聊天接入项目').add_subparsers(dest='op',required=True)
    sub.add_parser('propose').add_argument('--data',required=True)
    sub.add_parser('drill')
    sub.add_parser('list')
    sub.add_parser('sync').add_argument('number',type=int)
    sub.add_parser('resume').add_argument('key')

def command(args):
    os.umask(0o077)
    with a.lock(a.runtime()/'register.lock'),a.lock(a.runtime()/'sync.lock'),a.lock(a.runtime()/'meetings.lock'),a.lock(a.runtime()/'cross.lock'):
        ap.actor(ACTOR,a.binding())
        if args.op=='list':read();print(board().read_text());return
        if args.op=='drill':return propose(DEMO,True)
        if args.op=='propose':return propose(registry.parse(args.data),False)
        if args.op=='sync':return sync(args.number)
        if args.op=='resume':
            run=Run(args.key)
            for stage in reversed(STAGES):
                r=getcard(run.x,stage)
                if r and r['state'] in ('待CEO确认','登记中'):
                    return sync(r['number'])
            return advance(run)
        raise ValueError('未知接入操作')

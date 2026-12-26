"""Orca Items decisions. Only a bound Home Chat can post or consume an answer."""
from datetime import datetime
import re
import api as a
from api import check
import storage, cross, meetings as hq, project_meetings as pm

LABEL={'request':'协作申请','contract':'执行计划','accept':'成果验收'}
CHOICES={'request':['同意移交','退回修改','拒绝申请'],
         'contract':['批准执行','要求调整','取消计划'],
         'accept':['验收通过','要求返工']}
QUESTIONS={'request':'是否将本次摘要移交 Commander?',
           'contract':'是否批准按本版执行计划派单?',
           'accept':'是否通过本版成果及联测证据的最终验收?'}
INTAKE=('launch','handover')
LABEL.update(launch='项目立项',handover='接入验收')
CHOICES.update(launch=['批准立项','调整方案','取消立项'],handover=['验收通过','退回整改'])
QUESTIONS.update(launch='是否批准本次项目及团队接入方案?',handover='是否确认本次项目接入验收通过?')
PAGE='跨项目审批记录.md'
DONE='核验CEO在本单的明确选择并登记到 Obsidian。仅关闭审批单，不代表业务已完成。'

class Obsolete(ValueError):
    """The original submission is no longer eligible for this decision."""

LABEL.update(budget='预算调整',direction='产品方向',privacy='真实数据范围',external='外部或生产动作')
for kind in ('budget','direction','privacy','external'):
    CHOICES[kind]=['批准本项范围','退回调整','拒绝']

def path():
    return a.safe(a.runtime()/'managed'/'approvals.json')

def page():
    return a.safe(hq.folder()/PAGE)

def render(rows):
    rows=[r for r in rows if r['stage'] not in INTAKE]
    out=['# 跨项目审批记录','[[全公司会议与决议总看板]] · [[待我审批]]',
         '请在 Orca → Items → 需要你 作决定。时间为北京时间。只记录编号与结论，原文和证据在对应 Item。']
    out.append('## 待你处理')
    pending=[[r['key'],LABEL[r['stage']],r['role'],'#'+str(r.get('number','—')),r['state']]
             for r in rows if not r['drill'] and not r.get('paper') and not r.get('closed')]
    out.append(pm.d.table(['来源','环节','发起人','Item','状态'],pending,'暂无待处理的跨项目审批。'))
    for drill in (False,True):
        out.append('## 演练（不授权正式业务）' if drill else '## 正式审批')
        lines=[]
        for r in reversed(rows):
            if (r['drill'] or r.get('paper',False))!=drill:continue
            ans=r.get('answer',{})
            status=ans.get('choice',r['state'])
            if r['state'] in ('已失效','需重新确认'):status+=' · '+r['state']
            lines.append([r['key'],LABEL[r['stage']],r['role'],'#'+str(r.get('number','—')),r['scope'][:12],
                          status,ans.get('at',r['created']),ans.get('event','—')])
        out.append(pm.d.table(['来源','环节','发起人','Item','版本','CEO决定或状态','时间','事件'],lines,'暂无记录。'))
    return '\n\n'.join(out)+'\n'

def load():
    raw=path().read_bytes()
    import registry
    obj=registry.parse(raw.decode())
    rows=obj['rows']
    check(obj['schema']=='4.5' and storage.fingerprint(page())==obj['page']==a.digest(render(rows).encode()),'审批台账或笔记有外部修改，停止')
    nums=[r['number'] for r in rows if 'number' in r]
    check(len(nums)==len(set(nums)) and len({r['id'] for r in rows})==len(rows),'审批编号重复')
    return rows,a.digest(raw),obj['page']

def save(rows,prior,edits=None):
    md=render(rows)
    data=dict(schema='4.5',page=a.digest(md.encode()),rows=rows)
    storage.commit({**(edits or {}),path():(prior[0],a.dump(data)),page():(prior[1],md)})
    return load()[1:]

def init():
    check(not path().exists() and not page().exists(),'已有审批台账')
    save([],(None,None))

def actor(role,bind):
    a.roster(bind['ids'],role)
    home=a.read(a.runtime()/'managed/identities.json')[role]['home']
    me=[r for r in a.cli('bot','chats')['chats'] if r.get('self') and not r.get('closed')]
    check(len(me)==1 and me[0]['id']==home and me[0]['home'],'须由 '+role+' 在已绑定的主聊天处理')
    return home

def details(stage,key,drill,ids):
    """Build an immutable view from the authoritative ledgers and native business Items."""
    if stage in INTAKE:
        import intake
        return intake.details(stage,key,drill)
    role=a.COMPANY['commander']
    paper=False
    if stage=='request' or drill:
        code=key.partition('-')[0]
        p=a.PROJECTS[code]
        m=pm.find(pm.load(p)[0],key)
        req=m['request']
        check(m['id']==key and pm.exercise(m)==drill and req['state']==('演练已核验' if drill else '待CEO确认'),'该申请未在等待审批')
        codes=[code,*req['targets']]
        if stage=='request':role=p['lead']
        subject=p['name']+' → '+'、'.join(a.PROJECTS[k]['name'] for k in req['targets'])
        body='拟移交摘要\n'+req['brief']+'\n只允许移交这一段摘要，不派单。'
        scope=[m['source']['id'],req,[(k,a.PROJECTS[k]['project_id'],ids[a.PROJECTS[k]['lead']],a.PROJECTS[k]['visibility']) for k in codes],ids[a.COMPANY['commander']]]
        if drill:
            check(m.get('item') and m['item']['status']=='done','须有已完成的项目会议演练单')
            if stage!='request':
                prev='request' if stage=='contract' else 'contract'
                older=[r for r in load()[0] if r['drill'] and r['key']==key and r['stage']==prev]
                check(older and older[-1]['state']=='已登记' and older[-1]['answer']['index']==0,'前一阶段演练尚未通过')
                scope.append(older[-1]['answer'])
            if stage=='contract':body='纸面计划 v1\n两方分别核对样例的日期与订单数列，列名和顺序一致即通过。只模拟审批。'
            if stage=='accept':body='纸面验收 v1\n预期与样例均为「日期、订单数」，列名和顺序一致。仅验证审批流程，不代表真实联测。'
    else:
        check(re.fullmatch(cross.KEY,key),'无效总单编号')
        g=cross.collect(ids)[key]
        root=g['HQ']; obj=cross.spec(root); spec=obj['spec']
        check(spec['key']==key,'总单编号不匹配')
        paper=spec['mode']=='exercise'
        st=cross.state(g,ids)
        if st['phase']!=('待确认协议' if stage=='contract' else '待CEO验收') or root['status'] not in a.OPEN:
            raise Obsolete('当前阶段不可提交审批')
        codes=list(cross.slots(spec))
        subject=spec['title']
        token=st['contract_token' if stage=='contract' else 'final_token']
        scope=[token,root['uid'],root['version'],root['number'],obj]
        parts=[f"[总部总单](item:{root['number']}) · 协议版本 "+spec['contract_version'],'共同约定\n'+spec['contract']]
        for k in codes:
            p=a.PROJECTS[k]
            steps=' → '.join(s+' / '+p['stages'][s] for s in p['cross_plan'])
            parts.append(p['name']+' · '+p['lead']+' · '+steps+'\n'+spec[k])
        parts.append('验收标准\n'+spec['acceptance'])
        if stage=='accept':
            parts+=['联测证据和交付版本\n'+a.dump(obj['test']),
                    ' · '.join(f"[{slot}](item:{number})" for slot,number in st['items'].items())]
        body='\n\n'.join(parts)
    public=any(a.PROJECTS[k]['visibility']=='public' for k in codes)
    choices=options(dict(stage=stage,public=public))
    if public:
        body+='\n涉及开源项目。仅在已核实范围可公开时同意。'
    tag='【审批演练】' if drill else '【跨项目审批】'
    if paper:tag='【纸面协作】'
    title=tag+LABEL[stage]+' · '+subject
    limit='仅作演练，不移交、不派单、不授予业务权限。' if drill else '仅限本环节，不授权发布、合并、部署、对外传输或支出。'
    if paper:limit='仅授权纸面协作，不得操作真实项目、发布或支出。'
    if stage=='contract' and not drill and not paper:
        import federation
        if federation.scope(spec):
            limit='本版内部 D1 技术范围只审批一次。各方的开发、独立 QA、有限返工和联测双评通过后由 Commander 内部验收。范围变更、预算、外发、生产及真实数据均不在授权内。'
    desc=key+'\n\n'+body+'\n\n'+limit
    question=('仅演练，' if drill else '仅纸面协作，' if paper else '')+QUESTIONS[stage]
    return dict(paper=paper,role=role,title=title,description=desc,options=choices,question=question,public=public,
                source=a.digest(scope),scope=a.digest([stage,key,drill,scope,title,desc,choices,question]))

def show(r):
    data=a.cli('bot','item','show',r['number'])
    x=data['item'];events=data['events']
    check(x['uid']==r['uid'] and x['number']==r['number'] and x['owner']['botId']==r['bot']
          and x['chat']['id']==r['home'] and x['chat']['kind']=='home' and not x.get('madeBy')
          and x['assignee'].get('botId')==r['bot'] and x['assignee']['kind']=='bot'
          and a.digest([x['title'],x['description'],x['doneMeans']])==r['card'],'审批单归属或正文发生变化')
    check(events and events[0]['kind']=='made' and events[-1]['id']==x['lastEventId']
          and len(set(e['id'] for e in events))==len(events),'Item 事件不完整')
    return x,events

def emitter(r,e):
    who=e['actor']
    return who['kind']=='bot' and who['botId']==r['bot'] and who['chatId']==r['home']

def context(r):
    return ('演练，无业务效力。' if r['drill'] else '')+'请核对本单详情，选择一项。'+('含开源项目，请先核准公开范围。' if r['public'] else '')+' 本环节不授权上线或支出。'

def post(r,view,rows,prior,store=save):
    if not r.get('number'):
        matches=[x for x in a.items(r['role'],a.binding()['ids'],view['title'])
                 if x['title']==view['title'] and x['description']==view['description'] and
                 x['uid'] not in {q.get('uid') for q in rows}]
        check(len(matches)==1,'创建回执未知，先核对原单，禁止重复创建')
        r.update(number=matches[0]['number'],uid=matches[0]['uid'])
        prior=store(rows,prior)
    x,events=show(r)
    if x['status']=='in_progress' and len(events)==1 and emitter(r,events[0]):
        opts=[arg for choice in view['options'] for arg in ('--option',choice)]
        a.cli('bot','item','set',r['number'],'--expected-version',x['version'],'--status','needs-you',
              '--comment',context(r),'--ask',view['question'],*opts)
        x,events=show(r)
    q=x.get('question') or {}
    expected=dict(context=context(r),questions=[dict(prompt=view['question'],options=[dict(label=c) for c in view['options']])])
    # A fast reply may have arrived before the first read or while recovering a lost receipt.
    prefix=events[:3]
    check([e['kind'] for e in prefix]==['made','commented','status'] and all(emitter(r,e) for e in prefix)
          and prefix[1]['data'].get('ask')==expected and prefix[2]['data']['to']=='needs_you',
          '提问回执异常，请核对原单')
    r.update(state='待CEO确认',prefix=a.digest(prefix),count=len(prefix),version=len(prefix),ask=prefix[-1]['id'])
    if len(events)==len(prefix):
        check(x['status']=='needs_you' and q.get('eventId')==prefix[1]['id']
              and q['decisions']==[dict(question=view['question'],replies=[dict(label=c,recommended=False) for c in view['options']])],
              '提问状态异常，请核对原单')
        r['version']=x['version']
    else:
        check(x['status']=='in_progress' and len(events)==5 and answer(r,events),'早到回复不匹配')
    store(rows,prior)
    print('已回读「需要你」',x['title'],'#'+str(x['number']))

def offer(stage,key,drill=False):
    with a.lock(a.runtime()/'approvals.lock'):
        bind=a.binding()
        role=a.PROJECTS[key.partition('-')[0]]['lead'] if stage=='request' else a.COMPANY['commander']
        home=actor(role,bind)
        view=details(stage,key,drill,bind['ids'])
        check(view['role']==role,'审批环节与发起人不符')
        rows,*prior=load()
        old=[r for r in rows if r['key']==key and r['stage']==stage and r['drill']==drill]
        if old and old[-1]['scope']==view['scope']:
            r=old[-1]
            if r['state']=='创建中':return post(r,view,rows,prior)
            if r['state']!='需重新确认':
                print('沿用审批单',r['number'],r['state'])
                return
        check(not old or old[-1]['state'] not in ('创建中','待CEO确认','登记中'),'已有待核对的审批单，先同步原单')
        r=dict(id=a.digest([key,stage,drill,view['scope'],len(rows)]),stage=stage,key=key,drill=drill,
               role=role,paper=view['paper'],home=home,bot=bind['ids'][role],state='创建中',created=a.stamp(),
               card=a.digest([view['title'],view['description'],DONE]),scope=view['scope'],source=view['source'],public=view['public'])
        rows.append(r)
        prior=save(rows,prior)
        x=a.cli('bot','item','add','--title',view['title'],'--description',view['description'],
                '--done-means',DONE,'--status','in-progress')['item']
        r.update(number=x['number'],uid=x['uid'])
        prior=save(rows,prior)
        post(r,view,rows,prior)

def options(r):
    result=CHOICES[r['stage']].copy()
    if r['public']:result[0]='确认公开范围并'+result[0]
    return result

def answer(r,events):
    n=r['count']
    check(a.digest(events[:n])==r['prefix'] and events[n-1]['id']==r['ask'],'原生提问记录被替换')
    tail=events[n:]
    if not tail:return None
    # The bot may act for its owner. Only the actual event actor is a voter.
    comments=[e for e in tail if e['kind']=='commented' and e['actor'].get('kind')=='owner']
    check(len(comments)==1,'须有且仅有一条CEO回复，不能使用 Bot 评论、改状态或转述')
    e=comments[0]
    check(e['actor']=={'kind':'owner'} and e['at']>=events[n-1]['at'],'回复身份或时序不符')
    check(len(tail)>=2 and tail[0]==e and e['data'].get('answers')==events[n-2]['id']
          and tail[1]['actor']=={'kind':'owner'} and tail[1]['kind']=='status'
          and tail[1]['data']=={'from':'needs_you','to':'in_progress','cause':'answer'},
          '必须由本人回答这条原生问题，普通留言或手动改状态无效')
    text=e['data']['text'].strip()
    choices=options(r)
    i=choices.index(text) if text in choices else -1
    return dict(event=e['id'],at=datetime.fromtimestamp(e['at']/1000,a.TZ).isoformat(timespec='seconds'),
                index=i,choice=choices[i] if i>=0 else '未识别的回复',proof=a.digest(e))

def receipt_valid(data):
    rows=load()[0]
    r,=[q for q in rows if q['id']==data['approval']]
    check(not r['drill'] and r['stage']==data['stage'] and r['key']==data['key'] and
          r['state']=='已登记' and r['answer']['index']==0 and r['receipt']==a.digest(data),
          '缺少有效的本人审批记录')
    x,events=show(r)
    check(x['status']=='done' and answer(r,events)==r['answer'] and a.digest(events)==r['closed'],
          '审批 Item 记录或状态变化')
    return True

def held(key,stage,token):
    if not path().exists():return None
    for r in reversed(load()[0]):
        if r['key']!=key or r['stage']!=stage or r['drill']:continue
        if r.get('target')!=token or r['state']!='已登记':return None
        choice=r['answer']['index']
        if choice>0:
            return '成果待返工' if stage=='accept' else '计划待调整' if choice==1 else '计划已取消'
        return None

def request_proof(m):
    req=m['request']
    if req.get('technical'):
        import federation as fed
        p=a.PROJECTS[m['id'].partition('-')[0]]
        check(not pm.exercise(m) and not req.get('approval') and not m.get('request_history') and
              req['technical']==fed.request_digest(m,p,a.binding()['ids']),'技术摘要范围已变化')
        return
    r,=[x for x in load()[0] if x.get('number')==req.get('approval')]
    check(not r['drill'] and r['stage']=='request' and r['key']==m['id'] and r['state']=='已登记'
          and r['answer']['index']==0 and r['transfer']==a.digest([req['targets'],req['brief'],req['at']]),
          '移交申请与审批范围不一致')
    x,events=show(r)
    check(x['status']=='done' and answer(r,events)==r['answer'] and a.digest(events)==r['closed'],'移交审批单发生变化')

def conclude(r,bind):
    """Materialize the business transition only after confirming the dedicated card closed."""
    edits={}
    ans=r['answer']
    if r['state'] in ('需重新确认','已失效'):return edits
    if r['stage'] in INTAKE:return edits
    if not r['drill']:
        ids=bind['ids'];key=r['key'];stage=r['stage']
        if stage=='request':
            p=a.PROJECTS[key.partition('-')[0]]
            books=pm.indexes(ids)
            m=pm.find(books[p['code']][0],key)
            req=m['request']
            check(req['state']=='待CEO确认' and not pm.exercise(m),'申请不在待审批状态')
            req.update(state=['已移交','已退回','已拒绝'][ans['index']],reviewed=ans['at'],
                       public_review=r['public'] and ans['index']==0,approval=r['number'],decision=ans['choice'])
            r['transfer']=a.digest([req['targets'],req['brief'],req['at']])
            edits.update(pm.refresh(ids,books=books,changed={p['code']}))
        else:
            g=cross.collect(ids)[key]
            st=cross.state(g,ids)
            root=g['HQ'];s=cross.spec(root)['spec']
            token=st['contract_token' if stage=='contract' else 'final_token']
            check(token and a.digest([token,root['uid'],root['version'],root['number'],cross.spec(root)])==r['source'],
                  '审批原单或证据变化')
            r['target']=token
            if ans['index']!=0:
                r['state']='已登记'
                return edits
            data=dict(key=key,stage=stage,token=token,at=ans['at'],root=root['uid'],number=root['number'],
                      approval=r['id'],item=r['number'],event=ans['event'],scope=r['scope'],
                      spec_hash=a.digest(s),brief_hash={p:a.digest(cross.brief(s,p,root)) for p in cross.slots(s)})
            r['receipt']=a.digest(data)
            f=cross.receipt(key,stage)
            edits[f]=(storage.fingerprint(f),a.dump(data))
            audit=a.safe(a.runtime()/'audit'/(r['id']+'.json'))
            edits[audit]=(None,a.dump(data))
    r['state']='已登记'
    return edits

def sync(number):
    with a.lock(a.runtime()/'approvals.lock'):
        bind=a.binding()
        rows,*prior=load()
        hits=[r for r in rows if r.get('number')==number]
        check(len(hits)==1,'未登记的审批单')
        r=hits[0]
        check(actor(r['role'],bind)==r['home'] and bind['ids'][r['role']]==r['bot'],'原审批人或主聊天变化')
        x,events=show(r)
        if r.get('closed'):
            check(x['status']=='done' and a.digest(events)==r['closed'],'已登记的原单发生变动')
            print('已同步，无重复操作',number,r['state'])
            return
        check(r['state'] in ('待CEO确认','登记中'),'请先核对原始提问')
        ans=answer(r,events)
        if not ans:
            check(x['status']=='needs_you' and x['version']==r['version'],'无CEO选择，不批准')
            print('仍待本人选择',number)
            return
        if r['state']=='待CEO确认':
            check(x['status']=='in_progress' and not x.get('question') and x['version']>r['version'],
                  '原问题未作答或单据已变动')
            check(len(events)==r['count']+2,
                  '回复中夹有其他单据操作，不批准')
            r.update(answer=ans,state='登记中',reply=a.digest(events),reply_count=len(events))
            prior=save(rows,prior)
        check(ans==r['answer'] and a.digest(events[:r['reply_count']])==r['reply'],'回复发生变化')
        def current():
            try:return details(r['stage'],r['key'],r['drill'],bind['ids'])['scope']==r['scope']
            except Obsolete:return False
        result='已失效' if not current() else '需重新确认' if ans['index']<0 else '已登记'
        comment='CEO选择「'+ans['choice']+'」。'+('仅演练，无业务效力。' if r['drill'] else '仅限本环节。')
        if result!='已登记':comment='本次未授权，'+result+'。请按最新内容重新提问。'
        if x['status']!='done':
            check(x['status']=='in_progress' and len(events)==r['reply_count'],'关闭前单据已改变')
            a.cli('bot','item','set',number,'--expected-version',x['version'],'--status','done','--comment',comment)
            x,events=show(r)
        last=events[r['reply_count']:]
        check(x['status']=='done' and a.digest(events[:r['reply_count']])==r['reply'] and
              all(emitter(r,e) for e in last) and [e['kind'] for e in last]==['commented','status']
              and last[0]['data'].get('text')==comment and last[1]['data']['to']=='done','关闭回执不匹配')
        r.update(closed=a.digest(events),state=result)
        if not current():r['state']='已失效'
        edits=conclude(r,bind)
        save(rows,prior,edits)
        destination=page()
        if r['stage'] in INTAKE:
            import intake
            destination=intake.board()
        print(x['title'],'#'+str(number),ans['choice'],r['state'],destination)
        if (r['stage']=='contract' and r['state']=='已登记' and r['role']=='Commander' and
                not r['drill'] and not r['paper'] and ans['index']==0 and r.get('receipt')):
            return r['key']

def verify(bind):
    rows=load()[0]
    homes=a.read(a.runtime()/'managed/identities.json')
    for r in rows:
        check(r['home']==homes[r['role']]['home'] and r['bot']==bind['ids'][r['role']],'审批人变动')
        x,events=show(r)
        if r.get('closed'):
            check(x['status']=='done' and answer(r,events)==r['answer'] and a.digest(events)==r['closed'],'原生审批单变动')
        else:
            check(r['state']=='待CEO确认' and x['status']=='needs_you' and not answer(r,events),'审批单尚未完成同步')
        if r.get('receipt'):
            check(a.digest(a.read(a.runtime()/'audit'/(r['id']+'.json')))==r['receipt'],'审批凭据不符')
    print(len(rows),'张审批 Item 已核对，演练',sum(r['drill'] for r in rows))

def register(modes):
    sub=modes.add_parser('approvals',help='Orca Items 需要你').add_subparsers(dest='op',required=True)
    for op in ('ask','drill'):
        q=sub.add_parser(op)
        q.add_argument('stage',choices=[k for k in LABEL if k not in INTAKE])
        q.add_argument('key')
    sub.add_parser('sync').add_argument('number',type=int)

def command(args):
    if args.op=='sync' and any(r.get('number')==args.number and r['stage'] in INTAKE for r in load()[0]):
        import intake
        return intake.command(args)
    with pm.lock_project(),a.lock(a.runtime()/'cross.lock'):
        if args.op=='sync':
            key=sync(args.number)
            if not key:return
            import federation
            ids=a.binding()['ids']
            r=a.read(cross.receipt(key,'contract'))
            check(r['item']==args.number and r['key']==key,'同步来源变化，先核对原审批')
            root=a.cli('bot','item','show',r['number'])['item']
            spec=cross.spec(root)['spec']
            if federation.scope(spec):
                check(spec['key']==key and root['uid']==r['root'] and r['token']==federation.mandate(spec,root,ids),'任务在审批后变化，请核实')
                print('首次批准，按内部 D1 原协议开始计划双评。若中断请先查 status，按原单恢复。')
                return cross.run('dispatch',key)
            return
        offer(args.stage,args.key,args.op=='drill')

"""V4.5 project meeting records, one ledger and vault per registered project."""
from datetime import date,datetime,timedelta
from pathlib import Path
from contextlib import closing, contextmanager, ExitStack
import time
import sys,re,sqlite3
import api as a
from api import check
import registry,storage,meetings as hq
import dashboard as d

BASE=hq.BASE
TRACK='待执行决议'
CATEGORIES=('产品规划会议','技术架构会议','研发评审会议','项目复盘会议','运营与维护会议')
BOARD='全公司会议与决议总看板.md'
REQUESTS='跨项目协作申请.md'
EXERCISE='【会议演练】'
STATUS={'planned':'待执行','working':'执行中','in_progress':'执行中','waiting':'等待外部','needs_you':'待CEO','done':'已完成','canceled':'已取消'}

def vault(p):
    return a.safe(a.ROOT/p['vault']/BASE)
def ledger(p):
    return a.safe(a.runtime()/'managed'/'project-meetings'/(p['code']+'.json'))
def board_file():
    return a.safe(a.runtime()/'managed/meeting-board.json')
def request_file(mid):
    check(re.fullmatch('[A-Z][A-Z0-9]*-'+hq.MID,mid),'会议编号不合法')
    return a.safe(a.runtime()/'meetings'/(mid+'.request.json'))
def note(m):
    return m['data']['kind']+'/'+m['id']+'.md'
def plan_note(m):
    return TRACK+'/'+m['id']+'-执行计划.md'
def binding(p,bind,ref,side,groups):
    row,=[r for r in side if r['group']==p['group']]
    check(row['group_key'].startswith('local/'),'会议只支持本机群聊')
    gid=row['group_key'][6:]
    g=groups[gid]; lead=p['lead']; uid=bind['ids'][lead]
    member,=[x for x in g['members'] if x['botId']==uid]
    home=ref[lead]['home']; room=member['sessionId']
    check(g['id']==gid and g['name']==p['group'] and g['hostId']=='local' and not g.get('remoteMembers')
          and sorted(x['botId'] for x in g['members'])==sorted(bind['ids'][n] for n in p['members'])
          and g['replyMode']==dict(kind='bot',botId=uid) and home and room and home!=room,'项目群、成员或负责人不符')
    return dict(group=gid,name=p['group'],room=room,home=home,bot=uid,lead=lead,code=p['code'],vault=p['vault'])

def actor(p,identity,ids,role):
    check(identity['bot']==ids[p['lead']] and identity['lead']==p['lead'] and identity['code']==p['code']
          and identity['name']==p['group'] and identity['vault']==p['vault'],'项目身份发生变化')
    a.roster(ids,'' if role=='owner' else p['lead'])
    if role=='owner':return
    mine=[c for c in a.cli('bot','chats')['chats'] if c.get('self') and not c.get('closed')]
    check(len(mine)==1 and mine[0]['id']==identity[role] and mine[0]['home']==(role=='home')
          and (role!='room' or mine[0]['title']==p['group']),'请在本项目负责人'+('主聊天' if role=='home' else '所在的项目群')+'执行')

def validate(p,x):
    required=set('title kind mode summary decisions questions steps'.split())
    check(type(x)==dict and required<=x.keys()<=required|{'due'},'请按 project-meetings 技能填写纪要')
    check(x['kind'] in CATEGORIES and x['mode'] in ('production','exercise'),'会议类型或模式错误')
    hq.plain(x['title'],62);hq.plain(x['summary'],1100)
    for k in ['decisions','questions']:
        check(type(x[k])==list and len(x[k])<=20,'决议与待确认项需要数组')
        for s in x[k]:hq.plain(s)
    if x.get('due'):check(date.fromisoformat(x['due']).isoformat()==x['due'],'截止日使用 YYYY-MM-DD')
    check(type(x['steps'])==list and len(a.dump(x))<=9000,'请精简会议结果')
    for step in x['steps']:
        check(type(step)==dict and set(step)=={'stage','task','acceptance'},'步骤需要 stage、task 和 acceptance')
        hq.plain(step['task']);hq.plain(step['acceptance'],240)
    stages=[z['stage'] for z in x['steps']]
    if stages:
        if p['stages']:registry.check_plan(p,stages)
        else:check(stages==['LEAD'],'仅负责人项目只允许 LEAD')
    return [dict(**z,person=p['stages'].get(z['stage'],p['lead']),needs=p['depends_on'].get(z['stage'],[])) for z in x['steps']]

def archive(p,book,x,source):
    route=validate(p,x)
    for m in book['entries'].values():
        if m['source']['id']==source['id']:
            check(m['data']==x,'同一归档请求内容已变化，请核对原纪要')
            return m
    prefix=p['code']+'-MEETING-'+datetime.fromisoformat(source['at']).astimezone(a.TZ).strftime('%Y%m%d')+'-'
    num=1+max([int(k.split('-')[-1]) for k in book['entries'] if k.startswith(prefix)] or [0])
    mid=prefix+f'{num:03d}'
    m=dict(id=mid,data=x,source=source,routes=route)
    book['entries'][mid]=m
    return m

def find(book,key):
    if key=='latest':
        vals=[m for m in book['entries'].values() if not exercise(m)]
        check(vals,'暂无正式会议，演练请用完整编号')
        return max(vals,key=lambda m:(m['source']['at'],int(m['id'].split('-')[-1])))
    check(key in book['entries'],'会议不属于本项目或编号不存在')
    return book['entries'][key]
def exercise(m):return m['data']['mode']=='exercise'
def plan(p,m):
    data=m['data']
    check(data['decisions'] and m['routes'],'须有明确决议、分工和验收标准才生成计划')
    check(m['routes']==validate(p,data),'阶段或执行人已变化，请重新核对范围')
    m['planned']=True
def lines(m):
    return [f"{i}. {z['stage']} · {z['person']} · 前置验收 "+('、'.join(z['needs']) or '无')+
            '\n   - 交付 '+z['task']+'\n   - 验收 '+z['acceptance'] for i,z in enumerate(m['routes'],1)]
def status(m):
    if m.get('item'):
        r=m['item']
        return f"Orca Item #{r['number']} · {STATUS[r['status']]} · v{r['version']}"
    return '计划待关联' if m.get('planned') else '已归档，待计划' if m['data']['decisions'] else '仅记录'
def req_state(m):
    r=m.get('request')
    if not r:return '无'
    return ('#'+str(r['approval'])+' · ' if r.get('approval') else '')+'、'.join(r['targets'])+' · '+r['state']+(' · '+r['hq'] if r.get('hq') else '')

def render(p,b):
    pages={}; history=[]; track=[]; requests=[]
    def put(rel,parts):
        pages[rel]='\n\n'.join(parts)+'\n'
    back='[[会议总览]] · [[决议跟踪]] · [[项目首页]]'
    for mid,m in sorted(b['entries'].items(),reverse=True):
        check(re.fullmatch(p['code']+'-'+hq.MID,mid) and mid==m['id'] and m['data']['kind'] in CATEGORIES,'会议归属变化')
        x=m['data']; kind='演练' if exercise(m) else '正式'
        title='[['+mid+'|'+x['title']+']]'
        stamp=f"{mid} · {kind} · {p['lead']} · {m['source']['at']}"
        history.append(f"- {mid} · {kind} · {title} · {status(m)}")
        link='[['+mid+'-执行计划]]' if m.get('planned') else '未生成执行计划'
        info='截止日 '+(x.get('due') or '未设定')+' · '+status(m)
        req='跨项目协作申请 · '+req_state(m)
        if m.get('request'):
            requests.append('- '+title+' · '+kind+' · '+req_state(m))
            req+='\n\n拟移交摘要 · '+m['request']['brief']
        put(note(m),['# '+x['title'],stamp,p['group']+' · 来源消息 '+m['source']['id'],
            '## 讨论摘要',x['summary'],'## 决议',hq.bullets(x['decisions']),'## 待确认',hq.bullets(x['questions']),
            '## 分工及验收','\n'.join(lines(m)) or '未确定执行阶段',link+' · '+info,req,back])
        if m.get('planned'):
            track.append(f"- {link} · {kind} · {info}")
            put(plan_note(m),['# '+x['title']+' · 执行计划',stamp,'来源 '+title,info,'## 交付顺序',
                '\n'.join(lines(m)),'## 待确认',hq.bullets(x['questions']),req,
                '仅为演练，不派发业务任务。' if exercise(m) else '正式执行须由CEO确认。按前置条件逐项验收，进展以 Orca Items 为准。',back])
    put('会议总览.md',['# '+p['name']+' · 会议总览','[[项目首页]] · [[会议操作说明]] · [[决议跟踪]] · [[项目协作申请]]',
        ' · '.join('[['+k+'索引]]' for k in CATEGORIES),'## 会议记录','\n'.join(history) or '尚无会议记录。'])
    put(TRACK+'/决议跟踪.md',['# '+p['name']+' · 决议跟踪',back,'状态取自最近一次核对的 Orca Item 版本。','\n'.join(track) or '暂无计划。'])
    put(TRACK+'/项目协作申请.md',['# 项目协作申请',back,'申请不会触发派单。正式申请在 Orca Items 的「需要你」审批。只在CEO同意后移交摘要。','\n'.join(requests) or '暂无申请。'])
    for k in CATEGORIES:
        refs=['- [['+mid+']] · '+m['data']['title'] for mid,m in sorted(b['entries'].items(),reverse=True) if m['data']['kind']==k]
        put(k+'/'+k+'索引.md',['# '+k,back,'\n'.join(refs) or '尚无记录。'])
    return pages

def protected(directory,doc,book,expected,pages):
    check(set(book['files'])<=set(pages),'禁止移除已登记会议文件')
    edits={}
    for rel,body in pages.items():
        f=a.safe(directory/rel)
        check(f.is_relative_to(directory) and storage.fingerprint(f)==book['files'].get(rel),'受管文件已修改或同名文件未登记 '+rel)
        edits[f]=(book['files'].get(rel),body)
    saved={**book,'files':{k:a.digest(t.encode()) for k,t in pages.items()}}
    edits[doc]=(expected,a.dump(saved))
    return edits

def files(p,b,sha):return protected(vault(p),ledger(p),b,sha,render(p,b))
def load(p):
    raw=ledger(p).read_bytes();book=registry.parse(raw.decode('utf-8'))
    check(book['schema']=='4.4' and book['identity']['code']==p['code'],'会议登记版本或归属错误')
    docs=render(p,book)
    check(book['files']=={k:a.digest(t.encode()) for k,t in docs.items()},'项目会议记录与受管文件不一致')
    for rel,h in book['files'].items():
        check(storage.fingerprint(vault(p)/rel)==h,'会议文件已手工修改，请核对 '+rel)
    return book,a.digest(raw)

def seed(p,ident):
    check(not ledger(p).exists() and not vault(p).exists(),'项目已有会议目录或登记，禁止覆盖')
    b=dict(schema='4.4',identity=ident,entries={},files={})
    edits=files(p,b,None)
    edits[vault(p)/'会议操作说明.md']=(None,(a.BASE/'templates/meeting-guide.md').read_text().replace('{code}',p['code']).replace('{lead}',p['lead']))
    return b,edits

def as_skill(p):
    return (a.BASE/'templates/project-meetings.md').read_text().replace('{code}',p['code']).replace('{lead}',p['lead']).replace('{entry}',str(a.ROOT/'orca-v4/v4.py'))
def routing(p):
    return '\n## 项目会议\n\n在「'+p['group']+'」接到CEO归档指示或在主聊天接到会议、计划、协作申请时，先读 skills/project-meetings/SKILL.md。仅处理 '+p['code']+'，本群归档、主聊天制订计划和关联主单。CEO在本群明确安排推进时按 V5.0 授权规则接续，未明确授权不派发，跨项目申请须移交 Commander。演练严禁执行实际业务。\n'

def business_title(m):
    if exercise(m):return EXERCISE+m['id']+' · 项目会议与计划核验'
    if m['routes'][0]['stage']=='LEAD':return '【负责人决议】'+m['id']+' · '+m['data']['title']
    return '['+m['id']+'] '+m['data']['title']
def brief(p,m):
    stem=('内部演练，无业务派发。' if exercise(m) else 'CEO确认执行范围后才能安排项目成员。')+'\n'
    if m.get('mandate'):stem='V5.0 已授权本项目内部范围，按原决议独立验证，变更方向需另报。\n'
    return stem+'来源 '+m['id']+' · '+p['vault']+'/'+BASE+'/'+plan_note(m)+'\n'+'\n'.join(lines(m))
def framed(m):
    return not exercise(m) and m['routes'][0]['stage']!='LEAD'
def body(p,m):
    desc=brief(p,m)
    if framed(m):
        desc=p['code']+'FLOW '+a.dump(dict(plan=[s['stage'] for s in m['routes']],accepted={}))+'\n'+desc
    return desc
def inspect_row(p,m,ids,r):
    check(r['owner']['botId']==ids[p['lead']] and r['title']==business_title(m) and r.get('uid')
          and type(r['number'])==int and type(r['version'])==int and not (r.get('madeBy') or {}).get('botId'),'Item 身份或标题不符')
    desc=r['description']
    if framed(m):
        head,_,desc=desc.partition('\n')
        tag=p['code']+'FLOW '
        check(head.startswith(tag),'项目单格式错误')
        flow=registry.parse(head[len(tag):])
        check(flow['plan']==[s['stage'] for s in m['routes']] and type(flow['accepted'])==dict,'原计划阶段已变化')
    check(desc==brief(p,m),'Item 与本地会议计划内容不一致')
    st=r['status'].replace('-','_')
    check(st in STATUS,'未知 Item 状态')
    out=dict(uid=r['uid'],number=r['number'],version=r['version'],status=st)
    if m.get('item'):
        check(all(m['item'][k]==out[k] for k in ('uid','number')) and out['version']>=m['item']['version'],'原单绑定或版本变化')
    return out

def checked(p,m,ids):
    r=hq.show(m['item']['number'])
    rec=inspect_row(p,m,ids,r)
    proof=a.read(request_file(m['id']))
    check(all(proof[k]==rec[k] for k in ('uid','number')),'关联回执变化')
    return rec

def link(p,m,ids):
    plan(p,m)
    check(not m['data']['questions'],'未决问题需先明确并重新归档')
    if m.get('item'):
        m['item']=checked(p,m,ids)
        return
    mid=m['id']; f=request_file(mid)
    rows=[r for member in p['members'] for r in a.items(member,ids) if
          r['title'].startswith(('['+mid+']','['+mid+'/',EXERCISE+mid+' ','【负责人决议】'+mid+' '))]
    check(len(rows)<=1,'出现重复主单或孤立子单')
    if rows:
        check(f.exists() and rows[0]['title']==business_title(m),'已存在同名未登记的主单，请先核对')
        r=rows[0]
    else:
        check(not f.exists(),'创建回执待确认，请核对原单，禁止重复发送')
        a.atomic(f,a.dump(dict(meeting=mid,at=a.stamp())))
        r=a.cli('bot','item','add','--status','in-progress' if exercise(m) else 'planned',
            '--title',business_title(m),'--description',body(p,m),'--done-means',
            '回读纪要、计划与唯一验证单，不执行真实业务。' if exercise(m) else '按会议计划逐阶段核对实际版本和验收证据。')['item']
    rec=inspect_row(p,m,ids,hq.show(r['number']))
    check(rec['uid']==r['uid'],'创建回执与原单不符')
    prior=a.read(f)
    if prior.get('uid'):check(all(prior[k]==rec[k] for k in ('uid','number')),'请求凭证与单号不符')
    else:
        check(prior.get('meeting')==mid,'请求记录异常')
        a.atomic(f,a.dump(dict(meeting=mid,uid=rec['uid'],number=rec['number'])))
    m['item']=rec

def complete(p,m,ids):
    rec=checked(p,m,ids)
    if exercise(m) and rec['status']!='done':
        row=hq.show(rec['number'])
        check(inspect_row(p,m,ids,row)==rec and rec['status'] in ('in_progress','working') and not a.owner_wait(row),'演练单状态变化')
        a.cli('bot','item','set',rec['number'],'--status','done','--expected-version',rec['version'],
            '--comment','已核对本项目的群聊纪要、主聊天计划和唯一演练单。未派发、未批准业务。')
        rec=checked(p,m,ids)
        check(rec['status']=='done','验证单未确认完成')
    m['item']=rec
    print('已从 Orca 回读',business_title(m),status(m))

def propose(p,m,targets,brief):
    check(type(targets)==list and targets and len(set(targets))==len(targets) and p['code'] not in targets
          and all(t in a.PROJECTS for t in targets),'跨项目目标无效')
    check(all(a.PROJECTS[t]['cross_plan'] for t in [p['code'],*targets]),'参与项目缺少协作阶段')
    hq.plain(brief,380)
    if m.get('request') and m['request']['state']=='已退回':
        check(m['request']['targets']!=sorted(targets) or m['request']['brief']!=brief,'请修订后重新提交')
        m.setdefault('request_history',[]).append(m.pop('request'))
    if m.get('request'):
        check(m['request']['targets']==sorted(targets) and m['request']['brief']==brief,'同一会议已有其他申请')
        return
    m['request']=dict(targets=sorted(targets),brief=brief,state='演练已核验' if exercise(m) else '待CEO确认',at=a.stamp())
    import federation as fed
    if not exercise(m) and fed.preflight(p,targets,brief) and not m.get('request_history'):
        r=m['request']
        r.update(state='已移交',technical=fed.request_digest(m,p,a.binding()['ids']),decision='内部最小技术摘要，待本人核准计划')

@contextmanager
def lock_project():
    # Several leads may receive permission in the same second. Never replay an Item write.
    until=time.monotonic()+75
    while True:
        with ExitStack() as stack:
            try:
                stack.enter_context(a.lock(a.runtime()/'register.lock'))
                stack.enter_context(a.lock(a.runtime()/'meetings.lock'))
            except ValueError as err:
                if '另一进程' not in str(err) or time.monotonic()>=until:raise
            else:
                yield
                return
        time.sleep(.25)

def project(args):
    p=a.PROJECTS[args.code]
    with lock_project():
        bind=a.binding(); ids=bind['ids'];b,sha=load(p);op=args.op
        owner=op in ('list','read','plan') and not any(x.get('self') for x in a.cli('bot','list')['bots'])
        actor(p,b['identity'],ids,'owner' if owner else 'room' if op=='archive' else 'home')
        if op=='list':print((vault(p)/'会议总览.md').read_text());return
        if op=='archive':
            m=archive(p,b,registry.parse(args.data),hq.latest_source(b['identity']))
        else:
            check(args.key!='latest' or op in ('plan','read'),'写入关联必须指明会议编号')
            m=find(b,args.key)
            if op=='read':
                print((vault(p)/note(m)).read_text())
                if m.get('planned'):print((vault(p)/plan_note(m)).read_text())
                if m.get('item'):print('Orca 实时核对',checked(p,m,ids)['status'])
                return
            if op in ('plan','link'):plan(p,m)
            if op=='request' or (op=='link' and (args.to or args.brief)):
                check(args.to and args.brief,'请指定目标与脱敏的移交摘要')
                propose(p,m,args.to,args.brief)
            if op=='link':
                storage.commit(files(p,b,sha))
                b,sha=load(p);m=find(b,args.key)
                actor(p,b['identity'],ids,'home')
                with a.lock(a.ROOT/'bots'/bind['folders'][p['lead']]/'.v4-dispatch.lock'):
                    link(p,m,ids)
                    storage.commit(files(p,b,sha))
                    b,sha=load(p);m=find(b,args.key)
                    complete(p,m,ids)
        storage.commit(files(p,b,sha))
        check(find(load(p)[0],m['id'])==m,'回读不符')
        print(m['id'],vault(p)/note(m))
        if op in ('plan','link'):print((vault(p)/note(m)).read_text())
        if m.get('planned'):
            print(vault(p)/plan_note(m))
            print((vault(p)/plan_note(m)).read_text())
        if m.get('request'):
            print(req_state(m))
            if (op=='request' or (op=='link' and args.to)) and m['request']['state']=='待CEO确认':
                import approvals
                approvals.offer('request',m['id'])

def indexes(ids,fresh=None):
    out={}
    for code,p in a.PROJECTS.items():
        out[code]=(fresh[code],None) if fresh and code in fresh else load(p)
    return out

def board_data(books,ids,now):
    top=[];open_rows=[];requests=[];tests=[];inbox=[]
    start=now.date()-timedelta(days=now.weekday())
    totals=[0,0,0,0,0,0,0]
    for code,b in [('HQ',hq.load()[0]),*((c,x[0]) for c,x in books.items())]:
        p=a.PROJECTS.get(code)
        name=p['name'] if p else '公司总部'
        lead=p['lead'] if p else a.COMPANY['commander']
        dest=Path(p['vault']).name if p else a.COMPANY['hq']
        base='['+name+']('+d.obs(dest,BASE+'/会议总览')+')'
        formal=[];counts=[0]*len(totals)
        for mid,m in sorted(b['entries'].items(),reverse=True):
            rec=m.get('item');r=m.get('request');x=m['data']
            if exercise(m):
                tests.append([name,mid,'#'+str(rec['number']) if rec else '—', '已关联' if rec else '计划已生成' if m.get('planned') or m.get('plan') else '已归档',req_state(m)])
                continue
            formal.append(mid)
            counts[0]+=int(datetime.fromisoformat(m['source']['at']).date()>=start)
            phase='仅记录'
            if rec:
                if p:st=rec['status']
                else:
                    row=hq.show(rec['number'])
                    check(hq.target(m,ids,row)==rec,'总部关联变动')
                    st=row['status'].replace('-','_')
                phase=STATUS[st]
                if st=='done':counts[4]+=1
                elif st=='planned':counts[2]+=1
                elif st!='canceled':counts[3]+=1
            elif m.get('planned') or m.get('plan'):
                phase='待关联';counts[2]+=1
            elif x['decisions']:
                phase='待计划';counts[1]+=1
            due=x.get('due') or '—'
            if due!='—' and date.fromisoformat(due)<now.date() and phase not in ('已完成','已取消','仅记录'):
                phase+=' · 逾期';counts[5]+=1
            if r:
                requests.append([mid,lead,'、'.join(r['targets']),r['state'],r.get('hq','—')])
                if r['state'] in ('已移交','已接续'):
                    inbox.append([mid,'、'.join(r['targets']),r['brief'],r.get('hq','—')])
            pending=bool(x['questions'] or phase.startswith('待CEO') or (r and r['state']=='待CEO确认') or
                         (not p and rec and not (a.runtime()/'decisions'/(rec['key']+'-contract.json')).exists() and st not in ('done','canceled')))
            counts[6]+=int(pending)
            if pending or phase not in ('已完成','已取消','仅记录'):
                ref='['+mid+']('+d.obs(dest,BASE+'/'+note(m)[:-3])+')'
                open_rows.append([ref,lead,phase,due,'#'+str(rec['number']) if rec else '—','需确认' if pending else '—'])
        top.append([base,lead,formal[0] if formal else '—',*counts])
        totals=[i+j for i,j in zip(totals,counts)]
    top.append(['总计','—','—',*totals])
    stamp=now.strftime('北京时间 %Y-%m-%d %H:%M')
    body=['# 全公司会议与决议总看板',stamp+' · [[CEO经营总看板]] · [[会议总览]] · [[跨项目协作申请]] · [[跨项目审批记录]]',
        '本周从周一开始。按正式会议统计，一场会议对应一份计划。执行中含等待和待CEO处理。逾期只计明确截止日，待确认与其他列可重叠。演练另列。',
        d.table(['项目','负责人','最近正式会议','本周','待计划','待关联或启动','执行中','完成','逾期','需确认'],top),
        '## 未结决议',d.table(['会议','负责人','状态','截止日','Item','需确认'],open_rows,'暂无待跟进的正式决议。'),
        '## 协作申请进度',d.table(['会议','申请人','目标','状态','总部会议'],requests,'暂无正式跨项目申请。'),
        '## 演练记录',d.table(['范围','会议','验证单','关联','协作模拟'],tests,'暂无演练。')]
    req=['# 跨项目协作申请',stamp+' · [[全公司会议与决议总看板]]',
        '仅显示已经CEO确认移交的摘要。接续须核对总部正式会议，不自动建单、派发、批准或通知其他项目。',
        d.table(['来源会议','协作目标','获准移交的摘要','总部会议'],inbox,'暂无获准移交的协作申请。')]
    return {BOARD:'\n\n'.join(body)+'\n',REQUESTS:'\n\n'.join(req)+'\n'}

def refresh(ids,fresh=None,initial=False,books=None,changed=None):
    books=indexes(ids,fresh) if books is None else books
    edits={};changed=set(changed or [])
    for code,(b,sha) in books.items():
        p=a.PROJECTS[code]
        for m in b['entries'].values():
            if not m.get('item'):continue
            real=checked(p,m,ids)
            if real!=m['item']:
                m['item']=real;changed.add(code)
        if code in changed:edits.update(files(p,b,sha))
    doc=board_file()
    if initial:
        check(not doc.exists(),'已有总部会议看板登记')
        book={'files':{}};prior=None
    else:
        raw=doc.read_bytes();book=registry.parse(raw.decode());prior=a.digest(raw)
    edits.update(protected(hq.folder(),doc,book,prior,board_data(books,ids,a.now())))
    return edits

def attach(p,m,meeting,book):
    r=m['request']
    check(not exercise(m) and r['state'] in ('已移交','已接续') and r.get('hq',meeting)==meeting,'未经移交或已关联其他会议')
    check(meeting!='latest','请指明总部正式会议编号')
    import approvals
    approvals.request_proof(m)
    target=hq.find(book,meeting)
    check(not exercise(target) and set(target['data']['actions'])=={p['code'],*r['targets']},'总部会议模式或参与方不符')
    r.update(state='已接续',hq=meeting)

def company(args):
    with a.lock(a.runtime()/'register.lock'),a.lock(a.runtime()/'sync.lock'),a.lock(a.runtime()/'meetings.lock'):
        ids=a.binding()['ids'];op=args.op
        bot=any(x.get('self') for x in a.cli('bot','list')['bots'])
        if bot:
            hq.identity(a.binding(),hq.load()[0],'home')
        else:a.roster(ids,'')
        books=indexes(ids)
        changed=set()
        if op=='attach':
            code=args.key.partition('-')[0];p=a.PROJECTS[code]
            m=find(books[code][0],args.key)
            check('request' in m,'该会议没有协作申请')
            attach(p,m,args.hq,hq.load()[0])
            changed.add(code)
        storage.commit(refresh(ids,books=books,changed=changed))
        print((hq.folder()/(REQUESTS if op=='inbox' else BOARD)).read_text())

def verify(bind,ref,side,groups):
    board=a.read(board_file())
    check(set(board['files'])=={BOARD,REQUESTS},'总部看板缺页')
    for name,sha in board['files'].items():check(storage.fingerprint(hq.folder()/name)==sha,'总部会议看板被修改')
    seen=set();sources=set();total=0
    for p in a.PROJECTS.values():
        book,_=load(p)
        check(book['identity']==binding(p,bind,ref,side,groups),'项目群或会话身份变化')
        check((vault(p)/'会议操作说明.md').is_file(),'缺少项目会议说明')
        for m in book['entries'].values():
            src=m['source'];total+=1
            check(src['id'] not in sources,'多个会议引用同一归档请求')
            sources.add(src['id'])
            db=Path.home()/'Library/Application Support/Orca/orchestration.db'
            with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
                row=c.execute("""SELECT json_extract(record,'$.createdAt'),json_extract(record,'$.author.kind')
                 FROM bot_group_messages WHERE group_id=? AND id=?""",(book['identity']['group'],src['id'])).fetchone()
            check(row and row[1]=='owner' and datetime.fromtimestamp(row[0]/1000,a.TZ).isoformat(timespec='seconds')==src['at'],'会议来源变化')
            if m.get('item'):
                current=checked(p,m,bind['ids'])
                check(current['uid'] not in seen and (not exercise(m) or current['status']=='done'),'重复关联或演练未完成')
                seen.add(current['uid'])
    print(len(a.PROJECTS),'个独立项目会议库，',total,'份纪要，核对',len(seen),'张项目 Item。')

def register(modes):
    cmd=modes.add_parser('project-meeting',help='独立项目会议')
    cmd.add_argument('code',choices=list(a.PROJECTS))
    sub=cmd.add_subparsers(dest='op',required=True)
    sub.add_parser('archive').add_argument('--data',required=True)
    sub.add_parser('list')
    for op in ('read','plan','link','request'):
        q=sub.add_parser(op)
        if op in ('read','plan'):q.add_argument('key',nargs='?',default='latest')
        else:
            q.add_argument('key')
            q.add_argument('--to',action='append',required=op=='request')
            q.add_argument('--brief',required=op=='request')
    sub=modes.add_parser('cooperation',help='跨项目申请与汇总').add_subparsers(dest='op',required=True)
    sub.add_parser('refresh');sub.add_parser('inbox')
    q=sub.add_parser('attach');q.add_argument('key');q.add_argument('hq')

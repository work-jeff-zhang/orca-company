"""Bounded meeting archive for the registered HQ room and Commander's Home Chat."""
from pathlib import Path
from datetime import datetime
from contextlib import closing
import json, re, sqlite3
import api as a
import cross, storage, registry
from api import check

BASE='10-会议管理'
KINDS=('公司经营会议','跨项目技术会议','产品规划会议')
PLANS='待执行决议'
MID=r'MEETING-[0-9]{8}-[0-9]{3,6}'
OWNER='Commander'

def folder():
    return a.safe(a.ROOT/a.COMPANY['hq']/BASE)
def ledger():
    return a.safe(a.runtime()/'managed/meetings.json')
def marker(mid):
    check(re.fullmatch(MID,mid),'会议编号不合法')
    return a.safe(a.runtime()/'meetings'/(mid+'.request.json'))

def binding(bind,groups):
    sidebar=a.read(a.runtime()/'managed/sidebar.json')
    row,=[r for r in sidebar if r['group']==a.COMPANY['group']]
    check(row['group_key'].startswith('local/'),'会议仅支持本机公司群')
    gid=row['group_key'][6:]
    g=groups[gid]
    uid=bind['ids'][OWNER]
    m,=[m for m in g['members'] if m['botId']==uid]
    home=a.read(a.runtime()/'managed/identities.json')[OWNER]['home']
    check(g['id']==gid and g['hostId']=='local' and not g.get('remoteMembers') and g['name']==a.COMPANY['group']
          and g['replyMode']==dict(kind='bot',botId=uid) and m['sessionId'] and m['sessionId']!=home
          and sorted(x['botId'] for x in g['members'])==sorted(bind['ids'][n] for n in row['members']),'会议群或默认回复人变化')
    return dict(group=gid,room=m['sessionId'],name=g['name'],bot=uid,home=home)

def identity(bind,book,role):
    a.roster(bind['ids'],OWNER if role!='owner' else '')
    ident=book['identity']
    check(ident['bot']==bind['ids'][OWNER] and ident['name']==a.COMPANY['group'],'会议身份不符')
    if role=='owner':return
    rows=a.cli('bot','chats')['chats']
    me=[r for r in rows if r.get('self') and not r.get('closed')]
    check(len(me)==1 and me[0]['id']==ident[role] and me[0]['home']==(role=='home'),'请在登记过的 Commander '+('主聊天' if role=='home' else '公司经营管理群')+'操作')
    if role=='room':check(me[0]['title']==ident['name'],'群聊名称变化')

def latest_source(ident):
    # The CLI only returns a truncated last exchange. Project the latest owner
    # message identifier and time for this group. Never copy a conversation body.
    db=Path.home()/'Library/Application Support/Orca/orchestration.db'
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
        row=c.execute("""SELECT id,json_extract(record,'$.createdAt'),json_extract(record,'$.author.kind'),
            instr(json_extract(record,'$.text'),'归档'),json_extract(record,'$.groupId')
            FROM bot_group_messages WHERE group_id=? ORDER BY sequence DESC LIMIT 1""",(ident['group'],)).fetchone()
    check(row and row[2]=='owner' and row[3] and row[4]==ident['group'] and re.fullmatch('[0-9a-f-]{36}',row[0]),'未找到当前群的CEO归档请求，避免串会。请在群里明确说归档。')
    at=datetime.fromtimestamp(row[1]/1000,a.TZ)
    check(-60<=(a.now()-at).total_seconds()<=3600,'归档请求已过期，请在公司群重新确认')
    return dict(id=row[0],at=at.isoformat(timespec='seconds'))

def plain(s,limit=550):
    check(type(s)==str and 0<len(s)<=limit and s.strip()==s and s.isprintable() and
          not any(t in s for t in ['[[',']]','![' ,'](','<','>','|','\x60','待填写']),'请使用单行简短纯文本，勿含嵌入、表格或代码')
    return s

def payload(x):
    check(type(x)==dict and set(x)==set('title kind mode summary decisions questions actions contract acceptance'.split()),'纪要字段不完整，请按 hq-meetings 格式')
    check(x['kind'] in KINDS and x['mode'] in ('exercise','production'),'会议类型或模式错误')
    plain(x['title'],65);plain(x['summary'],1100)
    for k in ['decisions','questions']:
        check(type(x[k])==list and len(x[k])<=25,'请使用决议和问题数组')
        for line in x[k]:plain(line)
    tasks=x['actions']
    check(type(tasks)==dict and set(tasks)<=set(a.PROJECTS),'行动项目须为已登记代码')
    for val in tasks.values():plain(val)
    for k in ('contract','acceptance'):
        if x[k]!='':plain(x[k])
    check(len(a.dump(x))<10000,'纪要过长，请分议题归档')
    return x

def routes(x):
    return {code:dict(name=p['name'],lead=p['lead'],visibility=p['visibility'],
        steps=[[s,p['stages'][s],p['depends_on'].get(s,[])] for s in p['cross_plan']])
        for code,p in a.PROJECTS.items() if code in x['actions']}

def spec(m):
    x=m['data']
    check(len(x['actions'])>=2 and x['decisions'] and x['contract'] and x['acceptance'],'跨项目计划需要明确的决议、至少两个项目、共同约定及验收标准')
    check(routes(x)==m['routes'],'登记的团队或交付阶段已经变化，须复核后重新归档')
    return cross.validate(dict(key='CROSS-'+m['id'][8:],title=x['title'],mode=x['mode'],
         contract_version='v1',contract=x['contract'],acceptance=x['acceptance'],**x['actions']))

def bullets(lines):
    return '\n'.join('- '+t for t in lines) or '无'
def note_path(m):
    return m['data']['kind']+'/'+m['id']+'.md'
def plan_path(m):
    return PLANS+'/'+m['id']+'-执行计划.md'
def item_text(m):
    i=m.get('item')
    if not i:return '尚未关联 Orca Item'
    kind='验证单 · 已核对归档及计划，未派单' if m['data']['mode']=='exercise' else '总部总单 · 进度和审批以 Orca Items 为准'
    return f"Orca Item #{i['number']} · {kind} · {i['key']}"

def render(book):
    docs={}
    recent=[]; backlog=[]
    def put(path,lines):docs[path]='\n\n'.join(lines)+'\n'
    for mid,m in sorted(book['entries'].items(),reverse=True):
        check(re.fullmatch(MID,mid) and mid==m['id'],'会议索引异常')
        x=m['data']; mode='演练' if x['mode']=='exercise' else '正式'
        src=m['source']; name=f"[[{mid}|{x['title']}]]"
        planned=m.get('plan')
        status=item_text(m) if m.get('item') else ('计划已生成，待确认关联' if planned else '已归档')
        recent.append(f"- {mid} · {mode} · {name} · {status}")
        planlink=f"[[{mid}-执行计划]]" if planned else '未生成跨项目计划'
        actions=[f"{p['name']}（{p['lead']}） · {x['actions'][code]}" for code,p in sorted(m['routes'].items())]
        put(note_path(m),['# '+x['title'],f"{mid} · {mode} · {x['kind']} · Commander",
            f"{book['identity']['name']} · 归档请求时间 {src['at']} · 北京时间\n\n来源消息 "+src['id']+' · 本页为讨论摘要',
            '## 讨论摘要',x['summary'],'## 已达成的决议',bullets(x['decisions']),'## 待确认',bullets(x['questions']),
            '## 项目分工',bullets(actions),'## 共同约定',x['contract'] or '未确定','## 验收标准',x['acceptance'] or '未确定',
            '## 后续跟踪',planlink+' · '+item_text(m),'会议纪要不授予派单、发布或支出权限。','[[会议总览]]'])
        if not planned:continue
        lines=['# '+x['title']+' · 执行计划',mode+' · 来源 [['+mid+']] · '+planned['key'],
               item_text(m),'## 共同约定',x['contract'],'## 项目交付顺序']
        for code,p in sorted(m['routes'].items()):
            steps=[f"{i}. {stage} · {member} · 前置验收 "+('、'.join(deps) or '无')
                   for i,(stage,member,deps) in enumerate(p['steps'],1)]
            lines.extend(['### '+p['name']+' · '+p['lead'],x['actions'][code],'\n'.join(steps)])
        lines+=['## 待确认',bullets(x['questions']),'## 联合验收',x['acceptance'],
                '演练仅核对会议与计划关联。没有业务总单、派单或验收授权。' if mode=='演练' else
                'CEO确认协议后才可派单。各负责人分阶段验收，汇总版本和联测证据，最后由CEO独立验收。','[[会议总览]]']
        put(plan_path(m),lines)
        backlog.append('- '+planlink+' · '+mode+' · '+status)
    put('会议总览.md',['# 会议总览','[[CEO经营总看板]] · [[决议跟踪]] · [[会议操作说明]]',
        '在公司经营管理群请 Commander 归档。在主聊天引用会议编号或最近一次正式会议。演练不参与默认检索。',
        ' · '.join('[['+kind+'索引]]' for kind in KINDS),'## 会议记录','\n'.join(recent) or '还没有会议纪要。'])
    put(PLANS+'/决议跟踪.md',['# 决议跟踪','[[会议总览]] · 本页仅记录关联，任务状态请查 Orca Items。',
        '\n'.join(backlog) or '还没有执行计划。'])
    for kind in KINDS:
        pages=[f"- [[{k}]] · "+m['data']['title'] for k,m in sorted(book['entries'].items(),reverse=True) if m['data']['kind']==kind]
        put(kind+'/'+kind+'索引.md',['# '+kind,'[[会议总览]]','\n'.join(pages) or '尚无记录。'])
    return docs

def files(book,expected):
    docs=render(book)
    check(set(book['files'])<=set(docs),'不得移除历史会议')
    changes={}
    for path,body in docs.items():
        f=a.safe(folder()/path)
        check(f.is_relative_to(folder()) and storage.fingerprint(f)==book['files'].get(path),'已有未登记文件或内容被修改 '+path)
        changes[f]=(book['files'].get(path),body)
    data={**book,'files':{k:a.digest(t.encode()) for k,t in docs.items()}}
    changes[ledger()]=(expected,a.dump(data))
    return changes

def init(identity):
    check(not ledger().exists() and not folder().exists(),'已有会议目录或登记，请先核对')
    return files(dict(schema='4.3',identity=identity,entries={},files={}),None)

def load():
    doc=ledger()
    raw=doc.read_bytes()
    book=registry.parse(raw.decode())
    check(book['schema']=='4.3','会议版本异常')
    docs=render(book)
    check(book['files']=={k:a.digest(t.encode()) for k,t in docs.items()},'会议索引和内容不一致')
    for rel,sha in book['files'].items():
        check(storage.fingerprint(folder()/rel)==sha,'受管会议文件有更改，已停止 '+rel)
    return book,a.digest(raw)

def archive(book,x,source):
    payload(x)
    for m in book['entries'].values():
        if m['source']['id']==source['id']:
            check(m['data']==x,'同一请求内容不同，不能覆盖。请核对原纪要。')
            return m
    day=datetime.fromisoformat(source['at']).astimezone(a.TZ).strftime('%Y%m%d')
    stem='MEETING-'+day+'-'
    n=1+max([int(k.split('-')[-1]) for k in book['entries'] if k.startswith(stem)] or [0])
    mid=stem+f'{n:03d}'
    m=dict(id=mid,source=source,data=x,routes=routes(x),created=a.stamp())
    book['entries'][mid]=m
    return m

def find(book,key):
    if key=='latest':
        hits=[m for m in book['entries'].values() if m['data']['mode']=='production']
        check(hits,'暂无正式会议，演练请用完整编号')
        return max(hits,key=lambda m:(m['source']['at'],int(m['id'].split('-')[-1])))
    check(re.fullmatch(MID,key) and key in book['entries'],'找不到会议，请核对会议编号')
    return book['entries'][key]

def title(m):
    return '['+m['id']+'] 演练 · 核对会议归档与计划关联'
def exercise_desc(m):
    return 'V4.3 内部验证。仅验证 Commander 群聊归档、主聊天读取和计划关联。未派单，未批准业务。\n'+m['id']+' · '+m['plan']['key']+' · ai-hq/'+BASE+'/'+plan_path(m)

def target(m,ids,row):
    check(row['owner']['botId']==ids[OWNER] and not (row.get('madeBy') or {}).get('botId') and row['uid']
          and type(row['number'])==int and row['number']>0,'Item 所属身份异常')
    if m['data']['mode']=='exercise':
        check(row['title']==title(m) and row['description']==exercise_desc(m),'演练 Item 与会议不符')
    else:
        check(cross.spec(row)['spec']==m['plan'] and cross.spec(row).get('meeting')==m['id'],'总单协议与会议不符')
        cross.check_link(m['plan']['key'],'HQ',row)
    return dict(number=row['number'],uid=row['uid'],key=m['plan']['key'])

def show(n):
    return a.cli('bot','item','show',n)['item']

def link(m,ids,reviewed):
    mode=m['data']['mode']; mid=m['id']; s=spec(m)
    check(m['plan']==s,'计划内容已变化')
    if m.get('item'):
        check(target(m,ids,show(m['item']['number']))==m['item'],'关联目标发生变化')
        return
    if mode=='production':
        check(not m['data']['questions'],'仍有待确认问题，请在群内确认后重新归档')
        check(reviewed or not any(p['visibility']=='public' for p in m['routes'].values()),'含开源项目，须先公开范围复核，再明确使用 --public-reviewed')
        key=s['key']
        g=cross.collect(ids).get(key,{})
        if not g:
            cross.add(key,'HQ','['+key+'] '+s['title'],cross.header({'spec':s,'meeting':mid}),
                '来源 '+mid+'，CEO确认范围后分项目交付、联测及验收。',ids)
        rec=a.read(cross.link_file(key,'HQ'))
        current=show(rec['number'])
        check(current['uid']==rec.get('uid'),'总单回执不明，禁止重发')
        m['item']=target(m,ids,current)
        return
    # This creates only an evidence Item in the caller's own Home Chat.
    path=marker(mid)
    existing=list(a.items(OWNER,ids,'['+mid+']'))
    check(len(existing)<=1,'重复的验证单，停止')
    if not existing:
        check(not path.exists(),'回执待核对，禁止重发')
        a.atomic(path,a.dump(dict(id=mid,at=a.stamp())))
        row=a.cli('bot','item','add','--title',title(m),'--description',exercise_desc(m),
                  '--done-means','从纪要生成计划，核对未派单的演练关联。','--status','in-progress')['item']
    else:
        check(path.exists(),'发现未登记的同名验证单')
        row=existing[0]
    proof=target(m,ids,show(row['number']))
    check(proof['uid']==row['uid'],'演练单回执冲突')
    if a.read(path).get('uid'):check(a.read(path)==proof,'演练单绑定变化')
    else:a.atomic(path,a.dump(proof))
    m['item']=proof

def receipt(m,ids,row):
    check(target(m,ids,row)==m['item'],'关联回执变化')
    print('已从 Orca 回读', '#'+str(row['number']),row['title'],'状态',row['status'],'版本',row['version'])

def finish(m,ids):
    rec=m['item']
    row=show(rec['number'])
    check(target(m,ids,row)==rec and a.read(marker(m['id']))==rec,'演练单回读不符')
    if row['status']!='done':
        check(row['status'].replace('-','_') in ('in_progress','working') and not a.owner_wait(row),'演练单状态变化')
        a.cli('bot','item','set',rec['number'],'--status','done','--expected-version',row['version'],
              '--comment','已从 Obsidian 回读纪要和执行计划，已核对对应验证单。仅演练，无业务派单或批准。')
        row=show(rec['number'])
        check(target(m,ids,row)==rec and row['status']=='done','验证单状态未确认')
    receipt(m,ids,row)

def verify(bind,groups):
    book,_=load()
    check(binding(bind,groups)==book['identity'],'群与主聊天的会议绑定变化')
    seen=set()
    if book['entries']:
        db=Path.home()/'Library/Application Support/Orca/orchestration.db'
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
            for m in book['entries'].values():
                row=c.execute("""SELECT json_extract(record,'$.createdAt'),json_extract(record,'$.author.kind')
                    FROM bot_group_messages WHERE group_id=? AND id=?""",(book['identity']['group'],m['source']['id'])).fetchone()
                check(row and row[1]=='owner' and datetime.fromtimestamp(row[0]/1000,a.TZ).isoformat(timespec='seconds')==m['source']['at'],'会议来源已变化 '+m['id'])
    for m in book['entries'].values():
        if m.get('item'):
            n=m['item']['number']
            row=show(n)
            check(n not in seen and target(m,bind['ids'],row)==m['item'],'会议关联变化或重复')
            if m['data']['mode']=='exercise':
                check(row['status']=='done' and a.read(marker(m['id']))==m['item'],'演练验证单未完成')
            seen.add(n)
    print(len(book['entries']),'份会议纪要，已回读',len(seen),'张关联 Item。')

def register(modes):
    sub=modes.add_parser('meeting',help='总部会议管理').add_subparsers(dest='op',required=True)
    sub.add_parser('archive').add_argument('--data',required=True,help='Commander 在公司群整理的 JSON 纪要')
    for op in ('read','plan','link'):
        cmd=sub.add_parser(op)
        if op=='link':
            cmd.add_argument('key')
            cmd.add_argument('--public-reviewed',action='store_true')
        else:cmd.add_argument('key',nargs='?',default='latest')
    sub.add_parser('list')

def command(args):
    with a.lock(a.runtime()/'register.lock'),a.lock(a.runtime()/'meetings.lock'),a.lock(a.runtime()/'cross.lock'):
        bind=a.binding(); book,sha=load()
        op=args.op
        who=OWNER if any(r.get('self') for r in a.cli('bot','list')['bots']) else ''
        if op in ('read','list','plan') and not who:role='owner'
        else:role='room' if op=='archive' else 'home'
        identity(bind,book,role)
        if op=='list':
            print((folder()/'会议总览.md').read_text())
            return
        if op=='archive':
            m=archive(book,registry.parse(args.data),latest_source(book['identity']))
        else:
            check(op!='link' or args.key!='latest','关联 Item 须明确指定会议编号')
            m=find(book,args.key)
            if op=='read':
                print((folder()/note_path(m)).read_text())
                if m.get('plan'):print((folder()/plan_path(m)).read_text())
                return
            if op in ('plan','link'):
                new=spec(m)
                check(m.get('plan',new)==new,'原计划已变化')
                m['plan']=new
                if op=='link':
                    # Persist a recoverable draft before the non-transactional native write.
                    storage.commit(files(book,sha))
                    book,sha=load();m=find(book,args.key)
                    identity(bind,book,'home')
                    link(m,bind['ids'],args.public_reviewed)
        storage.commit(files(book,sha))
        check(find(load()[0],m['id'])==m,'纪要或执行计划没有正确保存')
        if op=='link':
            if m['data']['mode']=='exercise':finish(m,bind['ids'])
            else:
                receipt(m,bind['ids'],show(m['item']['number']))
                import approvals
                key=m['plan']['key']
                if cross.state(cross.collect(bind['ids'])[key],bind['ids'])['phase']=='待确认协议':
                    approvals.offer('contract',key)
        print(m['id'],folder()/note_path(m))
        if m.get('plan'):
            print(folder()/plan_path(m))
            print((folder()/plan_path(m)).read_text())

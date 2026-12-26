"""Owner-controlled Gemini permissions. Repository workers never use this channel."""
import re
import api as a, routing, smart, storage
from api import check

TEXT=('public','redacted')
SCOPES=(*TEXT,'fixture')
HEADER='允许双平台处理本段资料'

def path():
    return a.safe(a.runtime()/'models/access.json')

def identity(p):
    return a.digest([p['code'],p['project_id'],p['repo'],p['visibility']])

def read():
    f=path()
    if not f.exists():return {}
    data=a.read(f)
    check(set(data)=={'projects','digest'} and a.digest(data['projects'])==data['digest'],'项目模型授权记录损坏')
    for code,row in data['projects'].items():
        check(code in a.PROJECTS and row['identity']==identity(a.PROJECTS[code])
              and set(row['allow'])<=set(SCOPES) and isinstance(row['items'],dict)
              and all(k.isdigit() and v['scope'] in TEXT and v['scope'] in row['allow']
                      and re.fullmatch('[a-f0-9]{64}',v['digest']) for k,v in row['items'].items()),
              '项目身份或资料授权范围变化，停止外部调度')
    return data['projects']

def rule(p):
    if not p:return dict(allow=list(TEXT),items={})
    check(p==a.PROJECTS[p['code']],'项目身份不匹配')
    return read().get(p['code'],dict(identity=identity(p),allow=list(TEXT),items={}))

def save(p,row):
    f=path()
    old=storage.fingerprint(f)
    data=read()
    data[p['code']]=dict(row,at=a.stamp())
    storage.commit({f:(old,a.dump(dict(projects=data,digest=a.digest(data)))+'\n')},backup=True,verify=read)

def clean(text,scope):
    import governance
    expected={'public':('public','D0'),'redacted':('sanitized','D2')}
    source,level=expected[scope]
    task=smart.classify(text)
    if task['sensitivity'] in ('blocked','restricted') or task['task']=='collaboration':return False
    if task['sensitivity'] in TEXT and task['sensitivity']!=scope:return False
    if re.search(r'未脱敏|原始日志|真实用户|真实数据|未对外公开|未发布|非公开|跨项目|跨产品|\bD[34]\b',text,re.I):return False
    try:return governance.data_level(text,source,True)==level
    except ValueError:return False

def consent(n,text,actor):
    header,sep,body=text.partition('\n')
    if not sep or header!=HEADER:return False
    scope={'已公开':'public','已脱敏':'redacted'}.get(body[:3])
    if scope not in TEXT or not body[3:].strip(' ：:。\n\t，,') or not clean(text,scope):return False
    if scope not in rule(routing.project(n))['allow']:return False
    if actor:
        import readiness
        ref=a.read(a.runtime()/'managed/identities.json')[n]
        user=[x['text'].strip() for x in readiness.read(ref)['entries'] if x.get('role')=='user' and x.get('kind')=='message']
        return bool(user and user[-1]==text)
    return True

def material(p,master,child,step,scope):
    import automation, models
    check(step in ('GROWTH','STUDIO','DOCS') and '-CROSS-' not in master['title'],'只允许单项目文字子单')
    text=automation.body(child)
    models.check_input(text,'internal')
    check(clean(text,scope),'本段不能以该范围传递，请核对资料及脱敏状态')
    return a.digest([identity(p),master['uid'],master['version'],child['uid'],child['number'],
                     child['version'],child['owner']['botId'],step,scope,text])

def item_scope(p,master,child,step):
    auth=rule(p)['items'].get(str(child['number']))
    if auth and auth['digest']==material(p,master,child,step,auth['scope']):
        return auth['scope']
    return None

def register(sub):
    c=sub.add_parser('access',help='查看项目范围，CEO可修改 Gemini 资料类型并清除旧子单许可')
    c.add_argument('code',nargs='?',choices=list(a.PROJECTS))
    c.add_argument('--gemini',nargs='+',choices=(*SCOPES,'off'))
    c=sub.add_parser('material',help='CEO预览或批准同版单项目文字原文')
    c.add_argument('bot',choices=a.NAMES)
    c.add_argument('number',type=int)
    c.add_argument('scope',choices=TEXT)
    c.add_argument('--approve',metavar='DIGEST')

def command(args,ids):
    if args.operation=='access' and not args.gemini:
        for code in ([args.code] if args.code else a.PROJECTS):
            p=a.PROJECTS[code];r=rule(p)
            print(a.dump(dict(project=code,repo=p['repo'],visibility=p['visibility'],workspace='codex',
                              gemini=r['allow'],approved_items=sorted(r['items']),updated=r.get('at'))))
        return
    a.roster(ids,'')
    with a.lock(a.runtime()/'models/access.lock'):
        if args.operation=='access':
            check(args.code and ('off' not in args.gemini or args.gemini==['off']),'指定单一项目，off 须单独使用')
            p=a.PROJECTS[args.code]
            allow=sorted(set(args.gemini)-{'off'})
            if 'fixture' in allow:
                check(bool(p.get('fixed_scenarios')) or p.get('kind')=='personal_ai','该项目没有受管的固定场景包')
            save(p,dict(identity=identity(p),allow=allow,items={}))
            print(args.code,'Gemini 可用范围',allow,'已清除旧子单许可')
            return
        import automation
        p,master,child,step=automation.fetch_item(args.bot,args.number,owner_preview=True)
        row=rule(p)
        check(args.scope in row['allow'],'项目未启用该资料类型')
        digest=material(p,master,child,step,args.scope)
        if not args.approve:
            print(a.dump(dict(project=p['code'],scope=args.scope,material=automation.body(child),digest=digest)))
            return
        check(digest==args.approve,'原文、项目、版本或范围有变，请重新预览')
        row['items'][str(args.number)]=dict(digest=digest,scope=args.scope)
        save(p,row)
        print('已批准本版文字，不包含工作树、主单或后续产物',args.number)

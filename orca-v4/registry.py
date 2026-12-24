"""V5.1 declarative project registry. No access to the desktop or to credentials."""
from copy import deepcopy
from pathlib import Path
import json
import re
import unicodedata

def require(ok, why):
    if not ok:
        raise ValueError(why)

def pairs(items):
    obj={}
    for key,value in items:
        require(key not in obj,'JSON 字段重复 '+key)
        obj[key]=value
    return obj

def parse(raw):
    return json.loads(raw,object_pairs_hook=pairs)

def unique(names,why):
    require(all(isinstance(n,str) and n.strip()==n and n and n.isprintable() for n in names),why)
    require(len(names)==len({unicodedata.normalize('NFC',n).casefold() for n in names}),why)

def label(name):
    return isinstance(name,str) and re.fullmatch(r'[\w][\w .-]{0,87}',name) and name[-1] not in ' .'

def check_plan(p,steps):
    require(isinstance(steps,list) and steps and len(set(steps))==len(steps) and
            all(step in p['stages'] for step in steps),'未知、为空或重复的阶段')
    seen=set()
    for step in steps:
        need=set(p['depends_on'].get(step,[]))
        require(need<=seen,'前置阶段缺失或顺序不符 '+step+' ← '+','.join(sorted(need-seen)))
        seen.add(step)

def ancestors(p,step):
    pending=list(p['depends_on'].get(step,[]))
    found=set()
    while pending:
        candidate=pending.pop()
        if candidate not in found:
            found.add(candidate)
            pending.extend(p['depends_on'].get(candidate,[]))
    return found

def normalize(p):
    """Expand a short project document to the same canonical form as company.json."""
    p=deepcopy(p)
    name=p['name']
    require(label(name),'项目名须为可用的目录名')
    p.setdefault('kind','open_source' if p['visibility']=='public' else 'general')
    p.setdefault('project_id','github:'+p['repo'])
    p.setdefault('vault','vaults/'+name)
    p.setdefault('data','OrcaProjects/'+name)
    p.setdefault('group',name+' 项目群')
    stages=p['stages']
    require(isinstance(stages,dict),'stages 应为对象')
    p.setdefault('cross_plan',['DEV','QA'] if {'DEV','QA'}<=stages.keys() else [])
    defaults={step:[pred] for step,pred in [('QA','DEV'),('STUDIO','GROWTH')]
              if pred in stages and step in stages}
    p.setdefault('depends_on',defaults)
    return p

def validate(c):
    require(c['schema']=='5.1' and c['timezone']=='Asia/Shanghai' and c['ceo_enabled'] is False,'配置版本、时区或接口状态错误')
    require(c['hq']=='ai-hq' and c['commander']=='Commander','总部路径和 Commander 身份必须保持一致')
    mandate=c['cooperation']
    require(mandate['version']=='5.1' and mandate['delegated_data']==['D1'] and
            all(mandate[k] is True for k in ('private_only','require_qa','plan_review','delivery_review','joint_review')) and
            type(mandate['repair_limit'])==int and 1<=mandate['repair_limit']<=3,'跨项目质量或授权边界变更')
    require(all(n in {p['lead'] for p in c['projects']} and v=='auto' for n,v in c['room_permissions'].items()),'未授权的群成员例外')
    g=c['governance']
    require(g['currency']=='CNY' and type(g['initial_cents'])==int and g['initial_cents']==0 and g['default_data']=='D1'
            and g['independent_qa'] is True and type(g['relay'])==bool and type(g['rework_limit'])==int and 1<=g['rework_limit']<=5
            and type(g['owner_window_seconds'])==int and 60<=g['owner_window_seconds']<=3600,'经营策略超出授权')
    spec=c['policies']
    stages=spec['auto_stages']
    require(isinstance(stages,list) and set(stages)<={'DEV','QA','DOCS','GROWTH','STUDIO'},'不允许自动审核敏感岗位')
    for k,(title,op) in spec['fields'].items():
        require(re.fullmatch('[a-z][a-z_]{0,48}',k) and k not in {'date','product','currency','source'} and
                re.fullmatch(r'[\w（） -]{1,48}',title) and op in {'money','sum','last','decimal','github'},'指标定义无效')
    for k,profile in spec['types'].items():
        require(re.fullmatch('[a-z_]+',k) and label(profile['label']) and type(profile['ads'])==bool,'类型定义无效')
        fields=profile['fields']
        require(fields and len(fields)==len(set(fields)) and set(fields)<=spec['fields'].keys(),'指标清单无效')
        if k=='open_source':
            require(set(fields)=={'open_issues','open_pr','merged_pr','releases'} and not profile['ads'],'开源指标范围错误')
        else:
            require('revenue' in fields and spec['fields']['revenue'][1]=='money','收入字段缺失')
        require(all((spec['fields'][f][1]=='github')==(k=='open_source') for f in fields),'开源与私有指标来源不得混用')
    projects=c['projects']
    require(isinstance(projects,list) and projects,'需要至少一个项目')
    names=[c['commander']]
    unique([c['group']]+[p['group'] for p in projects],'群名冲突')
    unique([c['hq_folder']]+[p['name'] for p in projects],'侧栏文件夹冲突')
    unique([c['hq']]+[Path(p['vault']).name for p in projects],'Obsidian 库名冲突')
    for key in ['code','repo','project_id','data','vault']:
        unique([p[key] for p in projects],'重复或非法的 '+key)
    for p in projects:
        code=p['code']
        require(set(p)==set('kind code name repo project_id visibility description lead members stages group vault data cross_plan depends_on'.split()),'字段缺失或未知 '+code)
        require(re.fullmatch('[A-Z][A-Z0-9]{0,19}',code) and code not in ('HQ','CROSS'),'项目编号须为大写字母开头的字母数字，保留 HQ 和 CROSS')
        require(p['name'].casefold() not in {'ai-hq','公司总部'} and label(p['name']) and label(p['group']) and label(c['group']) and label(c['hq_folder']),'名称非法 '+code)
        require(isinstance(p['description'],str) and p['description'].strip() and p['description'].isprintable() and
                not any(k in p['description'] for k in ('[[',']]','<','>','![')),'请使用单行纯文本项目说明')
        require(p['visibility'] in ['private','public'],'需明确 private 或 public')
        require(re.fullmatch(r'[\w-]+/[\w.-]+',p['repo']) and p['repo'].split('/')[-1] not in ('.','..') and
                p['project_id'].casefold()==('github:'+p['repo']).casefold(),'仓库或项目 ID 不符 '+code)
        for key,folder in [('vault','vaults'),('data','OrcaProjects')]:
            raw=p[key]
            require(raw==folder+'/'+Path(raw).name and label(Path(raw).name),'项目路径必须是 '+folder+' 的直接子目录')
        require(p['kind'] in spec['types'] and (p['kind']=='open_source')==(p['visibility']=='public'),'项目类型与公开范围不符')
        members=p['members']
        require(isinstance(members,list) and p['lead'] in members and all(label(n) for n in members),'角色或负责人缺失 '+code)
        names.extend(members)
        stages=p['stages']
        require(isinstance(stages,dict) and all(re.fullmatch('[A-Z][A-Z0-9-]{0,29}',s) and s!='ROOT' and
                n in members and n!=p['lead'] for s,n in stages.items()),'阶段名或执行人错误，禁止负责人自验 '+code)
        require(isinstance(p['depends_on'],dict) and set(p['depends_on'])<=stages.keys(),'依赖阶段不在本组')
        for step,needs in p['depends_on'].items():
            require(isinstance(needs,list) and len(set(needs))==len(needs) and set(needs)<=stages.keys(),'依赖项错误 '+step)
        for step in stages:
            require(step not in ancestors(p,step),'阶段循环依赖 '+step)
        if {'DEV','QA'}<=stages.keys():
            require('DEV' in ancestors(p,'QA'),'QA 必须依赖 DEV')
        plan=p['cross_plan']
        require(isinstance(plan,list),'cross_plan 应为列表')
        if plan:
            check_plan(p,plan)
            require('DEV' not in plan or 'QA' in plan,'开发协作需要独立 QA 阶段')
    unique(names,'成员名称跨项目重复或与总部重名')
    return c

def candidate(c,raw):
    """Add a project or grow an existing team, without silently retiring prior roles."""
    old=next((q for q in c['projects'] if q['code']==raw['code']),None)
    p=normalize({**({'kind':old['kind']} if old else {}),**raw})
    updated=deepcopy(c)
    existing=next((q for q in updated['projects'] if q['code']==p['code']),None)
    if existing:
        for k in ['kind','name','repo','project_id','visibility','lead','group','vault','data']:
            require(existing[k]==p[k],'已有项目的身份、归属或数据边界变化，需要单独迁移 '+k)
        require(set(existing['members'])<=set(p['members']),'不可删除已有成员')
        for step,who in existing['stages'].items():
            require(p['stages'].get(step)==who,'不可移除或转交已有阶段 '+step)
        updated['projects'][updated['projects'].index(existing)]=p
    else:
        updated['projects'].append(p)
    return validate(updated),p

def groups(c):
    for p in c['projects']:
        yield p['name'],p['group'],p['lead'],p['members'],p['members']
    yield c['hq_folder'],c['group'],c['commander'],[c['commander'],*(p['lead'] for p in c['projects'])],[c['commander']]

def entrances(c):
    return {c['hq']:'00-公司管理中心/CEO经营总看板',**{p['vault']:'00-项目中心/项目首页' for p in c['projects']}}

def team(p,ids):
    import api
    return dict(project=p['code'],kind=p['kind'],permissions=access(api.COMPANY,p),repo=p['repo'],vault=p['vault'],lead=p['lead'],members=p['members'],
                stages=p['stages'],depends_on=p['depends_on'],cross_plan=p['cross_plan'],ids={n:ids[n] for n in p['members']})

def mode(c,p,n):
    if n==c['commander'] or (p and n==p['lead']):return 'auto'
    if p is None:return 'ask'
    roles={s for s,who in p['stages'].items() if who==n}
    return 'auto' if roles and roles<=set(c['policies']['auto_stages']) else 'ask'

def permissions(c):
    return {c['commander']:'auto',**{n:mode(c,p,n) for p in c['projects'] for n in p['members']}}

def access(c,p):
    return {n:mode(c,p,n) for n in p['members']}

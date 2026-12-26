"""Read-only business pipeline. No command is sourced from a vault."""
import csv
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import importlib.util
import json
import re
import sys
from pathlib import Path
import api as a
import cross, report
from urllib.parse import urlencode, quote
DASH='00-公司管理中心/'
HOME=DASH+'CEO经营总看板.md'
CN={'planned':'待执行','working':'执行中','in_progress':'执行中','waiting':'等待外部','needs_you':'待你决定','done':'已关闭','canceled':'已取消'}
FIELDS=('revenue','new_paid','views','videos_created','videos_published','model_cost','media_cost')
def txt(v):
    if v is None:return '—'
    return re.sub(r'[^a-zA-Z0-9 .\u4e00-\u9fff，。·％%_-]',' ',str(v))[:110]
def checked_name(name):
    return txt(name).strip() or '未命名'

def profile(p):
    return a.COMPANY['policies']['types'][p['kind']]

def rules(p):
    return {k:a.COMPANY['policies']['fields'][k] for k in profile(p)['fields']}

def metrics(p,date):
    path=a.safe(a.ROOT/p['data']/'metrics'/(date+'.json'))
    if not path.is_file():return None
    a.check(p['visibility']=='private' and path.stat().st_size<65536,'无效指标来源')
    x=a.read(path)
    fields=rules(p)
    required={'product','date','currency','source'}
    a.check(isinstance(x,dict) and required<=x.keys() and x['date']==date and x['product']==p['code'],'日期或项目不符')
    keys=set(x)-required
    legacy=keys==set(FIELDS)
    a.check(keys==set(fields) or legacy,'指标字段与项目类型不符')
    a.check(re.fullmatch('[A-Z]{3}',x['currency']) and isinstance(x['source'],str) and x['source'].strip() and '待填写' not in x['source'],'来源或币种无效')
    for k in keys:
        v=x[k]
        if v is None:continue
        op=a.COMPANY['policies']['fields'][k][1] if k in fields else ('money' if k in ('revenue','media_cost','model_cost') else 'sum')
        if op in ('money','decimal'):
            a.check(isinstance(v,str) and re.fullmatch(r'[0-9]{1,14}(?:[.][0-9]{1,2})?',v),'金额和时长需非负十进制字符串')
        else:a.check(type(v) is int and 0<=v<=10**15,'计数异常')
    if x.get('successful_queries') is not None and x.get('queries') is not None:
        a.check(x['successful_queries']<=x['queries'],'成功请求超出总量')
    return {k:x.get(k) for k in (*fields,'currency')}

def indicators(p,rows,evidence,at,days):
    import operations as ops
    g=evidence['github']
    result=[]
    for k,(label,op) in rules(p).items():
        v='—'
        if op=='github':
            v={'open_issues':ops.field(g,'issues','open'),'open_pr':ops.field(g,'pulls','open'),
               'merged_pr':ops.count(g.get('merges'),at,days),'releases':ops.last_release(g)}[k]
        elif op in ('last','decimal'):
            if rows and rows[0] and rows[0].get(k) is not None:v=rows[0][k]
        elif len(rows)==days and all(r and r.get(k) is not None for r in rows):
            if op=='money':
                if len({r['currency'] for r in rows})==1:
                    v=rows[0]['currency']+' '+str(sum(Decimal(r[k]) for r in rows))
            else:v=sum(r[k] for r in rows)
        result.append([label,v,{'money':'期间合计','sum':'期间合计','last':'期末','decimal':'末日均值','github':'GitHub'}[op]])
    return '### '+p['name']+' · '+profile(p)['label']+'\n\n'+table(['指标','数值','口径'],result)

def ads(p,date):
    pid=p['code']
    rows=report.daily(a.safe(a.ROOT/p['data']/'reports'),date,pid)
    out=[]
    for i,((platform,account,window,currency),data) in enumerate(sorted(rows.items()),1):
        spend,impressions,clicks,reg,ctr,cost=report.totals(data)
        out.append(dict(group=i,platform=txt(platform),window=txt(window),currency=txt(currency),spend=spend,
                 impressions=int(impressions),clicks=int(clicks),registrations=int(reg),ctr=ctr,registration_cost=cost))
    return out

def tasks(p,ids,cache):
    import automation
    pid=p['code']
    rows=[]
    pattern=re.compile(r'\[('+pid+r'-[A-Z0-9]+(?:-[A-Z0-9]+)*)(?:/([A-Z0-9-]+))?\].*',re.S)
    for name in a.TEAMS[pid]:
        for r in cache[name]:
            m=pattern.fullmatch(r['title'])
            if m:rows.append({**r,'role':name,'key':m[1],'step':m[2] or ''})
    by={(r['key'],r['step']):r for r in rows}
    a.check(len(by)==len(rows) and len({r['number'] for r in rows})==len(rows),'重复编号')
    queue=[[r['number'],'未按项目编号',name] for name in a.TEAMS[pid] for r in cache[name]
           if not pattern.fullmatch(r['title']) and a.owner_wait(r)]
    counts=Counter()
    people=Counter()
    for r in rows:
        status=r['status']
        counts[CN[status]]+=1
        if status in a.OPEN or status=='needs_you':
            counts['open']+=1
            people[r['role']]+=1
        if a.owner_wait(r):
            queue.append([r['number'],r['key'],r['role']])
        if r['step']:continue
        counts['masters']+=1
        if r['role']!=p['lead']:counts['invalid']+=1;continue
        line=(r.get('description') or '').partition('\n')[0]
        if not line.startswith(pid+'FLOW '):
            counts['invalid']+=1
            continue
        flow=json.loads(line[len(pid+'FLOW '):])
        try:
            a.registry.check_plan(p,flow['plan'])
            a.check(isinstance(flow['accepted'],dict),'验收字段异常')
        except (ValueError,TypeError,KeyError):
            counts['invalid']+=1
            continue
        accepted=0
        for step in flow['plan']:
            import federation as fed
            child=by.get((r['key'],fed.current(flow,step)))
            if not child or child['status']!='done':continue
            expected=p['stages'].get(step)
            if expected and child['role']==expected and (child.get('madeBy') or {}).get('botId')==ids[p['lead']] and flow['accepted'].get(step)==[child['uid'],child['version']] and automation.valid(p,r,child,step,flow):
                accepted+=1
            else:counts['pending_review']+=1
        counts['accepted_steps']+=accepted
        if status=='done':
            counts['verified' if accepted==len(flow['plan']) and accepted else 'invalid']+=1
    return dict(untracked=sum(len(cache[n]) for n in p['members'])-len(rows),total=len(rows),masters=counts['masters'],open=counts['open'],waiting=counts['等待外部'],working=counts['执行中'],
                canceled=counts['已取消'],closed=counts['已关闭'],verified=counts['verified'],decisions=len(queue),
                accepted_steps=counts['accepted_steps'],pending_review=counts['pending_review'],invalid=counts['invalid'],
                workload={k:people[k] for k in a.TEAMS[pid]}),queue

def obs(vault,file):
    return 'obsidian://open?'+urlencode(dict(vault=vault,file=file),quote_via=quote)

def business_items(name,ids):
    # Omit only locally receipted evidence items, never a business card with a similar title.
    import approvals
    cards={r['uid'] for r in approvals.load()[0] if r.get('uid') and r['role']==name} if approvals.path().exists() else set()
    result=[]
    for row in a.items(name,ids):
        if row['uid'] in cards:continue
        m=re.match(r'^(?:【会议演练】([A-Z][A-Z0-9]*-MEETING-[0-9]{8}-[0-9]{3,6}) · 项目会议与计划核验|\[(MEETING-[0-9]{8}-[0-9]{3,6})\] 演练 · 核对会议归档与计划关联)$',row['title'])
        if m:
            path=a.safe(a.runtime()/'meetings'/((m[1] or m[2])+'.request.json'))
            if path.is_file() and a.read(path).get('uid')==row['uid']:continue
        result.append(row)
    return result

def snapshot(ids,actor=''):
    import sources,operations
    a.check(actor in ('',a.COMPANY['commander']),'仅限CEO或总部同步')
    a.roster(ids,actor)
    stamp=a.now()
    day=(stamp.date()-timedelta(days=1)).isoformat()
    cache={n:business_items(n,ids) for n in a.NAMES}
    remote=sources.all_github(a.PROJECTS,stamp)
    products=[]
    for code,p in a.PROJECTS.items():
        task,pending=tasks(p,ids,cache)
        data=dict(name=p['name'],tasks=task,pending=pending,metrics=None,ads=None,issues=[])
        if task['invalid']:data['issues'].append('有异常主单')
        if task['untracked']:data['issues'].append('有未按项目编号的任务')
        if p['visibility']=='private':
            for k,get,label in [('metrics',metrics,'经营数据'),('ads',ads,'投放')]:
                if k=='ads' and not profile(p)['ads']:continue
                try:
                    data[k]=get(p,day)
                    if not data[k] and k=='metrics':data['issues'].append(label+'未提供')
                    if k=='metrics' and data[k] and None in data[k].values():data['issues'].append('部分指标缺失')
                except (csv.Error,ValueError,KeyError,OSError,TypeError,ArithmeticError,AttributeError,IndexError):
                    data['issues'].append(label+'无效，需复核')
        data['evidence']=sources.observe(p,stamp,cache,remote[code])
        data['issues'].extend(operations.risks(data['evidence']))
        products.append(data)
    cross_rows=[{k:r[k] for k in ['key','phase','mode','products','items']} for r in cross.rows(cross.collect(ids,cache),ids)]
    values=[d['metrics'] for p,d in zip(a.PROJECTS.values(),products) if p['visibility']=='private']
    revenue=None
    if values and all(m and m['revenue'] is not None for m in values) and len({m['currency'] for m in values})==1:
        revenue=values[0]['currency']+' '+str(sum(Decimal(m['revenue']) for m in values))
    a.roster(ids,actor)
    return dict(schema=a.COMPANY['schema'],as_of=stamp.isoformat(timespec='seconds'),day=day,projects=products,cross=cross_rows,
                hq_items=len(cache['Commander']),hq_decisions=[r['number'] for r in cache['Commander'] if a.owner_wait(r)],revenue=revenue)

def table(cols,rows,empty='暂时没有记录。'):
    if not rows:return empty
    return '\n'.join(['| '+' | '.join(str(c) for c in r)+' |' for r in [cols,['---']*len(cols),*rows]])

def directory():
    c=a.COMPANY
    prefix=c['hq']+'/'
    rows=[]; detail=['# 项目目录']
    private=sum(p['visibility']=='private' for p in c['projects'])
    total=len(c['projects'])
    for p in c['projects']:
        visibility='私有' if p['visibility']=='private' else '开源'
        link=obs(Path(p['vault']).name,'00-项目中心/项目首页')
        rows.append([f"[{p['name']}]({link})",visibility+' · '+profile(p)['label'],p['lead'],len(p['members']),p['group']])
        detail.extend([f"## {p['name']} · {p['code']}",p['description'],
            f"{visibility} · {p['repo']} · {p['lead']} · [打开独立知识库]({link})",
            '成员为 '+'、'.join(p['members']),
            '跨项目阶段为 '+(' → '.join(p['cross_plan']) or '未启用')])
    home=['# CEO 经营总看板',
          f"个人 AI 公司 · V{c['schema']} ｜ {private} 个私有项目 · {total-private} 个开源项目 ｜ {len(a.NAMES)} 位 Bot",
          table(['独立知识库','类型','负责人','人数','Orca 讨论入口'],rows),
          f"**{c['group']}** 由 {c['commander']} 和 {total} 位负责人参加。群聊用于讨论，执行和验收以 Orca Items 为准。",
          '[[授权经营与预算]] · [[岗位授权清单]] · [[模型质量看板]] · [[项目目录]] · [[项目接入总看板]] · [[研发与开源巡检]] · [[自动报告目录]] · [[会议总览]] · [[全公司会议与决议总看板]] · [[跨项目审批记录]] · [[协作权限]] · [[决策日志]] · [[同步说明]]',
          *['![['+name+']]' for name in ['待我审批','公司任务总览','跨产品任务看板','产品经营对比','风险预警']]]
    import registry
    allowed=registry.permissions(c)
    roles=[['总部',c['commander'],'跨项目协调','替我批准']]
    for p in c['projects']:
        for n in p['members']:
            stages='负责人' if n==p['lead'] else '、'.join(k for k,v in p['stages'].items() if v==n) or '协作成员'
            roles.append([p['name'],n,stages,'请求批准' if allowed[n]=='ask' else '替我批准'])
    access=['# 岗位授权清单','[[CEO经营总看板]] · [[待我审批]]',
        'V5.1 · [[授权经营与预算]] · [[跨项目授权与复核]]。全局校验逐人比对 Orca 本机默认值和主聊天设置。群成员默认请求批准，已登记的既有例外以项目负责人本人为限。替我批准只影响技术执行审核，无法代替CEO在原生审批卡上的决定。',
        table(['项目','成员','职责','技术权限'],roles),
        '已授权的本项目需求、代码、隔离测试、修复和独立 QA 由团队推进。预算变更、方向、真实隐私、外发、生产及不可逆操作由本人决定。项目立项、接入验收、跨项目新增范围须本人确认。已批准的内部 D1 协作由 Commander 在双评通过后验收，超范围、对外动作和资金变更另报。任何角色都不得自行扩权、启用计划、公开私有资料或擅自发布、支付或操作生产。']
    return {prefix+DASH+'岗位授权清单.md':'\n\n'.join(access)+'\n',prefix+HOME:'\n\n'.join(home)+'\n',prefix+'02-产品管理/项目目录.md':'\n\n'.join(detail)+'\n'}

def team_note(p):
    stages=[[s,who,'、'.join(p['depends_on'].get(s,[])) or '—'] for s,who in p['stages'].items()]
    return [f"## {p['group']} · {p['lead']}",'成员为 '+'、'.join(p['members']),
            '跨项目阶段为 '+(' → '.join(p['cross_plan']) or '未启用'),
            table(['阶段','执行人','前置验收'],stages,'该项目尚未配置可派发的阶段。')]

def render(s):
    import operations,sources
    hq=a.COMPANY['hq']+'/'+DASH
    stamp=f"更新于 {s['as_of']} · 北京时间 · 经营数据日 {s['day']} · 按采集时状态"
    a.check(s['schema']==a.COMPANY['schema'] and [x['name'] for x in s['projects']]==[p['name'] for p in a.PROJECTS.values()],'项目清单与快照不同步')
    generated={hq+'snapshot.json':a.dump(s)+'\n',**directory()}
    generated[hq+operations.DASH_NOTE]=operations.portfolio(s)
    def note(file,title,blocks):
        generated[file]='# '+title+'\n\n'+stamp+'\n\n'+'\n\n'.join(blocks)+'\n'
    workload=[]; decisions=[]; risks=[]; summary=[]; finances=[]; campaigns=[]
    for p,d in zip(a.PROJECTS.values(),s['projects']):
        name=p['name']; t=d['tasks']; link=obs(Path(p['vault']).name,'00-项目中心/项目首页')
        summary.append([f'[{name}]({link})',p['lead'],t['masters'],t['open'],t['pending_review'],t['verified'],t['decisions']])
        load=[(n,t['workload'][n]) for n in p['members']]
        workload.extend([[name,*r] for r in load])
        todo=[[k,'#'+str(i),n] for i,k,n in d['pending']]
        decisions.extend(todo)
        risks.extend([[name,issue] for issue in d['issues']])
        detail=indicators(p,[d['metrics']],d['evidence'],sources.stamp(s['as_of']),1)
        finances.append(detail)
        results=['## 项目指标',detail,'缺值用 — 表示。'+('见 [[指标口径]]。' if p['visibility']=='private' else '见 [[维护与发布]]。')]
        for ad in d['ads'] or []:
            campaigns.append([name,ad['platform'],ad['group'],ad['window'],ad['currency']+' '+ad['spend'],ad['ctr'],ad['registrations']])
        note(p['vault']+'/00-项目中心/任务快照.md',name+' · 任务快照',[
             table(['主单','未结项','执行中','等待外部','待复核','已验收主单','未按项目编号'],[[t[k] for k in ['masters','open','working','waiting','pending_review','verified','untracked']]]),
             '## 待我决定',table(['业务编号','Item','负责人'],todo),'## 当前分工',table(['成员','未结项'],load),*team_note(p),operations.inspection(p,d['evidence'],sources.stamp(s['as_of'])),*results,
             '## 需核对','、'.join(d['issues']) or '本次未发现异常。','[[项目首页]] · [[会议总览]] · [[决议跟踪]]'])
    decisions.extend([['总部','#'+str(n),'Commander'] for n in s['hq_decisions']])
    crossrows=[[d['key'],d['mode'],d['phase'],'、'.join(k+' '+v for k,v in sorted(d['products'].items())) or '待核查'] for d in s['cross']]
    for d in s['cross']:
        if d['phase'] in ('待确认协议','待CEO验收'):decisions.append([d['key'],d['phase'],'Commander'])
        if any(k in d['phase'] for k in ('异常','复核','变化','未通过')):risks.append([d['key'],d['phase']])
    note(hq+'公司任务总览.md','公司任务总览',[table(['项目','负责人','主单','未结项','待复核','已验收主单','待决定'],summary),
         '未结项包含项目主单和子单。总部另有 '+str(s['hq_items'])+' 张 Item。编号外任务单列在各项目快照，仅待CEO决定的事项并入待决定栏。','## 团队负载',table(['项目','成员','未结项'],workload)])
    note(hq+'产品经营对比.md','产品经营对比',[f'{sum(p["visibility"]=="private" for p in a.PROJECTS.values())} 个私有项目的当日收入合计为 '+(s['revenue'] or '暂不可用')+'。只有同币种且收入齐全时才合计。开源项目单列维护进展。',*finances,'## 投放报表',table(['项目','平台','分组','归因窗口','消耗','CTR','注册'],campaigns,'没有可用的脱敏投放报表。')])
    note(hq+'跨产品任务看板.md','跨项目协作',[table(['编号','类型','当前阶段','参与方进度'],crossrows,'暂无跨项目任务。')])
    note(hq+'待我审批.md','待我审批',['[[项目接入总看板|项目立项与接入验收]] · 请在 Orca Items 的「需要你」处理跨项目审批。[[跨项目审批记录|查看最新状态与历史决定]]','![[跨项目审批记录#待你处理]]',table(['编号','Item 或阶段','负责人'],decisions,'最近一次经营快照中没有其他待决定项。')])
    note(hq+'风险预警.md','风险与数据缺口',[table(['范围','待核对事项'],risks,'本次未发现异常。')])
    return generated

def existing():
    ledger=a.safe(a.runtime()/'managed/dashboard.json')
    prev=a.read(ledger) if ledger.exists() else {}
    for key,sha in prev.items():
        file=a.safe(a.ROOT/key)
        a.check(file.is_relative_to(a.ROOT) and file.is_file() and a.digest(file.read_bytes())==sha,'受管快照已变动，请先核对 '+key)
    return ledger,prev

def plan(ids,initial=None,actor='',meeting_books=None):
    ledger,prev=existing()
    known={**prev,**(initial or {})}
    snap=snapshot(ids,actor)
    output=render(snap)
    a.check(set(prev)<=set(output),'禁止静默移除已登记快照')
    edits={}
    for key,body in output.items():
        file=a.safe(a.ROOT/key)
        a.check(file.is_relative_to(a.ROOT) and (key in known or not file.exists()),'已有未登记文件 '+key)
        edits[file]=(known.get(key),body)
    edits[ledger]=(a.digest(ledger.read_bytes()) if ledger.exists() else None,
                  a.dump({k:a.digest(body.encode()) for k,body in output.items()}))
    import project_meetings as pm
    if pm.board_file().exists():
        edits.update(pm.refresh(ids,fresh=meeting_books))
    return edits,snap

def sync(ids,verify=False,actor=''):
    if verify:
        ledger,prev=existing()
        expected=render(a.read(a.ROOT/a.COMPANY['hq']/DASH/'snapshot.json'))
        a.check(prev=={k:a.digest(body.encode()) for k,body in expected.items()},'受管快照不完整或配置变化，请先核对再同步')
        return
    from storage import commit
    edits,s=plan(ids,actor=actor)
    commit(edits)
    print('已更新总部与',len(s['projects']),'个项目快照',s['as_of'],'跨项目',len(s['cross']),'项目任务',sum(d['tasks']['total'] for d in s['projects']))

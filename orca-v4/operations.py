"""Render evidence and file-backed, dated company reports. Never publishes anything."""
from datetime import timedelta
from decimal import Decimal
import json
import api as a
import dashboard as d
import sources as src
import storage
import scheduler

ROOT_REPORT='09-经营报告/'
KINDS={'daily':('经营日报',1),'weekly':('经营周报',7)}
DASH_NOTE='研发与开源巡检.md'

def count(by_day,at,days):
    if by_day is None:return '—'
    return sum(by_day.get((at.date()-timedelta(days=i)).isoformat(),0) for i in range(days))

def field(g,key,name):
    return (g.get(key) or {}).get(name,'—')

def last_release(g):
    item=g.get('release')
    if item is None:return '未取得'
    if not item:return '未找到正式版本'
    return f"{item['tag']}（{item['date']}）"

def ci_text(g):
    ci=g.get('ci')
    if ci is None:return '未取得'
    if not ci['matched']:return '未匹配当前版本'
    text=f"失败 {ci['failed']}，未完成 {ci['pending']}"
    if not ci['head_seen']:text+='，未见默认分支当前版本'
    return text

def risks(obs):
    g=obs['github']; t=obs['items']; vault=obs['obsidian']
    result=[*g['problems'],*vault['problems']]
    ci=g.get('ci')
    if ci:
        if ci['failed']:result.append(f"当前版本有 {ci['failed']} 个工作流失败，请复核失败运行")
        if not ci['head_seen']:result.append('未匹配默认分支最新提交的运行，发布前核实 CI 覆盖')
        if ci['pending']:result.append(f"{ci['pending']} 个工作流尚未完成")
    if (g.get('pulls') or {}).get('stale'):
        stale=g['pulls'].get('stale_ids',[])
        ref=' '+links(g['repo'],'pull',stale) if stale else ''
        result.append('PR'+ref+' 长期未更新，请核对评审进展')
    if (g.get('pulls') or {}).get('requested'):result.append('有明确的评审请求，请确认评审安排')
    if (g.get('issues') or {}).get('unassigned'):result.append('有未分配的 Issue，请确认优先级和维护人')
    if t['stale']:result.append(f"{t['stale']} 个开放 Item 长期未更新，需核对等待原因")
    if t['owner']:result.append(f"{t['owner']} 个 Item 等待CEO决定")
    if t['unknown']:result.append('部分 Item 缺少更新时间')
    return result

def links(repo,path,nums):
    return '、'.join(f"[#{n}](https://github.com/{repo}/{path}/{n})" for n in nums) or '无'

def inspection(p,obs,at,days=7):
    g=obs['github'];t=obs['items'];kb=obs['obsidian'];repo=p['repo']
    pr=g.get('pulls');issues=g.get('issues');ci=g.get('ci')
    parts=[f"## {p['name']} · 研发巡检",f"[{repo}](https://github.com/{repo}) · 负责人 {p['lead']} · 默认分支 {g.get('branch','未取得')}",
           f"近 {days} 个自然日提交 {count(g.get('commits'),at,days)}，合并 PR {count(g.get('merges'),at,days)}。",
           f"Orca Items 共 {t['total']} 项，未结 {t['open']}，等待外部 {t['waiting']}，待CEO {t['owner']}，长期未更新 {t['stale']}。"]
    if t['stale_ids']:parts.append('需复核的 Item 编号为 '+'、'.join('#'+str(x) for x in t['stale_ids'])+'。')
    if pr is not None:
        parts.append(f"开放 PR {pr['open']}，草稿 {pr['draft']}，已请求评审 {pr['requested']}。"+('开放 PR 列表见 '+links(repo,'pull',pr['numbers'])+'。' if pr['numbers'] else ''))
        if pr['review']:parts.append('待评审 '+links(repo,'pull',pr['review']))
    if issues is not None:
        parts.append(f"开放 Issue {issues['open']}，未分配 {issues['unassigned']}，七天未更新 {issues['stale']}。"+('开放 Issue 列表见 '+links(repo,'issues',issues['numbers'])+'。' if issues['numbers'] else ''))
    parts.append('GitHub Actions · '+ci_text(g))
    if ci:
        parts.append(f"最近 {ci['sample']} 条运行中，当前版本匹配 {ci['matched']} 组。另有 {ci['older_failed']} 条其他版本的失败记录，不计入当前失败。")
        if ci['ids']:parts.append('当前失败 '+links(repo,'actions/runs',ci['ids']))
    if p['visibility']=='public':
        changes=g.get('changes') or {}
        parts+=['### 开源维护',f"本期新增 Issue {count(changes.get('new'),at,days)}，关闭 {count(changes.get('closed'),at,days)}，新开 PR {count(changes.get('opened_pr'),at,days)}。最近正式发布为 {last_release(g)}。",
                f"[贡献与评审](https://github.com/{repo}/pulls) · [问题队列](https://github.com/{repo}/issues) · [发布记录](https://github.com/{repo}/releases)"]
    parts.append(f"知识库关键笔记可读 {kb['checked']}/{kb['expected']}，本期决策记录 {count(kb['decisions'],at,days)} 条。")
    parts.extend(['### 需要复核','\n'.join('- '+r for r in risks(obs)) or '当前未发现待复核事项。'])
    return '\n\n'.join(parts)

def overview(s,days=7):
    at=src.stamp(s['as_of'])
    items=[];notes=[];priorities=[];oss=[]
    for p,x in zip(a.PROJECTS.values(),s['projects']):
        obs=x['evidence'];g=obs['github'];t=obs['items'];kb=obs['obsidian']
        link=d.obs(p['vault'].split('/')[-1],'00-项目中心/任务快照')
        name=f"[{p['name']}]({link})"
        items.append([name,count(g.get('commits'),at,days),count(g.get('merges'),at,days),
                      field(g,'pulls','open'),field(g,'pulls','requested'),field(g,'issues','open'),ci_text(g)])
        notes.append([name,t['open'],count(t['changed'],at,days),t['owner'],t['stale'],x['tasks']['pending_review'],
                     f"{kb['checked']}/{kb['expected']}",count(kb['decisions'],at,days)])
        for issue in risks(obs):priorities.append([p['lead'],issue])
        if p['visibility']=='public':
            changes=g.get('changes') or {}
            oss.append([name,count(changes.get('new'),at,days),count(changes.get('closed'),at,days),
                        field(g,'issues','unassigned'),count(changes.get('opened_pr'),at,days),last_release(g)])
    return ['## 研发进展',d.table(['项目','提交','已合并 PR','开放 PR','请求评审','开放 Issue','当前版本 CI'],items),
            '## 任务与知识库',d.table(['项目','未结','本期有更新','待CEO','长期未更新','待验收','核心笔记','本期决策'],notes),
            '## 开源维护',d.table(['项目','新 Issue','关闭 Issue','未分配','新 PR','最近正式版本'],oss,'本期没有登记开源项目。'),
            '## 优先复核',d.table(['负责人','依据与建议'],priorities,'本次没有发现需优先复核的事项。')]

def method(s,days):
    at=src.stamp(s['as_of'])
    return (f"北京时间 {src.window(at,days):%Y-%m-%d} 零时至 {at:%Y-%m-%d %H:%M}。提交只统计默认分支。合并按实际合并时间统计。"
            "开放数量、评审请求与等待项为采集时状态。Issue 已剔除 PR。CI 查看最近 100 次 Actions，按工作流、分支、当前提交和事件取最新运行。"
            "未匹配、未取得或 — 表示证据不足。Item 更新按最后变动时间去重，不推测完成时间。知识库决策按决策日志首列日期统计。")

def portfolio(s):
    return '# 研发与开源巡检\n\n'+'\n\n'.join([method(s,7),*overview(s),'[[CEO经营总看板]]'])+'\n'

def business(s,days):
    at=src.stamp(s['as_of'])
    dates=[(at.date()-timedelta(days=i)).isoformat() for i in range(1,days+1)]
    totals=[]; all_amounts=[]
    for p,data in zip(a.PROJECTS.values(),s['projects']):
        rows=[]
        if p['visibility']=='private':
            for day in dates:
                try:row=d.metrics(p,day)
                except (KeyError,OSError,ValueError,TypeError,ArithmeticError,AttributeError):row=None
                rows.append(row)
            complete=all(r and r['revenue'] is not None for r in rows) and len({r['currency'] for r in rows})==1
            all_amounts.append((rows[0]['currency'],sum(Decimal(r['revenue']) for r in rows)) if complete else None)
        totals.append(d.indicators(p,rows,data['evidence'],at,days))
        if rows:totals.append(f'有效数据日 {sum(bool(v) for v in rows)}/{days}。')
    total='私有项目收入数据不全或币种不一致，暂不合计。' if all_amounts else '未登记私有项目。'
    if all_amounts and all(all_amounts) and len({x[0] for x in all_amounts})==1:
        total='私有项目收入合计为 '+all_amounts[0][0]+' '+str(sum(x[1] for x in all_amounts))+'。'
    return ['## 经营指标',total,'经营数据统计至昨日。缺项显示 —，不折算币种。GitHub 开放数与版本取采集时状态，合并数按自然日统计。',*totals]

def report(s,kind):
    name,days=KINDS[kind]
    cross=[[x['key'],x['mode'],x['phase'],'、'.join(sorted(x['products']))] for x in s['cross']]
    owner=[[x['name'],key,'#'+str(number),person] for x in s['projects'] for number,key,person in x['pending']]
    owner.extend([['总部','—','#'+str(n),'Commander'] for n in s['hq_decisions']])
    for row in s['cross']:
        if row['phase'] in ('待确认协议','待CEO验收'):owner.append(['总部',row['key'],row['phase'],'Commander'])
    date=s['as_of'][:10]
    title=f'公司{name} · {date}'
    flags=sum(len(risks(x['evidence'])) for x in s['projects'])
    due=sum(x['evidence']['items']['owner'] for x in s['projects'])+len(s['hq_decisions'])
    summary=f"本次覆盖 {len(s['projects'])} 个项目，{len(cross)} 张跨项目总单，{due} 个 Item 等待CEO，{flags} 项需复核。"
    parts=['# '+title,summary,method(s,days),'## 待我决定',d.table(['项目','业务编号','Item 或阶段','负责人'],owner,'当前没有待决事项。'),
           *overview(s,days),'## 跨项目协作',d.table(['编号','类型','阶段','参与项目'],cross,'当前没有跨项目协作单。'),
           *business(s,days),'[[CEO经营总看板]] · [[自动报告目录]]']
    return ROOT_REPORT+name+'/'+date+'-'+name+'.md','\n\n'.join(parts)+'\n',summary

def archive(s,kinds):
    folder=a.ROOT/a.COMPANY['hq']
    ledger=a.runtime()/'managed/reports.json'
    prior=a.read(ledger) if ledger.exists() else {}
    tracked=prior.copy()
    edits={}; info=[]
    index=ROOT_REPORT+'自动报告目录.md'
    def put(rel,body):
        file=a.safe(folder/rel)
        a.check(file.is_relative_to(folder/ROOT_REPORT) and storage.fingerprint(file)==prior.get(rel),'报告已有手工更改或未登记，已停止 '+rel)
        edits[file]=(prior.get(rel),body)
        tracked[rel]=a.digest(body.encode())
    for k in kinds:
        rel,body,summary=report(s,k)
        put(rel,body);info.append((rel,summary))
    lines=['# 自动报告目录','[[CEO经营总看板]] · [[报告索引]]','日报按当天、周报按最近七个自然日汇总。文件名日期为生成日。']
    for name,_ in KINDS.values():
        pages=sorted((k for k in tracked if k.startswith(ROOT_REPORT+name+'/')),reverse=True)
        lines.extend(['## '+name,'\n'.join('- [['+r[:-3]+'|'+r.split('/')[-1][:-3]+']]' for r in pages) or '暂无记录。'])
    put(index,'\n\n'.join(lines)+'\n')
    edits[ledger]=(storage.fingerprint(ledger),a.dump(tracked))
    return edits,info

def verify_reports():
    ledger=a.runtime()/'managed/reports.json'
    if ledger.exists():
        for rel,sha in a.read(ledger).items():
            target=a.safe(a.ROOT/a.COMPANY['hq']/rel)
            a.check(target.is_relative_to(a.ROOT/a.COMPANY['hq']/ROOT_REPORT) and storage.fingerprint(target)==sha,'报告变动，请核对 '+rel)

def publish(ids,kinds,actor=''):
    with a.lock(a.runtime()/'sync.lock'):
        edits,s=d.plan(ids,actor=actor)
        notes,info=archive(s,kinds)
        storage.commit({**edits,**notes})
        for rel,summary in info:print(rel,summary)
        print(portfolio(s) if not kinds else report(s,kinds[0])[1])

def inspect(code,ids,actor='',days=7):
    p=a.PROJECTS[code]
    a.check(actor in ('',p['lead']),'巡检范围与身份不符')
    a.roster(ids,actor)
    at=a.now()
    rows={n:d.business_items(n,ids) for n in p['members']}
    obs=src.observe(p,at,rows,src.github(p,at,src.settings()))
    work,queue=d.tasks(p,ids,rows)
    a.roster(ids,actor)
    print(inspection(p,obs,at,days))
    print('待验收',work['pending_review'],'异常主单',work['invalid'],'待决定编号',['#'+str(i)+' '+k for i,k,n in queue])

def job(name):
    bind=a.binding();ids=bind['ids']
    info=scheduler.render(bind)[name]
    op=info['action'];who=info['owner']
    a.check(info['native']['enabled'] and scheduler.project(scheduler.manifest()[name])==info['native'],'该计划处于暂停状态或配置未应用')
    a.roster(ids,who)
    if op in KINDS:publish(ids,[op],who)
    elif op=='sync':
        with a.lock(a.runtime()/'sync.lock'):
            d.sync(ids,actor=who)
        import models
        models.monitor()
    elif op in scheduler.LOCAL:inspect(info['code'],ids,who,1 if op=='digest' else 7)
    else:raise ValueError('此任务使用原生技能')

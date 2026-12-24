"""Bounded read-only GitHub metadata, Orca Items and Obsidian evidence. No raw bodies."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from urllib.parse import urlencode
from pathlib import Path
import os, subprocess, json, re, shutil
import api as a

def settings():
    cfg=a.read(a.BASE/'sources.json')
    gh=cfg['github']; scan=cfg['inspection']
    a.check(gh['host']=='github.com' and 1<=gh['max_pages']<=50 and 1<=gh['workers']<=6 and
            1<=gh['timeout_seconds']<=60 and 1<=scan['limit']<=50 and 1<=scan['stale_hours']<=720,'外部来源配置错误')
    return cfg

def stamp(value):
    if value is None or value=='':return None
    if type(value) in (float,int):
        return datetime.fromtimestamp(value/(1000 if abs(value)>10**11 else 1),tz=a.TZ)
    result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    a.check(result.tzinfo is not None,'来源时间缺少时区')
    return result.astimezone(a.TZ)

def window(at,days):
    return (at-timedelta(days=days-1)).replace(hour=0,minute=0,second=0,microsecond=0)

def iso(t):
    return t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

class Missing(ValueError):pass

def get(route,gh):
    exe=shutil.which('gh') or '/opt/homebrew/bin/gh'
    try:
        result=subprocess.run([exe,'api','--hostname',gh['host'],'--method','GET',route],
            env={**os.environ,'GH_PROMPT_DISABLED':'1','GH_NO_UPDATE_NOTIFIER':'1'},stdin=subprocess.DEVNULL,
            capture_output=True,text=True,timeout=gh['timeout_seconds'])
    except (OSError,subprocess.TimeoutExpired) as err:
        raise Missing('CLI 不可用或超时') from err
    if result.returncode:
        code=re.search(r'HTTP (\d{3})',result.stderr)
        raise Missing('HTTP '+code[1] if code else '未取得响应，核对登录或网络')
    try:return json.loads(result.stdout)
    except ValueError as err:raise Missing('响应格式异常') from err

def pages(repo,path,gh,query=None,field=None,stop_before=None):
    rows=[];seen=set()
    for page in range(1,gh['max_pages']+1):
        params=dict(query or {},per_page=100,page=page)
        data=get('repos/'+repo+'/'+path+'?'+urlencode(params),gh)
        part=data[field] if field else data
        if not isinstance(part,list):raise Missing('返回格式异常')
        for row in part:
            key=row['sha'] if path=='commits' else row['id']
            if key in seen:raise Missing('分页发生变化，请重试')
            seen.add(key)
            if stop_before and stamp(row['updated_at'])<stop_before:return rows
            rows.append(row)
        if len(part)<100:return rows
    raise Missing('超过分页上限，未作为完整统计')

def number(row):
    n=row['number']
    a.check(type(n)==int and n>0,'编号异常')
    return n

def days_of(times,start,at):
    out={}
    for t in times:
        if t and start<=t<=at:
            k=t.date().isoformat()
            out[k]=out.get(k,0)+1
    return out

def github(p,at,config):
    gh=config['github']; repo=p['repo']; limit=config['inspection']['limit']
    start=window(at,7)
    data={'repo':repo,'problems':[]}
    def collect(label,fn):
        try:return fn()
        except (KeyError,TypeError,ValueError,IndexError,OverflowError,AttributeError,OSError) as exc:
            data['problems'].append(label+' · '+(str(exc) if isinstance(exc,Missing) else '响应字段异常'))
            return None
    def identity():
        meta=get('repos/'+repo,gh)
        pinned=gh['repo_ids'].get(repo)
        if (meta['full_name'].casefold()!=repo.casefold() or meta['visibility']!=p['visibility'] or
            (pinned is not None and str(meta['id'])!=pinned)):raise Missing('仓库身份或可见性变化')
        branch=meta['default_branch']
        if not isinstance(branch,str) or not branch:raise Missing('默认分支缺失')
        return branch
    branch=collect('仓库',identity)
    if not branch:return data
    data['branch']=re.sub(r'[^\w./-]','_',branch)[:85]
    def issues():
        opened=pages(repo,'issues',gh,{'state':'open'})
        actual=[r for r in opened if 'pull_request' not in r]
        return dict(open=len(actual),numbers=[number(r) for r in actual[:limit]],
                    stale=sum(stamp(r['updated_at'])<at-timedelta(days=7) for r in actual),
                    unassigned=sum(not r.get('assignees') for r in actual))
    def changes():
        rows=pages(repo,'issues',gh,{'state':'all','since':iso(start)})
        issues=[r for r in rows if 'pull_request' not in r]
        return dict(new=days_of((stamp(i['created_at']) for i in issues),start,at),
                    closed=days_of((stamp(i.get('closed_at')) for i in issues),start,at),
                    opened_pr=days_of((stamp(i['created_at']) for i in rows if 'pull_request' in i),start,at))
    current_heads=set()
    def pulls():
        rows=pages(repo,'pulls',gh,{'state':'open'})
        current_heads.update(r['head']['sha'] for r in rows)
        current_heads.update(r['merge_commit_sha'] for r in rows if r.get('merge_commit_sha'))
        requests=[number(i) for i in rows if not i.get('draft') and (i.get('requested_reviewers') or i.get('requested_teams'))]
        stale=[number(i) for i in rows if at-stamp(i['updated_at'])>=timedelta(hours=config['inspection']['stale_hours'])]
        return dict(open=len(rows),numbers=[number(r) for r in rows[:limit]],draft=sum(bool(i.get('draft')) for i in rows),
                    requested=len(requests),review=requests[:limit],
                    stale=len(stale),stale_ids=stale[:limit])
    def merges():
        rows=pages(repo,'pulls',gh,{'state':'closed','sort':'updated','direction':'desc'},stop_before=start)
        return days_of((stamp(r.get('merged_at')) for r in rows),start,at)
    def commits():
        rows=pages(repo,'commits',gh,{'sha':branch,'since':iso(start),'until':iso(at)})
        return days_of((stamp(r['commit']['committer']['date']) for r in rows),start,at)
    def runs():
        from urllib.parse import quote
        head=get('repos/'+repo+'/git/ref/heads/'+quote(branch,safe='/'),gh)['object']['sha']
        if not re.fullmatch('[a-fA-F0-9]{40,64}',head) or data.get('pulls') is None:raise Missing('无法定位当前提交')
        # Only workflows tied to a current branch or open PR revision are actionable.
        result=get('repos/'+repo+'/actions/runs?per_page=100',gh)
        all_runs=result['workflow_runs']
        latest={};older=set()
        for row in sorted(all_runs,key=lambda r:stamp(r['created_at']),reverse=True):
            sha=row.get('head_sha')
            if sha not in current_heads and not (sha==head and row['head_branch']==branch):
                if row.get('conclusion')=='failure':older.add(row['id'])
                continue
            latest.setdefault((row['workflow_id'],row['head_branch'],sha,row.get('event')),row)
        failed=[]; pending=0; main_failed=0
        for row in latest.values():
            if row['status']!='completed':pending+=1
            elif row.get('conclusion') in ('failure','timed_out','action_required','startup_failure'):
                a.check(type(row['id'])==int,'CI 编号异常')
                failed.append(row['id'])
                main_failed+=int(row['head_branch']==branch and row.get('head_sha')==head)
        return dict(sample=len(all_runs),matched=len(latest),head_seen=any(x.get('head_sha')==head and x['head_branch']==branch for x in latest.values()),older_failed=len(older),truncated=result['total_count']>len(all_runs),pending=pending,
                    failed=len(failed),failed_main=main_failed,ids=failed[:limit])
    def release():
        obj=get('repos/'+repo+'/releases/latest',gh)
        return dict(tag=re.sub(r'[^\w.+/-]','_',obj['tag_name'])[:80],date=stamp(obj['published_at']).date().isoformat())
    for key,label,fn in [('issues','Issue',issues),('pulls','PR',pulls),('changes','议题变化',changes),
                         ('merges','合并',merges),('commits','提交',commits),('ci','Actions',runs)]:
        data[key]=collect(label,fn)
    if p['visibility']=='public':
        def latest():
            try:return release()
            except Missing as e:
                if str(e)=='HTTP 404':return {}
                raise
        data['release']=collect('Release',latest)
    return data

def all_github(projects,at):
    cfg=settings()
    with ThreadPoolExecutor(max_workers=cfg['github']['workers']) as pool:
        return dict(zip(projects,pool.map(lambda p:github(p,at,cfg),projects.values())))

def obsidian(p,at):
    folder=a.safe(a.ROOT/p['vault'])
    paths=['00-项目中心/项目首页.md','01-项目资料/项目档案.md','02-产品与研发/验证与发布.md','03-协作记录/决策日志.md']
    paths.append('04-开源协作/维护与发布.md' if p['visibility']=='public' else '04-经营数据/指标口径.md')
    issues=[];count=0;dated=[]
    for rel in paths:
        try:
            note=a.safe(folder/rel)
            if not note.is_file() or note.stat().st_size>2_000_000:raise ValueError()
            body=note.read_text(encoding='utf-8-sig')
            if not body.strip():raise ValueError()
            count+=1
            if rel.startswith('03-'):
                for match in re.finditer(r'^\|\s*(\d{4}-\d\d-\d\d)\s*\|',body,re.M):
                    try:dated.append(datetime.strptime(match[1],'%Y-%m-%d').replace(tzinfo=a.TZ))
                    except ValueError:issues.append('决策日期异常')
        except (OSError,ValueError):issues.append('知识库未读到 '+Path(rel).stem)
    return dict(checked=count,expected=len(paths),problems=issues,
                decisions=days_of(dated,window(at,7),at) if not any('决策' in x for x in issues) else None)

def items(p,cache,at):
    rows=[r for name in p['members'] for r in cache[name]]
    limits=settings()['inspection']
    open_rows=[r for r in rows if r['status'] in a.OPEN or r['status']=='needs_you']
    stale=[];changed=[];unknown=0
    for row in rows:
        try:t=stamp(row.get('updatedAt'))
        except (ValueError,TypeError,OverflowError,OSError):t=None
        if not t:unknown+=1;continue
        changed.append(t)
        if row['status'] in a.OPEN and not a.owner_wait(row) and at-t>=timedelta(hours=limits['stale_hours']):
            stale.append(row['number'])
    return dict(total=len(rows),open=len(open_rows),waiting=sum(r['status']=='waiting' for r in open_rows),
                owner=sum(a.owner_wait(r) for r in open_rows),stale=len(stale),stale_ids=sorted(stale)[:limits['limit']],
                unknown=unknown,changed=days_of(changed,window(at,7),at))

def observe(p,at,cache,remote):
    return dict(github=remote,obsidian=obsidian(p,at),items=items(p,cache,at))

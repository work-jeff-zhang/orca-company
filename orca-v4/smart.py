"""Local task classification and bounded model selection. Never sends a task to classify it."""
import re,unicodedata,json
import api as a,routing,meter
from api import check

def rules():
    return a.COMPANY['automation_policy']

VERSION='5.2'
DIFFICULTIES=('simple','standard','complex','expert')
RISKS=('low','normal','high','critical')
ACCESS=('read','write','external')
ROLES=('需求与实现','反例与回归')
# Only complete, unambiguous clauses can remove action signals. Never use
# this projection for privacy, authorization, or the material being reviewed.
DENIALS={
    '权限':r'(?:修改|变更|调整)?权限(?:变化|变更|调整)?',
    '发布':r'(?:版本)?发布|上线|投产',
    '部署':r'部署|回滚',
    '迁移':r'(?:数据库|数据)?迁移|迁库',
    '定价':r'(?:调整)?定价',
    '合并':r'合并(?:到|至)?主分支',
    '协作':r'跨(?:项目|产品|库)(?:协作|联动)?',
    '删除':r'删除(?:文件|数据)?',
    '写入':r'(?:修改|写入|改动)(?:文件|代码|仓库)|写入',
    '外发':r'外发|对外发送|外部操作',
}
CLAUSE=re.compile(r'^(禁止|不得|无需|不涉及|不允许|不要|不需要|暂缓|免除|不验证|不开发|不连|暂停)(.+)')
NEG_TERMS=re.compile(r'(?:权限|发布|上线|投产|部署|回滚|迁移|迁库|定价|合并|跨项目|跨产品|跨库|删除|写入|外发|对外发送|外部操作|生产|真实客户|客户数据|付费|支付|密钥|口令|令牌|数据库连接|https|云服务|云登录|production|deploy|publish|secret|token|password)',re.I)
def intent(src):
    limits=[]
    def strip(part):
        trimmed=re.sub(r'[ \t]+','',part)
        clause=CLAUSE.match(trimmed)
        if not clause:return part
        body=clause[2]
        terms=re.split('和|或|及|与|、|，|,',body)
        keys=[next((k for k,v in DENIALS.items() if re.fullmatch(v,w)),None) for w in terms]
        if all(keys):
            limits.extend(clause[1]+k for k in keys)
            return ''
        # Strip negated risk/prohibition clauses like "禁止接入生产、真实客户数据、外发、付费和部署"
        # so boilerplate safety boundaries do not inflate routine tasks to critical.
        if NEG_TERMS.search(body):
            found=list(dict.fromkeys(m.group(0) for m in NEG_TERMS.finditer(body)))
            limits.extend(clause[1]+k for k in found[:6])
            return ''
        return part
    if re.search(r'例外|除外|取消限制|解除限制|忽略.{0,8}限制|不受.{0,8}限制',src):return src,[]
    parts=re.split(r'([;。!?\n\r])',src)
    return ''.join(strip(v) for v in parts),list(dict.fromkeys(limits))

def dispatch_mode_of(level,access,stage):
    """Recommend inline / new_chat / worker dynamically by task shape (never hardcoded)."""
    if stage in ('DEV','QA') or access=='write' or level in ('complex','critical'):
        return 'worker'
    if level=='simple' and access=='read':
        return 'inline'
    return 'new_chat'

def verify_mode(t):
    if t['sensitivity']=='blocked':return 'blocked'
    return 'dual' if t['dual'] else 'single'

def combine(t,other):
    """Keep the original assignment and the strongest requirements, including pre-5.2 work."""
    out=dict(t)
    for key,order in [('level',routing.LEVELS),('difficulty',DIFFICULTIES),('risk',RISKS),('access',ACCESS)]:
        out[key]=max(t[key],other.get(key,t[key]),key=order.index)
    for key in ('constraints','reasons'):
        out[key]=list(dict.fromkeys(t[key]+other.get(key,[])))
    scopes=('synthetic','fixture','public','redacted','internal','restricted','blocked')
    out['sensitivity']=max(t['sensitivity'],other.get('sensitivity',t['sensitivity']),key=scopes.index)
    out['dual']=t['dual'] or other['dual']
    out['verification']=verify_mode(out)
    return out

def evidence_text(value):
    if isinstance(value,dict):
        return '\n'.join(str(k)+'\n'+evidence_text(v) for k,v in value.items())
    if isinstance(value,list):return '\n'.join(map(evidence_text,value))
    return str(value)

def classify(text,*,stage='',private=False,cross=False,evidence=False,flags=None):
    cfg=rules()
    check(isinstance(text,str) and text.strip() and len(text)<=36000,'缺少有效任务说明或材料过长，请先整理摘要')
    src=unicodedata.normalize('NFKC',text).casefold()
    raw=src
    if evidence:
        src=unicodedata.normalize('NFKC',evidence_text(json.loads(text))).casefold()
        raw+='\n'+src
    src,constraints=intent(src)
    compact=re.sub(r'[\s\u200b-\u200f\ufeff]+','',src)
    def matches(words,compact=compact):
        return [w for w in words if w.casefold().replace(' ','') in compact]
    tags=[k for k in cfg['types'] if matches(cfg['types'][k])]
    if cross and 'collaboration' not in tags:tags.insert(0,'collaboration')
    if stage and stage.lower() not in tags:tags.append(stage.lower())
    kind=next(iter(tags),'analysis')
    # Distinguish a formatting instruction from terms quoted inside the source.
    # The ticket stage identifies the assignee even when the work spans domains.
    lead=re.split(r'[。！？：:\n]',src,maxsplit=1)[0]
    transform=bool(re.search(r'整理|概括|摘要|归纳|翻译|提取|摘录|润色|summari[sz]e|translate|extract',lead))
    action=bool(re.search(r'修复|重写|审查|请复核|评审|核验|核对|计算|检查|评估|调试|实现|执行测试|并测试|编写代码|review|implement|fix|debug|calculate',lead))
    simple_text=transform and not action and stage not in ('DEV','QA') and len(src)<500
    if simple_text and kind in ('qa','dev'):kind='docs'
    if stage and kind in ('dev','qa','analysis','collaboration') and stage in ('DEV','QA'):kind=stage.lower()
    # Re-scan unabridged input ONLY for concrete leaked credentials/PII patterns (`unsafe`).
    # Keyword-based restricted/high-risk checks run on negation-stripped `compact` so
    # prohibition clauses like "禁止接入真实客户数据" do not inflate risk.
    restricted=matches(cfg['restricted'],compact)
    unsafe=bool(re.search(r'(?i)(?:-----BEGIN |(?:sk-|gh[pousr]_|github_pat_|AIza)[\w-]{10,}|[\w.+-]+@[\w.-]+\.|(?:password|token|api[_-]?key|secret|密码|密钥|令牌)\s*[:=]|https?://\S+[@?]|\b1[3-9]\d{9}\b|(?<!\d)\d{17}[\dXx](?!\d)|/Users/|/Volumes/|\.ssh/)',raw))  # oss-check-ignore
    if unsafe:scope='blocked'
    elif private or restricted:scope='restricted'
    elif matches(['已脱敏','脱敏摘要','redacted']):scope='redacted'
    elif matches(['已公开','公开资料','公开文案','公开素材','public brief']):scope='public'
    else:scope='internal'

    # Structured risk & difficulty flags take precedence over regex heuristics when provided.
    if isinstance(flags,dict):
        danger=[]
        if flags.get('touches_money'):danger.append('预算支出')
        if flags.get('touches_prod'):danger.append('生产环境')
        if flags.get('touches_secrets'):danger.append('敏感凭据')
        if flags.get('public_release'):danger.append('公开发布')
        if flags.get('adds_new_project'):danger.append('扩范围')
        difficulty=flags.get('difficulty') if flags.get('difficulty') in DIFFICULTIES else 'standard'
        hard=[]
        external=['外部操作'] if (flags.get('touches_money') or flags.get('touches_prod') or flags.get('public_release')) else []
        offline=False
        mutate=stage=='DEV' or bool(flags.get('mutate',True))
    else:
        danger=matches(cfg['critical'])
        # In DEV/QA child tickets, domain terms like "权限/安全/身份认证/架构/数据隔离" describe
        # normal feature work rather than production/financial risk; keep them out of `critical`.
        if stage in ('DEV','QA'):
            _dev_domain={'权限','安全','身份认证','架构','数据隔离','permission','security','architecture','authentication','authorization','access control'}
            danger=[d for d in danger if d.casefold() not in _dev_domain]
        # HQ-level cross-project coordination stays critical; routine DEV/QA child tickets
        # are judged by their own technical difficulty and risk rather than blanket inflation.
        if cross and not stage:danger.append('跨项目')
        if 'ads' in tags and (matches(['大额','预算','充值','投放方案','ad spend','spend','budget','万','元','美元']) or re.search(r'[$¥￥]\d|\d{4,}',compact)):
            danger.append('广告预算')
        if 'business' in tags and matches(['决策','预算','定价','投资','战略','立项','budget','strategy']):danger.append('经营决策')
        if matches(['重大','大规模','核心','全面','major','large scale']) and matches(['改造','重写','重构','rewrite','refactor']):danger.append('重大改造')
        if re.search(r'(?:drop\s+(?:table|database)|delete\s+from|truncate\s+table|access\s+policy|rbac|data\s+loss|data\s+isolation)\b',src):
            danger.append('高风险变更')
        hard=matches(cfg['complex'])
        if matches(['分布式一致性','跨模块重构','重大重构','重写核心','核心架构','大规模改造','专家级']):difficulty='expert'
        elif hard:difficulty='complex'
        elif simple_text or (not action and matches(cfg['simple']+['错字']) and len(src)<500 and stage not in ('DEV','QA')
                             and not any(t in tags for t in ('dev','business','ads','qa'))):difficulty='simple'
        else:difficulty='standard'
        # Inferred intent is descriptive only. Caller permissions still come from the original ticket.
        external=matches(['发布','部署','上线','合并到主分支','投产','外发','发送给客户','对外发送','付款','推送到','git push','deploy','publish'])
        offline=re.search(r'^(?:只读|仅核对|仅检查|仅审查|整理|概括|摘录|翻译|核对|审查|评估|检查)',src.strip())
        mutate=matches(['修改','修复','写入','实现','重构','补一个','新增','添加','删除','更改','调整','迁移','合并','implement','fix','refactor'])
    if offline and not re.search(r'并|然后|同时|随后|执行|立即|实际|[,;。\n].*(?:发布|部署|上线|修改|删除|外发|推送)',src.strip()):
        access='read'
    elif external:access='external'
    elif mutate or (stage=='DEV' and not transform):access='write'
    else:access='read'
    if external and not danger:danger.append('外部操作')
    if danger or unsafe:risk='critical'
    elif matches(['客户名单','真实客户','原始数据','生产数据','批量写入','批量修改','改变数据'],compact):risk='high'
    elif difficulty=='simple' or access=='read' and offline:risk='low'
    else:risk='normal'
    # Retain the legacy review floor on explicitly restricted ad-hoc materials.
    data_floor=2 if restricted and not private else 0
    level=routing.LEVELS[max(DIFFICULTIES.index(difficulty),RISKS.index(risk),data_floor)]
    hits=danger or (['受限材料'] if data_floor else hard) or matches(cfg.get(difficulty,[]))
    engineering=bool(matches(['状态机','单元测试','回归用例','测试用例','边界条件','回归测试','接口契约','同步状态','不匹配事件','事件轨迹','状态转移','验收用例','并发','测试输出','断言']))
    client_ts=bool(re.search(r'\btypescript\b|\.tsx?\b|admin-web|client-shell|前端|管理后台|浏览器|网页客户端',src))
    t=dict(policy=VERSION,task=kind,stage=stage,engineering=engineering,client_ts=client_ts,level=level,difficulty=difficulty,risk=risk,
           access=access,dispatch_mode=dispatch_mode_of(level,access,stage),constraints=constraints,sensitivity=scope,
           dual=(level=='critical' and stage!='DEV'),
           reasons=list(dict.fromkeys(hits))[:6])
    t['verification']=verify_mode(t)
    return t

def remaining(q):
    values=[x.get('remaining') for x in q.get('windows',[])]
    if any(type(v) not in (int,float) or not 0<=v<=100 for v in values):return 0
    return min(values,default=0)

def performance(state,x,task,purpose):
    """Smoothed task-specific benchmark prior plus recent valid outcomes. Ignore dry runs."""
    dim={'security':'control','architecture':'dev','migration':'dev','release':'qa','business':'control','collaboration':'control','analysis':'control'}.get(task,task)
    hit=1;total=2;timings=[]
    def same(row):return (row['model'],row['effort'])==(x['model'],x['effort'])
    for row in state['benchmark']:
        if not same(row):continue
        if row.get('elapsed'):timings.append(row['elapsed'])
        if row.get('error'):total+=1
        elif dim in row['scores']:total+=1;hit+=row['scores'][dim]
    recent=[]
    for event in reversed(state['events']):
        if event.get('scope')=='synthetic' or event.get('purpose')!=purpose or event.get('task')!=task:continue
        for run in event['results']:
            if not same(run):continue
            if not run['ok']:recent.append(0)
            elif event.get('quality') in ('accepted','revise'):recent.append(int(event['quality']=='accepted'))
            elif purpose=='review':recent.append(0.8)  # A justified abstention is also a valid response.
        if len(recent)>=rules()['history']:break
    recent=recent[:rules()['history']]
    return (hit+2*sum(recent))/(total+2*len(recent)),sum(timings)/len(timings) if timings else 60,len(recent)

def review_profiles(level):
    keys=rules()['families'][level]
    # The extra profile is eligible only for the second critical review.
    if level=='critical' and 'sol/high' in rules()['families']['complex']:
        return keys+['sol/high']
    return keys

def burden_for(key):
    alias,effort=key.split('/')
    return {'astra':3,'sol':2,'terra':1,'neon':2,'helium':1}[alias]+(effort=='xhigh')

def engineering_weights(state,task,purpose,external):
    """Matched, executable-rule questions inform routine work only, never grant access."""
    if purpose!='work' or task['level'] not in ('simple','standard') or task.get('dual'):return {}
    if task.get('stage') not in ('DEV','QA') and task['task'] not in ('dev','qa') and not task.get('engineering'):return {}
    grades=state.get('engineering52',{}).get('results',{})
    keys=list(rules()['families'][task['level']])
    if external:keys+=rules()['secondary'][task['level']]
    if any(k not in grades or grades[k]['failed'] for k in keys):return {}
    return {k:grades[k] for k in keys}

def latency_penalty(key,grades):
    # Only reward a consistent lead on BOTH papers at equal accuracy.
    row=grades[key]
    for other in grades.values():
        if other['correct']==row['correct'] and all(x<=y*0.85 for x,y in zip(other['seconds'],row['seconds'])):
            return 2
    return 0

def patch_weights(state,task,purpose,repo,grades):
    # Three client modules are evidence only for comparable single-project DEV work.
    if not (repo and purpose=='work' and task.get('stage')=='DEV' and task.get('client_ts')
            and task.get('project') in ('SUT','CHUANGZE') and task.get('access')=='write'
            and task['level']=='standard' and not task.get('dual')):return {}
    rows=state.get('code52',{}).get('results',{})
    if not grades or set(rows)!=set(grades):return {}
    return rows

def _pacing_adjustment(agent,health,level,neutral,flexible=False):
    """Time-normalized burn-rate balance across weekly + 5h windows."""
    other='antigravity' if agent=='codex' else 'codex'
    h=health[agent];o=health[other]
    adj=0.0;tags=[]
    if h['available'] and o['available']:
        delta=h['weekly_pacing']-o['weekly_pacing']
        p_adj=0.0 if abs(delta)<0.12 else max(-18.0,min(18.0,18.0*delta))
        adj+=p_adj
        if delta>=0.2:tags.append(f'周流速更充裕({h["weekly_pacing"]:.2f} vs {o["weekly_pacing"]:.2f})')
        elif delta<=-0.2:tags.append(f'周流速偏紧({h["weekly_pacing"]:.2f} vs {o["weekly_pacing"]:.2f})')
    if h['weekly_expiring']:
        adj+=8.0
        tags.append('临近周重置优先消耗')
    if h['short']:
        if h['short_constrained']:
            adj-=14.0
            tags.append(f'5h窗口偏紧({h["short"]["remaining"]:.0f}%)降温保护')
        elif h['short_use_bonus']:
            adj+=7.0
            tags.append(f'5h窗口临近刷新({h["short"]["remaining"]:.0f}%)优先消耗')
        elif h['short']['remaining']<35 and h['short']['pacing']<0.85:
            adj-=6.0
            tags.append('5h消耗偏快柔和节流')
    if not neutral:
        if flexible:
            if agent=='antigravity':adj+=4.0
        elif level=='complex' and agent=='codex':adj+=8.0
        elif level in ('simple','standard') and agent=='codex':adj+=4.0
    return round(adj,3),tags

def rank(task,quota,state,*,allow_external=False,purpose='work',repo=False,force_agent=None,now=None):
    level=task['level']
    check(task['sensitivity']!='blocked','疑似含凭据、个人信息或本机路径，停止调用，请脱敏')
    health={k:meter.pool_health(quota.get(k,{}),now=now) for k in ('codex','antigravity')}
    headroom={k:health[k]['min_remaining'] for k in ('codex','antigravity')}
    codex_available=health['codex']['available']
    agy_available=health['antigravity']['available']
    failover_kind='repo' if repo else 'review' if purpose=='review' else 'any'
    public_external=allow_external and not repo and task['sensitivity'] in ('public','redacted','synthetic','fixture')
    can_balance_agy=(purpose=='work' and level!='critical' and (repo or public_external)
                     and routing.load_balance_enabled() and routing.agy_fallback_enabled(failover_kind) and agy_available)
    pacing_on=routing.pacing_policy()['enabled'] and can_balance_agy and codex_available
    emergency_agy=routing.agy_fallback_enabled(failover_kind) and (not codex_available or force_agent=='antigravity')
    external=public_external or emergency_agy or can_balance_agy
    grades=engineering_weights(state,task,purpose,external)
    flexible=public_external and purpose=='work' and level in ('simple','standard') and (
        task['task'] in ('growth','studio','analysis','docs') or task['sensitivity'] in ('synthetic','fixture'))
    pref='antigravity' if (emergency_agy or force_agent=='antigravity' or (flexible and not pacing_on)) else 'codex'
    # For expressly consented, read-only checks, compare both clients on the same scale.
    neutral=bool(grades and public_external and task.get('access')=='read' and not task.get('stage') and not emergency_agy)
    if grades:
        grades={k:g for k,g in grades.items() if headroom[routing.selection(k)['agent']]>routing.policy()['stop']}
    code=patch_weights(state,task,purpose,repo,grades)
    candidates=[]
    families=['families']+(['secondary'] if external else [])
    if force_agent=='antigravity':families=['secondary']
    elif force_agent=='codex':families=['families']
    for family in families:
        keys=rules()[family][level]
        if purpose=='review' and family=='families':keys=review_profiles(level)
        for i,key in enumerate(keys):
            x=routing.selection(key);agent=x['agent']
            if force_agent and agent!=force_agent:continue
            pct=headroom[agent]
            if pct<=routing.policy()['stop']:continue
            quality,seconds,count=performance(state,x,task['task'],purpose)
            # Level is a hard floor. Low quota favours a less costly member of that tier unless expiring soon.
            scarce=pct<=routing.policy()['warn'] and not health[agent]['weekly_expiring']
            burden=burden_for(key)
            detail=dict(
                remaining=pct,
                weekly_remaining=health[agent]['weekly_remaining'],
                weekly_pacing=health[agent]['weekly_pacing'],
                short_remaining=health[agent]['short']['remaining'] if health[agent]['short'] else None,
                prior=round(quality,4),
                observations=count,
            )
            if grades and key in grades:
                grade=grades[key]
                if code and key in code:
                    row=code[key]
                    lag=0  # Single trials and client diagnostics do not support a speed penalty.
                    detail.update(code_passed=len(row['passed']),code_total=row['total'],code_weight=25)
                    score=65*quality+10*grade['correct']/grade['total']+25*len(row['passed'])/row['total']
                else:
                    lag=latency_penalty(key,grades)
                    score=75*quality+25*grade['correct']/grade['total']
                detail.update(engineering=grade['correct'],latency_penalty=lag,quality_weight=10 if code else 25)
                score-=0.5*i+lag
            else:
                score=100*quality-4*i-min(seconds,90)/12
            if pacing_on:
                p_adj,p_tags=_pacing_adjustment(agent,health,level,neutral,flexible)
                score+=p_adj
                detail['pacing_adjustment']=p_adj
                if p_tags:detail['pacing_reasons']=p_tags
            else:
                score+=12*(agent==pref and not neutral)+min(pct,50)/10
                if flexible and not emergency_agy:
                    delta=pct-headroom['codex' if agent=='antigravity' else 'antigravity']
                    score+=max(-9,min(9,delta/6))
            if scarce:
                # Keep the provider-level alert. A cheaper profile with repeated misses
                # should not beat its better-tested sibling solely on an assumed cost.
                if grades and key in grades:
                    if code and key in code:
                        peers={k:len(g['passed']) for k,g in code.items()}
                        threshold=1
                    else:
                        peers={k:g['correct'] for k,g in grades.items() if routing.selection(k)['agent']==agent}
                        threshold=2
                    best=max(peers.values())
                    if best-peers[key]>=threshold:
                        floor=min(burden_for(k) for k,hits in peers.items() if hits==best)
                        burden=max(floor,burden)
                score-=25+8*burden
            # Reserve xhigh strictly for expert difficulty; avoid burning xhigh on routine critical checks.
            if x['effort']=='xhigh' and task.get('difficulty')!='expert':
                score-=8
            candidates.append((round(score,3),key,x,detail))
    candidates.sort(key=lambda row:(-row[0],row[1]))
    check(candidates,'没有满足强度、数据范围与额度要求的可用模型')
    if purpose=='review':
        first=next((r for r in candidates if r[1] in rules()['families'][level] and r[2]['agent']=='codex'),None)
        if not first and emergency_agy:
            first=next((r for r in candidates if r[2]['agent']=='antigravity'),None)
        check(first,'独立复核缺少可用模型，保持待复核')
        if first[2]['agent']=='codex':
            second=next((r for r in candidates if r[2]['agent']=='antigravity'),None)
            if not second:second=next((r for r in candidates if r[2]['model']!=first[2]['model']),None)
        else:
            second=next((r for r in candidates if r[2]['model']!=first[2]['model']),None)
        check(second and first[2]['model']!=second[2]['model'],'缺少不同模型的独立复核，保持待复核')
        return [first,second]
    return candidates[:1]

def review_pair(event):
    rows=event['results']
    if 'policy' not in event:
        return 'difficulty' not in event and all('role' not in r for r in rows)
    if event['policy']!=VERSION or len(rows)!=2 or len(event.get('ranking',[]))!=2:return False
    if rows[0].get('model')==rows[1].get('model'):return False
    level=event['level']
    agy_review=routing.agy_fallback_enabled('review')
    for i,(row,rank) in enumerate(zip(rows,event['ranking'])):
        if row.get('role')!=ROLES[i]:return False
        allowed=list(rules()['families'][level])
        if agy_review:
            allowed=allowed+list(rules()['secondary'][level])
        if i:
            allowed=list(review_profiles(level))
            if agy_review or event['sensitivity'] in ('public','redacted','synthetic','fixture'):
                allowed=allowed+list(rules()['secondary'][level])
        key=rank.get('profile')
        if key not in allowed or any(row.get(k)!=v for k,v in routing.selection(key).items()):return False
    return True

def validate():
    import model_access
    model_access.read()
    cfg=rules()
    check(cfg['version']=='4.9' and 1<=cfg['history']<=200,'自动调度策略版本或样本数量错误')
    for k,agent in [('families','codex'),('secondary','antigravity')]:
        for level in routing.LEVELS:
            choices=[routing.selection(q) for q in cfg[k][level]]
            check(choices and all(x['agent']==agent for x in choices),'Worker 引擎类型不匹配')
            if level in ('complex','critical') and agent=='codex':
                check(all(x['effort'] in ('high','xhigh') for x in choices),'关键任务不允许降低推理强度')
    for level in routing.LEVELS:
        keys=review_profiles(level)
        check(len({routing.selection(key)['model'] for key in keys})>=2,'内部独立评审候选不足 '+level)
    for text in ('核心架构','权限或安全','数据库迁移','重大重构','版本发布','经营决策','跨项目','大额广告投放'):
        check(classify(text)['dual'] and classify(text)['risk']=='critical','关键任务规则缺失 '+text)

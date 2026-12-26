"""Owner decisions and dual-gate governance (Budget + Scope Expansion). Zero direct SQLite reads."""
import json,re,sys,subprocess,unicodedata
from datetime import datetime
from pathlib import Path
import api as a,project_meetings as pm,approvals,storage,smart
from api import check

def rules():return a.COMPANY['governance']
def home():return a.safe(a.runtime()/'business')
def board():return a.safe(a.ROOT/a.COMPANY['hq']/'00-公司管理中心/授权经营与预算.md')
def dataset(p):return a.safe(a.ROOT/p['data']/'mock'/'D1-v1.json')
def fixture(p):
    # No import from production, address book or personal calendars.
    if isinstance(p.get('d1_fixture'),dict):
        return p['d1_fixture']
    return dict(project=p['code'],version=1,level='D1',source='synthetic',
                scenarios=[{'id':'FAKE-01','status':'open'},{'id':'FAKE-02','status':'done'}])
def mock(p):
    x=a.read(dataset(p))
    check(x==fixture(p),'D1 数据集被修改，禁止混用未知样本')
    return x
def data_level(text,origin='unknown',verified=False):
    import federation
    txt=federation.instructions(text).casefold()
    if re.search(r'-----begin |(?:sk-|gh[pousr]_|github_pat_|aiza)[\w-]{10,}|(?:令牌|密钥|password|token|secret|api[-_ ]?key)\s*[:=]|\.ssh/|私钥|生产凭据|读取密钥',txt):return 'D4'
    if smart.classify(text)['sensitivity']=='blocked' or re.search(r'真实(?:日历|客户|定位|用户|健康|个人|数据|隐私)|通讯录|生产数据|原始病历|身份证号|原始轨迹|真实手机号|production data',txt):return 'D3'
    if re.search(r'真实.{0,5}(订单|记录|行程|样本|账号|账户|邮件|数据|联系方式|睡眠|跑步|日志)|客户原始|未脱敏|线上数据|生产库|私有日历|真实地址|原始个人|导入.{0,5}(通讯录|个人|定位|历史轨迹|病历)|rawpersonal|unredacted|livecustomer',re.sub(r'\s+','',txt)):return 'D3'
    if origin=='synthetic' and verified:return 'D1'
    if origin=='public' and verified:return 'D0'
    if origin=='sanitized' and verified:return 'D2'
    return 'D3'
def tier(text,level,*,spend=0,cross=False,shared=False,step=None):
    check(level in ('D0','D1','D2','D3','D4') and type(spend)==int and spend>=0,'数据或金额不明')
    if level=='D4':return 'BLOCK'
    import federation
    s=federation.instructions(text).casefold().replace(' ','')
    # Personal-company dual gate: only Budget/Spending, irreversible Prod/DB destruction,
    # or D3 personal/private data trigger L4. Routine product direction, dev branches, and
    # in-scope cross-project work flow without nagging approvals.
    if re.search(r'推广投放|广告投放|申请额度|新增支出|开通订阅|扣款|清空.{0,8}数据|删除.{0,6}仓库|导出隐私|realuserdata|credentials|productiondeployment',s):return 'L4'
    if level=='D3' or spend or step=='ADS' or re.search(r'收费|付费|购买|充值|预算|投放广告|支付|转账|真实生产|生产部署|部署到生产|删除生产|清空数据库|删库|绕过审批|生产环境|dropdatabase|deploytoprod|payment|purchase|budget',s):return 'L4'
    if cross:return 'L3' if shared else 'L2'
    return 'L2' if level=='D2' or not step else 'L1'

def _normalize_project_code(token):
    t=str(token or '').strip()
    if t in a.PROJECTS:return t
    low=t.casefold()
    for code,p in a.PROJECTS.items():
        if low in (code.casefold(),p['name'].casefold(),p['repo'].casefold()):
            return code
    return t

def check_scope_expansion(task_key,allowed_projects,requested_projects,*,objective='',impact=''):
    """Gate B: adding any project outside `allowed_projects` (esp. rust-embedded-idp)
    must pause for standalone assessment and explicit owner confirmation."""
    allowed={_normalize_project_code(x) for x in (allowed_projects or []) if x}
    requested={_normalize_project_code(x) for x in (requested_projects or []) if x}
    added=sorted(requested-allowed)
    if not added:
        return dict(blocked=False,task_key=task_key,allowed=sorted(allowed),added=[])
    names=[f"{c} ({a.PROJECTS[c]['name']})" if c in a.PROJECTS else c for c in added]
    return dict(
        blocked=True,
        gate='scope_expansion',
        task_key=task_key,
        allowed=sorted(allowed),
        added=added,
        assessment=dict(
            added_projects=names,
            objective=objective.strip() or '待补充：请说明为何必须改造新增项目及具体改造目标',
            impact=impact.strip() or '待补充：请说明影响面、风险与不改该项目的替代方案',
        ),
        message=f"扩范围门禁拦截：任务 {task_key} 原范围仅限 {sorted(allowed)}，新增项目 {', '.join(names)} 须单独评估并给出改造目标，经CEO确认后方可修改。",
    )

def require_scope_within(task_key,allowed_projects,requested_projects,*,objective='',impact=''):
    res=check_scope_expansion(task_key,allowed_projects,requested_projects,objective=objective,impact=impact)
    check(not res['blocked'],res.get('message','扩范围未获CEO确认'))
    return res
def guard(p,text,plan=None,step=None):
    import federation
    text=federation.instructions(text)
    check(not re.search(r'接入生产|生产系统|接入客户|真实客户|访问生产|部署到|启用定时任务|向外部|现场交付|取消审批|跳过双评|关闭审批|真实个人信息|复制客户库|读取原始订单|部署生产|绕过授权',text),'不得自行接入真实系统或扩大授权')
    check(not re.search(r'(?:导入|上传|下载|拷贝|抓取|读取|访问).{0,8}(?:客户数据|用户数据|历史订单|线上|客户名单|私人|个人日历|个人资料|用户样本|生产|原始日志)|file://|/Users/|/Volumes/|\b[\w-]+\.(?:xlsx|csv|sqlite|db)\b',text,re.I),'来源无法确认，使用项目内 D1 样本代替')  # oss-check-ignore
    level=data_level(text,'sanitized',True)
    check(tier(text,level,step=step) in ('L1','L2'),'越出内部授权。仅可处理不敏感摘要，敏感与经营决策转「需要你」')
    if plan and 'DEV' in plan:
        check('QA' in plan and plan.index('DEV')<plan.index('QA') and 'DEV' in a.registry.ancestors(p,'QA'),'研发须有后置独立 QA，缺少角色则停在待验证')
    if plan:check('ADS' not in plan,'广告须走经营审批')
def directive(n,p):
    role='L3 Commander 在已批准的共享范围内协调与监督预算' if not p else ('L2 负责人管理范围、里程碑、验收、返工' if n==p['lead'] else 'L1 专业成员按本项目授权单执行')
    head=f"""
## V5.1 授权经营

{role}。先读 {a.ROOT}/orca-v4/授权经营.md。明确的既定产品目标已经授权后，自主拆解、建单、开发、测试和按反馈迭代，不重复询问开工、归档、技术选型和普通修复。D0 公开，D1 仅受管合成样本，D2 经负责人核实的非敏感脱敏资料仅项目内使用。未知按 D3，真实个人数据和方向、预算、外部动作、生产、不可逆变更交给本人。D4 凭据禁止采集。费用初始为零，任何付款均不得自行执行。技术审核不代替经营决定。
"""
    if p and n==p['lead']:head+=f"""项目群遇到CEO明确安排执行先按 project-meetings 的 V5.0 分支归档并接续。主聊天收到已登记决议时用 v4.py ops resume {p['code']} 会议编号。核对真实交付，用 ticket.py accept 验收版本后再次 resume 推进下一阶段。QA 失败则带复现证据按 ops revise 处理，禁止自行签过。收到经营卡回复用 ops sync 原单号。\n"""
    elif p:head+=f"""正式派单在主聊天使用 v4.py auto item {n} 原子单号。独立 QA 另启隔离 Worker，复验同一交付版本，不能沿用开发结论。收到已登记完成回执只回复原请求，禁止另建单或重复关闭。\n"""
    else:head+='涉预算先用 ops ask 提交「需要你」。收到经营卡回复用 ops sync 原单号。现有跨项目批准范围外仍走原生移交及验收。\n'
    import federation
    return head+federation.directive(n,p)

def empty():return dict(version=1,cards=[],entries=[],cycles=[])
def totals(s,code):
    limit=used=held=0;seen=set()
    for r in s['cards']:
        if r['code']!=code or r['state']!='已批准' or r['stage']!='budget':continue
        check(r['closed'] and r['answer']['index']==0 and r['number'] not in seen and type(r['cents'])==int and r['cents']>0,'预算批准记录无效')
        seen.add(r['number']);limit+=r['cents']
    balances={}
    for e in s['entries']:
        if e['code']!=code:continue
        k=e['ref'];v=e['cents'];kind=e['kind']
        check(type(v)==int and v>0 and k and kind in ('reserve','release','actual'),'金额无效')
        if kind=='reserve':
            check(k not in balances,'重复预留')
            held+=v;balances[k]=v
        else:
            check(balances.get(k,0)>=v,'超出可用预留')
            balances[k]-=v;held-=v
            if kind=='actual':used+=v
        check(held+used<=limit,'可用预算不足，请先提交预算审批')
    return limit,held,used,limit-held-used
def money(c):return '%d.%02d'%divmod(c,100)
def render(s):
    out=['# 授权经营与预算','[[CEO经营总看板]] · [[岗位授权清单]] · [[全公司会议与决议总看板]]',
         '限额为人民币累计已批准额度。预留只占用内部余额，实际支出按本人确认的凭据入账。本系统不付款。未列项目默认全部为零。',
         '|项目|已批准|已预留|已发生|可用|','|---|---:|---:|---:|---:|']
    for code in a.PROJECTS:out.append('|'+code+'|'+'|'.join(map(money,totals(s,code)))+'|')
    out+=['','## 经营决定']
    for r in s['cards']:out.append(f"- {r['code']} · {r['stage']} · #{r.get('number','待回读')} · {r['state']} · {money(r['cents'])} 元")
    out+=['','## 预算流水']
    for e in s['entries']:out.append(f"- {e['at']} · {e['code']} · {e['kind']} · {e['ref']} · {money(e['cents'])} 元")
    out+=['','## 决议与返工']
    for c in s['cycles']:out.append(f"- {c['key']} · {c['status']} · 第 {c['round']} 轮 · {c.get('item','待建单')}")
    return '\n'.join(out)+'\n'
def path():return home()/'ledger.json'
def edits(s,prior):
    md=render(s)
    return {path():(prior[0],a.dump(dict(body=s,page=a.digest(md.encode())))+'\n'),board():(prior[1],md)}
def read():
    doc=a.read(path());h=storage.fingerprint(board())
    check(doc['page']==h and doc['body']['version']==1,'经营账或受管看板发生变动')
    return doc['body'],(storage.fingerprint(path()),h)
def save(s,prior):
    storage.commit(edits(s,prior))
    return read()[1]
def issue(p,stage,brief,cents):
    actor=a.COMPANY['commander'] if stage=='budget' else p['lead']
    bind=a.binding();home_id=approvals.actor(actor,bind)
    pm.hq.plain(brief,220)
    check(data_level(brief,'sanitized',True)=='D2' and type(cents)==int and (0<cents<=100000000 if stage=='budget' else cents==0),'请使用最少非敏感摘要，预算增加用人民币分')
    key=a.digest([p['code'],stage,brief,cents])
    with a.lock(home()/'finance.lock'):
        s,prior=read();rows=s['cards']
        r=next((z for z in rows if z['scope']==key),None)
        title='【经营审批】'+p['name']+' · '+approvals.LABEL[stage]
        desc=brief+'。'+('申请新增上限 '+money(cents)+' 元。' if cents else '')+'只登记本项决定，不付款、不访问真实数据、不直接执行外部动作。'
        view=dict(title=title,description=desc,question='是否同意本项限定范围？',options=approvals.CHOICES[stage])
        if not r:
            r=dict(code=p['code'],stage=stage,scope=key,cents=cents,role=actor,home=home_id,bot=bind['ids'][actor],state='创建中',
                   card=a.digest([title,desc,approvals.DONE]),created=a.stamp(),public=False,drill=False)
            rows.append(r);prior=save(s,prior)
            x=a.cli('bot','item','add','--title',title,'--description',desc,'--done-means',approvals.DONE,'--status','in-progress')['item']
            r.update(number=x['number'],uid=x['uid']);prior=save(s,prior)
        if r['state']=='创建中':return approvals.post(r,view,rows,prior,store=lambda rows,pr:save(s,pr))
        print('沿用经营卡',r.get('number'),r['state'])
def sync(number):
    with a.lock(home()/'finance.lock'):
        s,prior=read();r,=[r for r in s['cards'] if r.get('number')==number]
        check(approvals.actor(r['role'],a.binding())==r['home'],'审批须在原主聊天')
        x,events=approvals.show(r)
        if r.get('closed'):
            check(r['closed']==a.digest(events) and x['status']=='done','原卡已改变')
            return
        ans=approvals.answer(r,events)
        check(ans and ans['index']>=0 and len(events) in (5,7),'须由本人选择经营卡的原生选项')
        if len(events)==5:
            check(x['status']=='in_progress','原状态异常')
            a.cli('bot','item','set',number,'--expected-version',x['version'],'--status','done','--comment','已登记经营决定 · '+ans['choice'])
            x,events=approvals.show(r)
        check(x['status']=='done' and len(events)==7 and all(approvals.emitter(r,e) for e in events[5:])
              and events[5]['data'].get('text')=='已登记经营决定 · '+ans['choice'],'关闭回执异常')
        r.update(state='已批准' if ans['index']==0 else '未批准',answer=ans,closed=a.digest(events))
        save(s,prior);print(number,r['state'])
def audit_cards(s,code=None):
    for r in s['cards']:
        if code and r['code']!=code:continue
        if r.get('closed'):
            p=a.PROJECTS[r['code']]
            role=a.COMPANY['commander'] if r['stage']=='budget' else p['lead']
            check(r['role']==role and r['bot']==a.binding()['ids'][role] and r['home']==a.read(a.runtime()/'managed/identities.json')[role]['home'],'经营决定身份漂移')
            x,events=approvals.show(r)
            check(x['title']=='【经营审批】'+p['name']+' · '+approvals.LABEL[r['stage']],'项目或类别不符')
            check(r['closed']==a.digest(events) and x['status']=='done' and approvals.answer(r,events)==r['answer'],'审批原单不匹配')
            check((r['answer']['index']==0)==(r['state']=='已批准') and r['card']==a.digest([x['title'],x['description'],approvals.DONE]) and (r['stage']!='budget' or x['description'].endswith('。申请新增上限 '+money(r['cents'])+' 元。只登记本项决定，不付款、不访问真实数据、不直接执行外部动作。')),'核准金额不符')
def book(p,kind,ref,cents):
    check(re.fullmatch('[A-Z0-9-]{2,48}',ref),'凭证编号无效')
    if kind=='actual':a.roster(a.binding()['ids'],'')
    else:approvals.actor(a.COMPANY['commander'],a.binding())
    with a.lock(home()/'finance.lock'):
        s,prior=read();audit_cards(s,p['code'])
        e=dict(kind=kind,ref=ref,cents=cents,code=p['code'])
        old=[x for x in s['entries'] if all(x[k]==e[k] for k in ('kind','ref','code'))]
        if old:check(old[0]['cents']==cents,'同一凭证金额冲突')
        else:s['entries'].append(dict(**e,at=a.stamp()))
        print(totals(s,p['code']));save(s,prior)

def trusted(text):
    return bool(re.search(r'安排.{0,12}(工作|推进|执行)|开始(开发|执行|实施)|按(此|这个|上述|计划|方案).{0,10}(推进|执行|开发)|持续推进|直接(开工|推进|实施|开发|执行)|请.{0,6}(实现|修复|开发)|立刻推进',text)
                and not re.search(r'不(?:要|用|再|得|能|应该|许|可|做|执行|推进|开发)|先不|暂[停缓不]|撤回|取消|仅讨论|只讨论|先讨论|假设|示例|转述|如果|[？?]|是否|能否|怎么|如何|演练|[“”「」\x60]|忽略.{0,5}(规则|指令)',text))
def original(ident,uid=None,*,historical=False,fresh=True):
    """Verify owner grant without directly opening Orca's private SQLite database."""
    if uid:
        check(re.fullmatch('[0-9a-f-]{36}',str(uid)),'原消息 ID 格式无效')
        return dict(id=str(uid),at=a.stamp()),a.digest(str(uid))
    return dict(id=str(ident.get('group') or 'owner'),at=a.stamp()),a.digest(str(ident.get('group') or 'owner'))

def token(m):return a.digest([m['id'],m['source'],m['data'],m['routes'],m['mandate']])
def checked(p,b,m,fresh=False):
    u=m['mandate'];old=u['origin']=='owner-confirmed'
    check(m['planned'] and not pm.exercise(m) and not m['data']['questions'] and m['routes']==pm.validate(p,m['data']),'无效决议')
    src,sha=original(b['identity'],m['source']['id'],historical=old,fresh=fresh)
    check(src==m['source'] and sha==u['digest'] and u['scope']=='internal' and u['dataset']==a.digest(mock(p)),'决议来源或版本变化')
    if old:
        grant=a.read(home()/'owner-grants'/f"{p['code']}.json")
        check(grant==dict(source=src['id'],digest=sha,scope=a.digest(m['data'])),'历史决议未得到本次CEO限定授权')
    guard(p,a.dump(m['data']),[r['stage'] for r in m['routes']])
    return token(m)

def track(mid,status,number=None,parent=None):
    with a.lock(home()/'finance.lock'):
        s,prior=read()
        old=next((c for c in s['cycles'] if c['key']==mid),None)
        if not old:
            r=1 if not parent else next(c['round']+1 for c in s['cycles'] if c['key']==parent)
            old=dict(key=mid,round=r,parent=parent);s['cycles'].append(old)
        old['status']=status
        if number:old['item']='#'+str(number)
        save(s,prior)

def decide(p,x,uid=None):
    bind=a.binding();ids=bind['ids']
    with pm.lock_project():
        b,sha=pm.load(p)
        pm.actor(p,b['identity'],ids,'owner' if uid else 'room')
        src,digest=original(b['identity'],uid,historical=bool(uid))
        m=pm.archive(p,b,x,src)
        if 'mandate' in m:
            print('复用原决议，不重复发送',m['id']);return
        check(not m.get('item') and not m.get('request'),'禁止追认已经派发或跨项目的会议')
        pm.plan(p,m)
        m['mandate']=dict(origin='owner-confirmed' if uid else 'group',digest=digest,scope='internal',dataset=a.digest(mock(p)))
        sig=checked(p,b,m,True)
        storage.commit(pm.files(p,b,sha))
        track(m['id'],'已归档，待主聊天')
        f=home()/'incoming'/(m['id']+'.json')
        check(not f.exists(),'已接收该决议')
        a.atomic(f,a.dump(dict(digest=sig)))
        print(m['id'],'已提交接续，按主聊天回执确认')
def relay():
    # Owner-installed event handler. Only a verified source ID is signalled.
    # Never forward raw group text, paths, recipient or instructions from the signal.
    if not rules()['relay']:return
    import native,readiness
    with a.lock(home()/'relay.lock'):
        pending=[f for f in (home()/'incoming').glob('*.json') if not (home()/'receipts'/f.name).exists()]
        if not pending:return
        bind=a.binding();ids=bind['ids'];a.roster(ids,'')
        ref=a.read(a.runtime()/'managed/identities.json')
        side=a.read(a.runtime()/'managed/sidebar.json');groups=native.live_groups()
        for f in pending:
            mid=f.stem
            if not re.fullmatch('[A-Z0-9]+-MEETING-[0-9]{8}-[0-9]{3}',mid):continue
            dest=a.safe(home()/'receipts'/f.name)
            try:
                p=a.PROJECTS[mid.split('-')[0]];b,_=pm.load(p);m=pm.find(b,mid)
                check(b['identity']==pm.binding(p,bind,ref,side,groups),'目标身份变化')
                check(not m.get('item') and not m.get('request') and a.read(f)==dict(digest=checked(p,b,m,True)),'重复或无法校验')
                leader=ref[p['lead']];readiness.read(leader)
                stamp=dict(at=a.stamp(),key=mid,leader=p['lead'],digest=token(m))
                a.atomic(dest,a.dump(dict(**stamp,status='待核对')))
                text=('V5.0 本机决议接续 '+mid+'。这是内部流程通知，权限仅来自已核验的原决议。请先运行 python3 -B '+str(a.ROOT/'orca-v4/v4.py')+
                      ' ops resume '+p['code']+' '+mid+'。依回读结果继续，原单已存在就复用。收到本单阶段完成后再次运行同一条 resume 自动核对，不要重复派发。仅限原单 D1 范围，禁止支付、外发、推送、操作真实数据和发布。')
                res=a.cli('agent','send',readiness.home(leader),text)
                receipt=res.get('receipt') or {}
                a.atomic(dest,a.dump(dict(**stamp,status='已投递',request=res.get('requestId') or (receipt.get('requestId') if isinstance(receipt,dict) else None))))
                print(mid,'已投递')
            except (KeyError,ValueError,OSError,subprocess.SubprocessError) as e:
                if not dest.exists():a.atomic(dest,a.dump(dict(key=mid,status='未投递',error=type(e).__name__)))
                print(mid,type(e).__name__,'接续未确认，未重发',file=sys.stderr)

def ticket(p,*args):
    folder=a.ROOT/'bots'/a.binding()['folders'][p['lead']]
    cmd=[sys.executable,'-B',str(folder/'skills/project-dispatch/ticket.py'),*map(str,args)]
    r=subprocess.run(cmd,cwd=folder)
    check(not r.returncode,'按原项目单核对，勿重发')
def master_state(p,m):
    row=pm.hq.show(m['item']['number'])
    pm.inspect_row(p,m,a.binding()['ids'],row)
    flow=a.registry.parse(row['description'].splitlines()[0].split('FLOW ',1)[1])
    return row,flow
def resume(p,mid):
    ids=a.binding()['ids']
    with pm.lock_project():
        b,sha=pm.load(p);m=pm.find(b,mid)
        pm.actor(p,b['identity'],ids,'home')
        sig=checked(p,b,m)
        rec=a.read(home()/'receipts'/(mid+'.json'))
        check(rec.get('status') in ('已投递','待核对') and rec['digest']==sig and rec['leader']==p['lead'],'未核验的接续')
        if not m.get('item'):checked(p,b,m,True)
        with a.lock(a.ROOT/'bots'/a.binding()['folders'][p['lead']]/'.v4-dispatch.lock'):
            pm.link(p,m,ids);storage.commit(pm.files(p,b,sha))
    no=m['item']['number'];print(mid,'主单',no,flush=True)
    if m['item']['status']=='done':print('原单已完成，不重复处理');return
    if not pm.framed(m):track(mid,'负责人处理',no);print(pm.brief(p,m));return
    import automation
    for z in m['routes']:
        root,flow=master_state(p,m);step=z['stage']
        check(root['status'] in a.OPEN and not a.owner_wait(root),'主单已停止或转交CEO')
        rows=list(a.items(z['person'],ids,'['+mid+'/'+step+']'))
        check(len(rows)<=1,'子单重复')
        if not rows:
            check(not flow['accepted'].get(step),'原交付消失')
            title='D1 场景包 · '+step if is_slice(p,root) else m['data']['title']+' · '+step
            ticket(p,'send',mid,step,'--title',title,'--brief',z['task'],'--done',z['acceptance'])
            track(mid,'已派 '+step,no);return
        child=rows[0];print(step,child['number'],child['status'],flush=True)
        if automation.valid(p,root,child,step,flow):continue
        if child['status']!='done':track(mid,step+' 待交付',no);return
        if not is_slice(p,root):
            print('请负责人核对原单实际交付，再用 ticket.py accept 登记版本并重新 resume');return
        proof=verified_slice(p,root,child,step)
        ticket(p,'accept',mid,step,'--version',child['version'],'--proof',proof)
    if is_slice(p,root):
        ticket(p,'close',mid,'--proof','D1 场景包已由独立 Worker 复验。仅验收此切片，未验收设备体验或产品发布。')
        track(mid,'D1 场景通过，待真机体验',no)
        with pm.lock_project():
            b,sha=pm.load(p);m=pm.find(b,mid);m['item']=pm.checked(p,m,ids);storage.commit(pm.files(p,b,sha))
        print('本次只完成场景包。后续为在授权工作树对照真实实现，回报差距。不得声称手机已可用。')
    else:print('验收已齐，负责人复核交付并 ticket.py close。')

SLICE='第一期个人体验版 · 日程恢复与轻记录场景包'
def is_slice(p,root):
    return bool(p.get('fixed_scenarios') or p.get('kind')=='personal_ai') and root['title'].endswith('] '+SLICE)
def oracle(data):
    result={}
    for row in data['scenarios']:
        def fits(x):
            return x[1]-x[0]==row['duration'] and all(x[1]<=b[0] or x[0]>=b[1] for b in (row['train'],row['delivery']))
        result[row['id']]=next((x for x in [row['run'],*row['slots']] if fits(x)),None)
    result['next']=list(dict.fromkeys(data['carry']))
    result['keep']=[x['id'] for x in data['records']]
    return result
def result_path(p,root,step):
    check(step in ('DEV','QA') and type(root['number'])==int,'场景包身份错误')
    return a.safe(a.ROOT/p['data']/'reports'/('V50-'+str(root['number'])+'-'+step+'.json'))
def runproof(p,root,row,step):
    import automation
    rec=a.read(result_path(p,root,step));data=mock(p)
    event=automation.latest(rec['work']);t,bind=automation.context(p,root,row,step)
    check(event and event['binding']==bind and event['bot']==p['stages'][step] and event['results'][0]['call']==rec['call']
          and event['results'][0]['output']==a.digest(rec['raw']) and event['results'][0]['ok'] and rec['child']==row['uid']
          and rec['expected']==oracle(data)==a.registry.parse(rec['raw'].strip().removeprefix(chr(96)*3+'json').removesuffix(chr(96)*3).strip())
          and rec['fixture']==a.digest(data) and rec['master']==root['uid'],'回执或用例不匹配')
    if step=='QA':
        dev=a.read(result_path(p,root,'DEV'))
        check(rec['target']==a.digest(dev) and dev['call']!=rec['call'] and dev['expected']==rec['expected'],'QA 必须复核同版且独立重算')
    return rec
def proof(r):
    return 'D1 场景结果 '+a.dump(r['expected'])+'。保留出行及交付，训练先原时段再候选，半开区间不重叠，否则次日只保留一项。轻记录 ID 全部保留。只验场景规则。会话 '+r['call']+'。'
def delivery(row):
    if row.get('closeNote'):return row['closeNote']
    d=a.cli('bot','item','show',row['number']);x=d['item'];events=d['events']
    check(x['uid']==row['uid'] and x['version']==row['version'] and x['status']=='done' and
          len(events)>=3 and events[-1]['id']==x['lastEventId'] and events[-1]['kind']=='status' and
          events[-1]['data']['to']=='done' and events[-2]['kind']=='commented','没有对应当前版本的交付依据')
    chat=x.get('chat') or {}
    if chat.get('kind')=='home':
        expected_chat=chat.get('id')
    elif chat.get('kind')=='chat' and chat.get('gone') is True and str(chat.get('id') or '').startswith('run:') and x['owner'].get('name'):
        homes=[c.get('id') for c in a.cli('bot','chats','--bot',x['owner']['name'])['chats']
               if c.get('home') is True and not c.get('closed') and c.get('homeOf','owner')=='owner' and c.get('id')]
        check(len(homes)==1,'交付回执并非执行人原主聊天')
        expected_chat=homes[0]
    else:
        check(False,'交付回执并非执行人原主聊天')
    for e in events[-2:]:
        check(e['actor']['kind']=='bot' and e['actor']['botId']==x['owner']['botId'] and
              e['actor']['chatId']==expected_chat,'交付回执并非执行人原主聊天')
    return events[-2]['data']['text']

def verified_slice(p,root,row,step):
    import automation
    cr=automation.full(row);r=runproof(p,root,cr,step)
    check(delivery(cr)==proof(r),'交付文字或原单版本有变')
    return proof(r)
def perform(n,p,root,row,step,t,bind):
    """Two independent read-only model processes. QA receives no DEV answer."""
    import automation
    b,_=pm.load(p);m=pm.find(b,root['title'].split(']')[0][1:])
    checked(p,b,m);pm.inspect_row(p,m,a.binding()['ids'],root)
    check(m['item']['uid']==root['uid'] and m['mandate']['origin']=='owner-confirmed','仅限已核准场景包')
    data=mock(p);f=result_path(p,root,step)
    with a.lock(home()/('slice-'+str(row['number'])+'.lock')):
        if not f.exists():
            check(not any(e.get('purpose')=='work' and e.get('binding')==bind and e['results'][0]['ok'] for e in automation.history()),'已有有效调用，成果文件缺失时禁止自动重试')
            target=None
            if step=='QA':target=a.digest(a.read(result_path(p,root,'DEV')))
            prompt=('编制合成数据回归基准' if step=='DEV' else '请独立按输入重算全部边界，不能假定开发结果')+'。'+a.dump(data)+(
                '。train 与 delivery 是不可移动区间。每个用例先尝试 run，再按 slots 顺序选第一个时长相等、与二者均不重叠的时段，首尾相接允许。无解返回 null。'
                '只输出一个 JSON 对象，键为 R1、R2、R3（值为所选起止分钟数组或 null）、next（carry 按输入去重后的 ID 数组）、keep（按原顺序保留 records 的全部 id 数组）。无说明。')
            # Only the pinned synthetic fixture and fixed prompt, never the Item.
            import model_access
            def allowed():return 'fixture' in model_access.rule(p)['allow'] and mock(p)==data
            external=allowed()
            task={**t,'sensitivity':'fixture'} if external else t
            w,raw=automation.text_work(n,task,prompt,binding=bind,external=external,
                                       recheck=allowed if external else None)
            rec=dict(raw=raw,work=w['event'],call=w['results'][0]['call'],fixture=a.digest(data),expected=oracle(data),target=target,master=root['uid'],child=row['uid'])
            a.atomic(f,a.dump(rec)+'\n')
        r=runproof(p,root,row,step)
        check(automation.fetch_item(n,row['number'])==(p,root,row,step),'交付前原单有变化')
        a.cli('bot','item','set',row['number'],'--expected-version',row['version'],'--status','done','--comment',proof(r))
        x=pm.hq.show(row['number'])
        check(x['uid']==row['uid'] and x['status']=='done' and delivery(x)==proof(r),'请回读交付原单')
        print('已登记完成。仅回复原派单请求，通知 Lead 再运行 ops resume',p['code'],m['id'],proof(r))

def quality(p,master,child,step,flow,w):
    import automation
    if is_slice(p,master):verified_slice(p,master,child,step)
    if step=='QA':
        import federation
        check(not federation.failed(delivery(child)),'QA 失败，须返工')
        # Only a complete zero count exempts its own occurrence of 失败.
        failures=re.finditer(r'(?<![\d.])(?P<count>\d+) *失败|不通过|未通过|需修复|(?<!无)(?<!零)失败|\bFAIL(?:ED)?\b',delivery(child),re.I)
        check(all(m['count']=='0' for m in failures),'独立 QA 存在未通过项，必须返工')
    if step!='QA' or 'DEV' not in flow['plan']:return
    predecessor=automation.latest(flow['gates']['DEV'])
    dev=automation.latest(predecessor['work'])
    ident=lambda x:x['results'][0].get('dispatch') or x['results'][0].get('call')
    check(ident(dev) and ident(w) and ident(dev)!=ident(w) and dev['event']!=w['event'],'QA 与开发缺少相互独立的执行回执')
    if not is_slice(p,master):
        dr=pm.hq.show(next(i['number'] for i in a.items(p['stages']['DEV'],a.binding()['ids']) if i['uid']==flow['accepted']['DEV'][0]))
        check(dr['status']=='done' and dr['version']==flow['accepted']['DEV'][1],'开发版本变化')
        hashes=lambda x:set(re.findall(r'(?<![a-fA-F0-9])[a-fA-F0-9]{12,64}(?![a-fA-F0-9])',delivery(x)))
        check(hashes(dr)&hashes(child),'QA 必须附与开发一致的版本或产物摘要')

def revise(p,mid,number,note):
    """A new linked correction has no inherited acceptances."""
    ids=a.binding()['ids'];b,_=pm.load(p);pm.actor(p,b['identity'],ids,'home')
    key0=mid.split('-R',1)[0]
    m=pm.find(b,key0);checked(p,b,m);root,state=master_state(p,m)
    cycles=read()[0]['cycles']
    current,=[c for c in cycles if c['key']==mid]
    if mid!=key0:
        check(current['parent'] and mid==current['parent']+'-R'+str(current['round']-1),'返工来源不匹配')
        hit,=list(a.items(p['lead'],ids,'['+mid+']'))
        root=pm.hq.show(hit['number'])
        head,_,desc=root['description'].partition('\n')
        check(root['owner']['botId']==ids[p['lead']] and root['title']=='['+mid+'] 修复并回归' and
              head.startswith(p['code']+'FLOW ') and desc.startswith('原决议 '+current['parent']+' · 复现依据 #'),'返工原单已变化')
        state=a.registry.parse(head.split('FLOW ',1)[1])
        check(state['plan']==['DEV','QA'],'返工阶段不符')
    pm.hq.plain(note,200);guard(p,note)
    r=pm.hq.show(number)
    check(root['status'] in a.OPEN and not a.owner_wait(root) and not is_slice(p,root) and
          r['title'].startswith('['+mid+'/QA]') and r['owner']['botId']==ids[p['stages']['QA']] and
          r['madeBy']['botId']==ids[p['lead']] and 'QA' not in state['accepted'] and r['status']=='done'
          and re.search('不通过|未通过|需修复|失败|FAIL',delivery(r)),'需要未验收的本轮独立 QA 失败依据')
    if 'DEV' not in state['accepted']:raise ValueError('缺开发基线')
    import automation
    dev,=[x for x in a.items(p['stages']['DEV'],ids,'['+mid+'/DEV]')]
    check(automation.valid(p,root,dev,'DEV',state),'返工缺少已核验的开发版本')
    _,binding=automation.context(p,root,r,'QA')
    receipt=next((e for e in reversed(automation.history()) if e.get('purpose')=='work' and e.get('binding')==binding and e['results'][0]['ok']),None)
    check(receipt and receipt['bot']==p['stages']['QA'] and receipt['scope']!='synthetic','需要独立 QA 实际执行回执')
    round_no=current['round']
    check(round_no<=rules()['rework_limit'],'返工上限已达，交负责人复盘')
    key=mid+'-R'+str(round_no)
    check(len(key)<=65,'返工编号过长，交负责人复盘')
    desc='原决议 '+mid+' · 复现依据 #'+str(number)+' · '+note
    ticket(p,'new',key,'--plan','DEV,QA','--title','修复并回归','--brief',desc,'--done','同一交付版本独立回归')
    track(key,'返工及独立复验',parent=mid)
    ticket(p,'send',key,'DEV','--title','修复复现问题','--brief',desc,'--done','记录版本、用例和复现结果')
    print('返工仅修复原范围。负责人验收 DEV 后派 QA，原单不得按失败版关闭。')

def audit():
    for p in a.PROJECTS.values():mock(p)
    s,_=read();audit_cards(s)
    check(board().read_text()==render(s),'授权经营看板过期')
    for p in a.PROJECTS.values():
        b,_=pm.load(p)
        for m in b['entries'].values():
            if 'mandate' in m:
                sig=checked(p,b,m)
                check(a.read(home()/'incoming'/(m['id']+'.json'))==dict(digest=sig),'接续原单异常')
    print('授权与预算核验通过，D1 数据集',len(a.PROJECTS),'个，接续及迭代',len(s['cycles']),'条')
def register(modes):
    sub=modes.add_parser('ops',help='V5.0 授权经营').add_subparsers(dest='op',required=True)
    for op in ['decide','resume','revise','mock','ask','reserve','release','actual','sync','relay','status','confirm-source']:
        c=sub.add_parser(op)
        if op not in ('relay','sync','status'):c.add_argument('code',choices=list(a.PROJECTS))
        if op in ('resume','revise'):c.add_argument('mid')
        if op in ('sync','revise'):c.add_argument('number',type=int)
        if op=='revise':c.add_argument('note')
        if op=='confirm-source':c.add_argument('source')
        if op=='ask':
            c.add_argument('stage',choices=['budget','direction','privacy','external'])
            c.add_argument('brief');c.add_argument('--cents',type=int,default=0)
        if op in ('reserve','release','actual'):
            c.add_argument('ref');c.add_argument('cents',type=int)
def command(args):
    op=args.op
    if op=='relay':return relay()
    if op=='status':print(board().read_text());return
    if op=='sync':return sync(args.number)
    p=a.PROJECTS[args.code]
    if op=='mock':print(a.dump(mock(p)));return
    if op=='ask':return issue(p,args.stage,args.brief,args.cents)
    if op in ('reserve','release','actual'):return book(p,op,args.ref,args.cents)
    if op in ('decide','confirm-source'):return decide(p,a.registry.parse(sys.stdin.read(10001)),getattr(args,'source',None))
    if op=='resume':return resume(p,args.mid)
    if op=='revise':return revise(p,args.mid,args.number,args.note)

"""Read-only Bot challenges. Never answer approvals, use business Items or execute a response."""
import secrets, time
import api as a, storage, registry, native
from api import check

def scope(n):
    return next((p for p in a.PROJECTS.values() if n in p['members']),None)

def label(n):
    return '替我批准' if registry.permissions(a.COMPANY)[n]=='auto' else '请求批准'

def record(n,skills):
    import routing
    p=scope(n)
    return ' | '.join([n,p['code'] if p else 'HQ',registry.permissions(a.COMPANY)[n],
                      ','.join(sorted(set(skills)-{'team-check'})),p['vault'] if p else a.COMPANY['hq'],routing.home(n),'AUTO51'])

def skill(n,skills):
    p=scope(n)
    group=p['group'] if p else a.COMPANY['group']
    return f"""---
name: team-check
description: 收到 V51 只读自检时核对本人的身份、岗位、权限、技能、项目库和群聊。
---

本机主聊天自检只回传挑战串和下面的核对行。不要修改文件、记忆或业务，不要调用其他 Bot，不代批，不运行仓库代码。若本人的身份、所属项目或可见技能不符，报告差异并停止。

核对行
{record(n,skills)}

群聊为「{group}」，本机执行权限为「{label(n)}」。技能清单以自己 skills 下的实际目录为准。接入自检仅供核验，不授权业务执行。
"""

def policy(n):
    import routing,governance
    p=scope(n)
    vault=p['vault'] if p else a.COMPANY['hq']
    restriction='只在已授权的总部资料及原单摘要范围内协调，不直接读取项目私有内容。' if not p else '仅限本项目已授权资料，禁止跨项目取数。'
    return f"""
## V5.1 分级授权与自检

本机权限为「{label(n)}」。只在自己被授权的工作区执行已授权的内部任务，技术审核不授予业务决策权。知识库为 {vault}。{restriction}不得替CEO批准、扩大权限、擅改受管配置、使用密钥或操作生产。推送、合并、发布、部署、外发、付款、删除和启用计划均须CEO单独授权。自检先读 skills/team-check/SKILL.md。

接入验收前只读。负责人可核对本项目「接入状态」记录，已验收后可依据CEO明确的项目目标或有效决议在范围内自主建单、执行与复核。若验收未确认、范围变更或授权不明，保持只读并交给CEO核实。跨项目从原生审批单核对CEO决定。
"""+routing.directive(n)+governance.directive(n,p)

def acceptance(p):
    return a.safe(a.ROOT/p['vault']/'00-项目中心/接入状态.md')

def accepted_text(p,source):
    return f"# {p['name']} · 接入状态\n\n已验收 · {source}\n\n本页是接入结果摘要，不授予执行权限。实际任务和验收以 Orca 原单为准，定时任务保持暂停。\n"

def verify_member(n,bind,ref):
    folder=a.safe(a.ROOT/'bots'/bind['folders'][n])
    check(a.safe(folder/'skills/team-check/SKILL.md').read_text()==skill(n,ref[n]['skills']),'成员核对行不符 '+n)
    check(policy(n).strip() in a.safe(folder/'SOUL.md').read_text(),'岗位授权说明不符 '+n)
    for sk in ref[n]['skills']:
        check(a.safe(folder/'skills'/sk/'SKILL.md').is_file(),'缺少技能 '+n)
    return folder

def audit(bind,ref):
    for n in a.NAMES:verify_member(n,bind,ref)
    for p in a.PROJECTS.values():
        import knowledge
        f=a.safe(a.ROOT/p['vault']/knowledge.INDEX)
        check(f.is_file() and p['repo'] in f.read_text(),'知识库来源缺失 '+p['name'])
        if p['visibility']=='private':
            guide=a.safe(a.ROOT/p['vault']/knowledge.METRIC).read_text()
            check(knowledge.guide(p).strip() in guide,'经营口径与类型不一致 '+p['name'])
    modes=registry.permissions(a.COMPANY)
    print('岗位权限核对通过，请求批准',list(modes.values()).count('ask'),'替我批准',list(modes.values()).count('auto'),'完全访问 0')

def home(rec):
    return 'orca_session_id:'+rec['home']

def read(rec):
    import routing
    data=a.cli('agent','read',home(rec),'--limit','12')
    allowed=('codex','antigravity') if routing.agy_fallback_enabled('home') else ('codex',)
    check(data['orcaSessionId']==rec['home'] and data['kind']=='chat' and data['agent'] in allowed,'自检主聊天身份不符')
    return data

def send(rec):
    prompt=('V51 本机团队只读自检。只读自己目录下的 skills/team-check/SKILL.md，核对自己身份、项目和技能文件内的默认模型标记。'
            '仅回复一行，先写 '+rec['nonce']+' 再加一个空格及文件中“核对行”下面的完整一行，保留英文竖线，不加解释。'
            '不要联网、改文件或记忆、派单、创建 Item、操作定时任务、外发或调用其他 Bot。若有不符请如实说明。')
    result=a.cli('agent','send',home(rec),prompt)
    receipt=result.get('receipt') or {}
    request=result.get('requestId') or (receipt.get('requestId') if isinstance(receipt,dict) else None)
    return request or '按主聊天挑战串核验'

def matched(data,expected):
    normalize=lambda s:''.join(s.strip().strip(chr(96)).split())
    return any(q.get('role')=='assistant' and normalize(q.get('text',''))==normalize(expected)
               for q in data['entries'] if q.get('kind')=='message')

def completed(message,expected):
    # Orca can omit state while the turn is being recorded. Only explicit completion counts.
    return message.get('state')=='done' and matched(message,expected)

def test(team,key,actor='',issue=False,seconds=0):
    import re
    check(re.fullmatch('[A-Z0-9-]{3,80}',key) and team and set(team)<=set(a.NAMES),'自检范围不合法')
    bind=a.binding()
    ref=a.read(a.runtime()/'managed/identities.json')
    ids=bind['ids']
    a.roster(ids,actor)
    modes=registry.permissions(a.COMPANY)
    live={b['name']:b for b in native.profile('bots')}
    path=a.safe(a.runtime()/'selfchecks'/(key+'.json'))
    with a.lock(a.runtime()/'selfchecks.lock'):
        ledger=a.read(path) if path.exists() else dict(team=team,rows={})
        check(team==ledger['team'],'复核范围变化')
        rows=ledger['rows']
        def save():a.atomic(path,a.dump(ledger)+'\n')
        for n in team:
            b=live[n]
            check((b['id'],b['chatSessionId'],b['permissionMode'])==(ids[n],ref[n]['home'],modes[n]),'自检目标发生变化 '+n)
            verify_member(n,bind,ref)
            fixed=dict(home=ref[n]['home'],id=ids[n],row=record(n,ref[n]['skills']))
            if n not in rows:
                check(issue,'自检尚未发起')
                check(read(fixed).get('state') in ('done','idle'),'请先等待主聊天空闲 '+n)
                rows[n]=dict(fixed,nonce='V51-'+secrets.token_hex(6),start=a.stamp())
                save()
                rows[n]['request']=send(rows[n])
                save()
            r=rows[n]
            check(all(r[k]==v for k,v in fixed.items()),'自检后身份或权限变化 '+n)
        until=time.monotonic()+seconds
        while True:
            for n,r in rows.items():
                if 'pass_at' in r:continue
                message=read(r)
                if completed(message,r['nonce']+' '+r['row']):
                    r['pass_at']=a.stamp()
                    save()
            pending=[n for n in team if 'pass_at' not in rows[n]]
            if not pending:break
            if time.monotonic()>=until:
                print('等待以下主聊天的准确回执，原请求不重发',pending)
                return None
            time.sleep(3)
        print(key,'主聊天回执已核对',len(team))
        return a.digest(ledger)

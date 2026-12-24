"""Native project provisioning via supported Orca commands. GUI-only steps are reconciled from actual state."""
from pathlib import Path
import re,subprocess,os,shutil
import api as a, native, sources, registry
from api import check

def github(p):
    gh=sources.settings()['github']
    meta=sources.get('repos/'+p['repo'],gh)
    check(meta['full_name'].casefold()==p['repo'].casefold() and meta['visibility']==p['visibility'] and
          str(meta['id']).isdigit() and str(gh['repo_ids'].get(p['repo'],meta['id']))==str(meta['id']),
          'GitHub 仓库名、可见性或固定 ID 不符')
    return str(meta['id'])

def listed(p):
    rows=a.cli('project','list')['projects']
    found=[r for r in rows if r['id'].casefold()==p['project_id'].casefold()]
    if not found:return False
    check(len(found)==1 and found[0]['kind']=='git' and found[0]['id']==p['project_id']
          and found[0]['gitRemoteIdentity']['canonicalKey'].casefold()=='github.com/'+p['repo'].casefold(),
          '本机项目身份不一致，请核对仓库和注册名大小写')
    return True

def local_path(p):
    import paths as pmod
    return a.safe(pmod.code_root()/p['repo'])

def ensure_repo(p):
    if listed(p):return
    import paths as pmod
    check(pmod.code_root().exists() or pmod.code_root().parent.exists(),'工作代码目录不可用')
    dest=local_path(p)
    if not dest.exists():
        dest.parent.mkdir(exist_ok=True,parents=True)
        gh=shutil.which('gh') or '/opt/homebrew/bin/gh'
        result=subprocess.run([gh,'repo','clone','https://github.com/'+p['repo'],str(dest),'--','--no-recurse-submodules'],
              env={**os.environ,'GH_HOST':'github.com','GH_PROMPT_DISABLED':'1','GIT_TERMINAL_PROMPT':'0'},
              timeout=300,capture_output=True,stdin=subprocess.DEVNULL)
        check(result.returncode==0,'克隆未确认，请核对目标目录，禁止覆盖')
    check(a.safe(dest/'.git').is_dir(),'既有目录不是独立 Git 仓库，不覆盖')
    url=subprocess.run(['git','-C',str(dest),'remote','get-url','origin'],text=True,timeout=15,
                       check=True,capture_output=True).stdout.strip()
    check(re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'+
                       re.escape(p['repo'])+r'(?:\.git)?',url,re.I),'本地目录的 origin 不符')
    a.cli('repo','add','--path',dest,'--kind','git')
    check(listed(p),'Orca 项目登记尚未确认')

def purpose(p,name):
    title='负责人' if name==p['lead'] else '、'.join(k for k,w in p['stages'].items() if w==name) or '项目协作'
    return f"{name} 只负责 {p['name']} 的{title}，项目 {p['code']}，接入验收前只读待命，禁止派单、外发、改动仓库和启动计划。"

def roster(p):
    names={n.casefold() for n in p['members']}
    rows=[r for r in native.profile('bots') if r['name'].casefold() in names]
    check(len(rows)==len({r['name'].casefold() for r in rows}) and all(r['name'] in p['members'] for r in rows),'原生 Bot 名称冲突')
    return {r['name']:r for r in rows}

def absent(p):
    check(not roster(p),'存在同名 Bot，不自动接管')
    check(not any(g['name'].casefold()==p['group'].casefold() for g in native.live_groups().values()),'已有同名群，禁止重建')
    check(not any(x['name'].casefold()==p['name'].casefold() for x in native.profile('ui')['botSidebarFolders']['folders']),'已有同名文件夹')
    check(all(not a.safe(a.ROOT/p[k]).exists() for k in ('vault','data')),'已有同名资料，不能覆盖')
    check(not any(Path(x['path']).name.casefold()==Path(p['vault']).name.casefold() for x in vaults()),'Obsidian 已存在同名库')

def vaults():
    return a.read(Path.home()/'Library/Application Support/obsidian/obsidian.json')['vaults'].values()

def offer(p,n):
    check(n in p['members'] and n not in roster(p),'Bot 已存在或不属于本项目')
    import routing
    return a.cli('bot','create','--offer',*routing.flags(routing.selection(routing.home(n,p))),'--name',n,'--purpose',purpose(p,n))

def desktop(p,expected):
    """Return the exact remaining native operations. Commander performs them with the computer-use skill."""
    todo=[]
    rows=roster(p)
    check(set(rows)==set(expected)==set(p['members']) and all(rows[n]['id']==expected[n] for n in rows),'新成员身份发生变化')
    import routing
    homes=native.session_modes([row['chatSessionId'] for row in rows.values()])
    for n,row in rows.items():
        check(row['hostId']=='local' and row.get('agent')=='codex' and row.get('projectId') in (None,p['project_id'])
              and not row.get('projectSecretGrants') and not row.get('members'),'请本人核对新 Bot 主机、工具权限或项目归属 '+n)
        if not routing.match(row,routing.home(n,p)):
            todo.append(dict(action='bot_model',bot=n,**routing.selection(routing.home(n,p))))
        if (row.get('projectId')!=p['project_id'] or row.get('permissionMode')!=registry.mode(a.COMPANY,p,n) or
            row['lookAround']['on'] or row['tidyUp']['on']):
            todo.append(dict(action='bot_settings',bot=n,project=p['project_id'],permission=registry.mode(a.COMPANY,p,n),lookAround=False,tidyUp=False))
        elif homes.get(row['chatSessionId'])!=registry.mode(a.COMPANY,p,n):
            todo.append(dict(action='home_permission',bot=n,permission=registry.mode(a.COMPANY,p,n)))
    def find(records,name):
        matches=[x for x in records if x['name'].casefold()==name.casefold()]
        check(len(matches)<=1 and (not matches or matches[0]['name']==name),'对象重名或大小写冲突 '+name)
        return matches[0] if matches else None
    groups=native.live_groups()
    g=find(groups.values(),p['group'])
    if not g:
        todo.append(dict(action='create_group',name=p['group'],members=p['members'],default=p['lead']))
    else:
        actual={m['botId'] for m in g['members']}
        check(g['hostId']=='local' and not g.get('remoteMembers') and actual<=set(expected.values()),'项目群中有未批准成员')
        missing=[n for n in p['members'] if expected[n] not in actual]
        if missing or g['replyMode']!=dict(kind='bot',botId=expected[p['lead']]):
            todo.append(dict(action='complete_group',name=p['group'],add=missing,default=p['lead']))
    folder=find(native.profile('ui')['botSidebarFolders']['folders'],p['name'])
    if not folder:
        todo.append(dict(action='create_folder',name=p['name']))
    if g:
        targets={**expected,p['group']:g['id']}
        keys=set(folder['keys'] if folder else [])
        check(keys<={'local/'+v for v in targets.values()},'侧栏文件夹包含其他对象')
        move=[k for k,v in targets.items() if 'local/'+v not in keys]
        if move:todo.append(dict(action='move_to_folder',folder=p['name'],entries=move))
    b=a.binding();hq=a.COMPANY['group']
    group=find(groups.values(),hq)
    check(group and group['replyMode']==dict(kind='bot',botId=b['ids']['Commander']) and
          not group.get('remoteMembers') and group['hostId']=='local','总部群或默认回复人变化')
    members={m['botId'] for m in group['members']}
    prior={b['ids']['Commander'],*(b['ids'][q['lead']] for q in a.PROJECTS.values())}
    check(members in (prior,prior|{expected[p['lead']]}),'总部成员不符')
    if expected[p['lead']] not in members:
        todo.append(dict(action='add_hq_lead',group=hq,lead=p['lead'],default='Commander'))
    path=str(a.ROOT/p['vault'])
    if not any(x['path']==path for x in vaults()):todo.append(dict(action='open_vault',path=path))
    return todo

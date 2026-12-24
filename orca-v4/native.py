"""Read-only checks against Orca's local profile, CLI and group records."""
from contextlib import closing
import sqlite3, json, subprocess
from pathlib import Path
import api as a
from api import check, read, ROOT, BASE, runtime
from registry import groups,permissions
def profile(domain):
    path=Path.home()/'Library/Application Support/Orca/profiles/local-default/profile-state.db'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute('select payload from profile_state_documents where domain=?',(domain,)).fetchone()
    return json.loads(row[0])


def live_groups():
    dbfile=Path.home()/'Library/Application Support/Orca/orchestration.db'
    with closing(sqlite3.connect(dbfile.as_uri()+'?mode=ro',uri=True)) as db:
        return {gid:json.loads(payload) for gid,payload in db.execute('select id,record from bot_groups')}

def discover(c,actor=''):
    entry=Path.home()/'.orca/bots'
    bots=a.safe(ROOT/'bots')
    check(entry.is_symlink() and entry.resolve()==bots,'Bot 软链接或真实目录发生变化')
    stored=profile('bots')
    by_name={x['name']:x for x in stored}
    check(len(stored)==len(by_name) and set(by_name)==set(a.NAMES),'实际成员与配置不符，缺少或多出 '+str(sorted(set(by_name)^set(a.NAMES))))
    ids={n:by_name[n]['id'] for n in a.NAMES}
    found=a.roster(ids,actor)
    project={n:p['project_id'] for p in c['projects'] for n in p['members']}
    bind=dict(ids=ids,folders={},entry=str(entry),real=str(bots),projects=c['projects'],config_hash=a.digest(c))
    identities={}
    for name,ident in ids.items():
        meta=by_name[name]
        per=found[name]
        folder=a.safe(bots/meta['folder'])
        check(folder.parent==bots,'Bot 目录越界')
        bind['folders'][name]=folder.name
        local=read(folder/'bot.json')
        check(local['id']==ident and local['name']==name,'目录身份异常 '+name)
        check(meta['hostId']=='local' and meta['chatSessionId'] and per['chats']['home'] and not per.get('paused'),'主聊天或启用状态变化 '+name)
        check(meta.get('projectId')==project.get(name) and not meta.get('projectSecretGrants'),'项目或密钥权限变化 '+name)
        check(meta['permissionMode']==permissions(c)[name] and meta['agent'] in ('codex','antigravity') and not meta.get('members') and not per.get('linked'),'身份权限变化 '+name)
        check(not meta['lookAround']['on'] and not meta['tidyUp']['on'],'内置自动化已启用 '+name)
        check((folder/'MEMORY.md').is_file() and (folder/'memory').is_dir(),'记忆文件不完整 '+name)
        check(all((folder/k).resolve()==folder/'skills' for k in ['.agents/skills','.claude/skills']),'技能链接错误 '+name)
        identities[name]=dict(home=meta['chatSessionId'],skills=sorted(p.parent.name for p in (folder/'skills').glob('*/SKILL.md')))
    check(len({x['home'] for x in identities.values()})==len(ids),'主聊天重复')
    folders=profile('ui')['botSidebarFolders']['folders']
    workspaces={x['id']:x for x in profile('folderWorkspaces') if not x['isArchived']}
    records=live_groups()
    sidebar=[]
    for folder,title,lead,team,visible in groups(c):
        matches=[g for g in records.values() if g['name']==title and g['folderWorkspaceId'] in workspaces]
        check(len(matches)==1,'群聊缺失或同名 '+title)
        g=matches[0]
        check(g['hostId']=='local' and not g.get('remoteMembers') and g==records[g['id']],'群聊归属变化 '+title)
        check(sorted(m['botId'] for m in g['members'])==sorted(ids[n] for n in team),'群成员变化 '+title)
        check(g['replyMode']==dict(kind='bot',botId=ids[lead]),'默认回复人应为 '+lead)
        w=workspaces[g['folderWorkspaceId']]
        check(w['name']==title and Path(w['folderPath']).resolve()==bots/g['folder'] and (bots/g['folder']).is_dir(),'群聊目录未绑定 '+title)
        key='local/'+g['id']
        hits=[f for f in folders if f['name']==folder]
        check(len(hits)==1 and sorted(hits[0]['keys'])==sorted([key]+['local/'+ids[n] for n in visible]),'侧栏文件夹或分组变化 '+folder)
        sidebar.append(dict(folder=folder,id=hits[0]['id'],group=title,group_key=key,members=team))
    return bind,identities,sidebar

def stable(old,new,prior,identities,previous,sidebar):
    for key in ['entry','real']:
        check(old[key]==new[key],'工作目录变化 '+key)
    for n,uid in old['ids'].items():
        check(new['ids'][n]==uid and old['folders'][n]==new['folders'][n] and prior[n]['home']==identities[n]['home'],'拒绝重绑原有身份或会话 '+n)
        check(prior[n]['skills']==identities[n]['skills'],'已有技能发生变化 '+n)
    current={row['folder']:row for row in sidebar}
    for row in previous:
        check(all(current[row['folder']][k]==row[k] for k in ['id','group_key','group']),'拒绝重绑原有群组 '+row['group'])

ALLOWED_HOST_MCP = {'company-ops'}

def check_tools(bind):
    for name,sub in bind['folders'].items():
        folder=ROOT/'bots'/sub
        check(name in a.safe(folder/'SOUL.md').read_text(),'角色设置缺失 '+name)
        tools=a.cli('bot','tools','--bot',name)
        extra=[m for m in (tools.get('hostMcpServers') or []) if (m.get('name') if isinstance(m,dict) else str(m)) not in ALLOWED_HOST_MCP]
        check(not extra and not tools['own'] and not tools.get('problems'),'工具设置异常 '+name)
        mcp=subprocess.run(['codex','mcp','list','--json'],cwd=folder,check=True,capture_output=True,text=True,timeout=30)
        check(not any(x['enabled'] and x.get('name') not in ALLOWED_HOST_MCP for x in json.loads(mcp.stdout)),'出现已启用的 MCP '+name)

def session_modes(keys):
    """Inspect Orca's persisted chat choices. The default Bot mode can differ from Home."""
    file=Path.home()/'Library/Application Support/Orca/agent-session-domain.db'
    result={}
    with closing(sqlite3.connect(file.as_uri()+'?mode=ro',uri=True)) as db:
        for uid in keys:
            row=db.execute("SELECT json_extract(record_json,'$.permissionMode') FROM agent_session_records WHERE session_id=?",(uid,)).fetchone()
            result[uid]=row[0] if row else None
    return result

def check_sessions(c,ref,side,groups):
    expected=permissions(c)
    homes={r['home']:n for n,r in ref.items()}
    rooms={m['sessionId']:s['group'] for s in side for m in groups[s['group_key'][6:]]['members']}
    modes=session_modes([*homes,*rooms])
    for uid,n in homes.items():
        check(modes[uid]==expected[n],f"{n} 主聊天权限为 {modes[uid]}，应为 {expected[n]}。请核对主聊天独立权限。")
    custom=c.get('room_permissions',{})
    exceptions={}
    for group in groups.values():
        for member in group['members']:
            if not custom:continue
            for n,mode in custom.items():
                project=next(p for p in c['projects'] if p['lead']==n)
                if group.get('name')==project['group'] and member.get('botId')==a.binding()['ids'][n]:
                    exceptions[member['sessionId']]=mode
    check(len(exceptions)==len(custom),'群聊例外身份不符')
    for uid,title in rooms.items():
        check(modes[uid]==exceptions.get(uid,'ask'),title+' 群成员权限与登记不一致')
    print('主聊天权限已核对',len(homes),'群聊成员',len(rooms),'保留已登记例外',len(exceptions))

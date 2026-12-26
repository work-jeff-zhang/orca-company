"""The only reader of the Orca CLI. No direct access to Orca storage."""
import json
import registry
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

EXE = ''

def check(condition, message):
    if not condition:
        raise ValueError(message)

def cli(*args, timeout=60):
    exe = EXE or os.environ.get('ORCA_CLI_COMMAND') or shutil.which('orca-ide') or shutil.which('orca')
    check(exe, '找不到 Orca CLI。请安装桌面端 CLI 或指定 ORCA_CLI_COMMAND。')
    proc = subprocess.run([exe, *map(str,args),'--json'], text=True, encoding='utf-8',
                          capture_output=True,timeout=timeout,stdin=subprocess.DEVNULL)
    cmd = ' '.join(args[:2])
    if proc.returncode and 'runtime_access_denied' in proc.stdout+proc.stderr:
        raise ValueError('runtime_access_denied：当前进程无法连接 Orca 运行时。请在对应 Bot 主聊天运行受管操作，CEO专用操作使用本人独立终端。无需重启或更改 Bot 权限。')
    if proc.returncode:
        try:detail=json.loads(proc.stdout).get('error',{}).get('code','')
        except (ValueError,AttributeError):detail=''
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',str(detail)):detail=''
        raise ValueError(f'{cmd} {args[2] if cmd=="bot item" else ""} 失败 {detail} (exit {proc.returncode})，核对原单和请求参数。')
    obj = json.loads(proc.stdout.lstrip('\ufeff'))
    check(isinstance(obj,dict) and obj.get('ok') is not False,cmd+' 返回错误')
    body=obj.get('result',obj)
    check(isinstance(body,dict),cmd+' 返回格式不兼容')
    return body

def atomic(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data,str):
        data=data.encode('utf-8')
    with tempfile.NamedTemporaryFile(dir=file.parent,delete=False) as handle:
        temp=Path(handle.name)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temp,file)
    finally:
        temp.unlink(missing_ok=True)

@contextmanager
def lock(file):
    file.parent.mkdir(parents=True,exist_ok=True)
    check(not file.is_symlink(), '锁文件不得是符号链接')
    with file.open('a+b') as fp:
        try:
            if os.name=='nt':
                import msvcrt
                if fp.tell()==0:
                    fp.write(b'0')
                    fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fp,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as err:
            raise ValueError('另一进程正在操作，请稍后重试') from err
        yield

from datetime import datetime,timezone,timedelta
import hashlib
TZ=timezone(timedelta(hours=8))
BASE=Path(__file__).resolve().parent
ROOT=BASE.parent
def configure(company):
    global COMPANY,PROJECTS,TEAMS,NAMES
    COMPANY=registry.validate(company)
    PROJECTS={p['code']:p for p in COMPANY['projects']}
    TEAMS={k:p['members'] for k,p in PROJECTS.items()}
    NAMES=[COMPANY['commander']]+sum(TEAMS.values(),[])

configure(registry.parse((BASE/'company.json').read_text(encoding='utf-8')))
OPEN={'planned','working','waiting','in_progress'}
STATES=OPEN|{'needs_you','done','canceled'}
def now():
    return datetime.now(TZ)
def stamp():
    return now().isoformat(timespec='seconds')
def dump(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(x):
    if not isinstance(x,bytes):
        x=dump(x).encode()
    return hashlib.sha256(x).hexdigest()
def safe(path):
    path=Path(path).expanduser()
    check(path.is_absolute() and '..' not in path.parts,'请用绝对路径或 ~/ 路径')
    for p in [path,*path.parents]:
        check(not p.is_symlink() and not getattr(p,'is_junction',lambda:False)(),'目录或文件为链接 '+str(p))
    return path
def read(path):
    return registry.parse(safe(path).read_text(encoding='utf-8-sig'))
def runtime():
    return safe(ROOT/'.orca-hq-v4')
def binding():
    b=read(runtime()/'binding.json')
    check(b['projects']==COMPANY['projects'] and set(b['ids'])==set(b['folders'])==set(NAMES),'项目、角色或绑定变化')
    check(b.get('config_hash')==digest(COMPANY) and read(BASE/'company.json')==COMPANY,'配置已改变，请重启当前程序')
    check(len(set(b['ids'].values()))==len(NAMES) and len(set(b['folders'].values()))==len(NAMES),'Bot ID 或目录重复')
    check(all(Path(f).name==f and f not in ('.','..','') for f in b['folders'].values()),'Bot 目录非法')
    return b
def roster(ids=None,actor=None):
    rows=cli('bot','list')['bots']
    found={}
    for name in NAMES:
        matches=[x for x in rows if not x.get('server') and x['name'].casefold()==name.casefold()]
        check(len(matches)==1 and matches[0]['name']==name,'本机 Bot 缺失或重名 '+name)
        found[name]=matches[0]
    current={k:v['id'] for k,v in found.items()}
    check(all(current.values()) and len(set(current.values()))==len(NAMES),'Bot ID 无效')
    if ids is not None:
        check(current==ids,'Bot ID 变化，停止。请核对团队绑定')
    if actor:
        check([x['name'] for x in rows if x.get('self') is True]==[actor] and not found[actor].get('paused'),'需要在 '+actor+' 本人的 Orca 会话运行')
    if actor=='':check(not any(x.get('self') for x in rows),'请在CEO的独立终端操作')
    return found
def items(name,ids,prefix=''):
    cursor=None
    seen=set()
    pages=set()
    while True:
        data=cli('bot','item','list','--bot',name,'--limit','100','--all',*(['--cursor',cursor] if cursor else []))
        check(data.get('botId',ids[name])==ids[name],'列表归属变化')
        for row in data['items']:
            if not row['title'].startswith(prefix): continue
            n=row['number']
            check(type(n) is int and n>0 and n not in seen and row['uid'] and type(row['version']) is int,'分页或任务标识异常，请稍后重读')
            seen.add(n)
            check(row['owner']['botId']==ids[name],'任务身份不符')
            row['status']=row['status'].replace('-','_')
            check(row['status'] in STATES,'未知状态，暂停')
            if not row.get('description') and name in ['Commander',*(p['lead'] for p in PROJECTS.values())]:
                full=cli('bot','item','show',n)['item']
                check((row['uid'],row['version'])==(full['uid'],full['version']),'同步时版本变化，请重试')
                row['description']=full.get('description') or ''
            yield row
        cursor=data.get('nextCursor')
        if not cursor:break
        check(cursor not in pages,'分页游标重复')
        pages.add(cursor)
def owner_wait(row):
    return row['status']=='needs_you' or ((row.get('assignee') or {}).get('kind')=='owner' and row['status'] in OPEN)

def approval_scope(uid,spec,ids):
    # New, unrelated projects must never invalidate approvals for existing participants.
    routes={}
    for code,p in PROJECTS.items():
        if code not in spec:continue
        routes[code]=dict(project=p['project_id'],lead=ids[p['lead']],visibility=p['visibility'],
            plan=[[step,ids[p['stages'][step]],sorted(p['depends_on'].get(step,[]))] for step in p['cross_plan']])
    return digest([uid,spec,ids[COMPANY['commander']],routes])

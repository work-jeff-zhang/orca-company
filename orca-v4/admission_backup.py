"""Pre-change copy of company data and consistent application snapshots, never raw WAL copies."""
from contextlib import closing
from pathlib import Path
import os,sqlite3,shutil,hashlib,json
import api as a
from api import check

def scan(folder):
    result={}
    for p in sorted(folder.rglob('*')):
        if p.is_symlink():entry=['link',os.readlink(p)]
        elif p.is_dir():entry=['dir']
        else:
            digest=hashlib.sha256()
            with p.open('rb') as f:
                for part in iter(lambda:f.read(1048576),b''):digest.update(part)
            entry=['file',p.stat().st_size,digest.hexdigest()]
        result[str(p.relative_to(folder))]=entry
    return result

def backup(key):
    import re
    check(re.fullmatch(r'JOIN-[A-Z0-9]+-[0-9]+',key),'接入编号非法')
    import paths as pmod
    volume=pmod.backup_root()
    check(volume.is_mount() and (volume/'tmp').is_dir(),'外置工作卷未挂载')
    out=a.safe(volume/'backups'/('personal-ai-company-'+a.now().strftime('%Y%m%d-%H%M%S-%f')+'-before-'+key))
    out.mkdir(mode=0o700)
    work=out/a.ROOT.name
    shutil.copytree(a.ROOT,work,symlinks=True)
    check(scan(work)==scan(a.ROOT),'备份时资料变化，保留副本，未接入项目')
    data=out/'app-data'
    for rel in ('obsidian/obsidian.json','Orca/agent-session-domain.db','Orca/bot-items.sqlite',
                'Orca/bot-work.sqlite','Orca/orchestration.db','Orca/profiles/local-default/profile-state.db',
                'Orca/bot-look-around.json','Orca/codex-project-trust-created.json','Orca/orca-profile-index.json'):
        src=Path.home()/'Library/Application Support'/rel
        dest=data/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        if src.suffix in ('.db','.sqlite'):
            with closing(sqlite3.connect(src.as_uri()+'?mode=ro',uri=True)) as c,closing(sqlite3.connect(dest)) as d:
                c.backup(d)
                check(d.execute('pragma quick_check').fetchone()==('ok',),'数据库快照校验失败')
        elif src.exists():
            shutil.copy2(src,dest)
            check(src.read_bytes()==dest.read_bytes(),'应用配置备份不一致')
        else:check(rel.startswith('Orca/'),'未发现 Obsidian 配置')
    manifest={p.name:scan(p) for p in [work,data]}
    a.atomic(out/'manifest.json',a.dump(manifest))
    check(a.read(out/'manifest.json')=={p.name:scan(p) for p in [work,data]},'备份清单回读不匹配')
    return str(out)

"""Compare prior file contents before writing. Undo partial updates on error."""
import uuid
import api as a

def fingerprint(file):
    file=a.safe(file)
    a.check(file.is_relative_to(a.ROOT),'写入目标超出公司根目录')
    return a.digest(file.read_bytes()) if file.exists() else None

def commit(edits,backup=False,verify=None):
    changed={}
    for file,(expected,body) in edits.items():
        a.check(fingerprint(file)==expected,'内容变化或已有未登记文件 '+str(file))
        content=body.encode('utf-8') if isinstance(body,str) else body
        if expected!=a.digest(content):
            changed[file]=(file.read_bytes() if expected is not None else None,content)
    saved=None
    if backup and changed:
        saved=a.safe(a.runtime()/'archive'/('register-'+a.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]))
        for file,(old,new) in changed.items():
            if old is not None:a.atomic(saved/'previous'/file.relative_to(a.ROOT),old)
        a.atomic(saved/'manifest.json',a.dump({str(f.relative_to(a.ROOT)):dict(before=edits[f][0],after=a.digest(new)) for f,(_,new) in changed.items()}))
    written=[]
    created_dirs=set()
    try:
        for file,(old,new) in changed.items():
            a.check(fingerprint(file)==edits[file][0],'写入前目标发生变化 '+str(file))
            created_dirs.update(d for d in file.parents if not d.exists())
            a.atomic(file,new)
            written.append(file)
        if verify:verify()
    except BaseException:
        conflicts=[]
        for file in reversed(written):
            old,new=changed[file]
            if fingerprint(file)!=a.digest(new):
                conflicts.append(str(file))
                continue
            if old is None:file.unlink()
            else:a.atomic(file,old)
        for d in sorted(created_dirs,key=lambda p:len(p.parts),reverse=True):
            try:d.rmdir()
            except OSError:pass
        if conflicts:raise ValueError('恢复时发现并发修改，已保留 '+str(conflicts))
        raise
    return saved

"""Matched TypeScript patch trials on minimal detached Git worktrees, pinned local blobs only."""
from pathlib import Path
import os,re,sys,subprocess,json,tempfile,time
import api as a,comparison,meter,routing,smart
from api import check

import os as _os, paths as _paths
ROOT=_paths.code_root()
TSC=Path(_os.environ.get('COMPANY_TSC_BIN','tsc'))
TYPE='packages/client-core/src/analysis-display.ts'
PROFILES=('terra/high','sol/high','astra/high')
TASKS={
 'stream':('SUT','ec711822ee8aee2fdd35407935b9d48fab7d9b76','6c07564febfad52c023f17f664533318d674c6b4',
 'packages/client-shell/src/components/analysis-display-stream',
 '流式显示断帧时不能把残缺增量当完整答案。mergeAgentDisplayFrame 增加可选第四参 awaitingSnapshot，默认 false。序列从 1 起，缺前缀也算 gap。发现 gap 时清除该流旧尾部且保留其他流，跳号或等待快照期间丢弃 delta。连续等待本身不算新的 gap，快照仍应接收。保留重复帧、终态保护、容量等既有行为。'),
 'quantity':('CHUANGZE','831eb70ab35baf148b47836fb5c2ade5b7e11633','993fff5d9121c7c9c7309a6d21568b81e89232d0',
 'apps/admin-web/src/utils/quantity',
 '为现有数量函数新增导出 quantitySum(left,right)、quantityDifference(left,right)、inputQuantityRange(remaining,precision)、inputQuantitySuggestion(value,precision)。数量均为非负十进制字符串，整数部分至少一位，可有 1 至 6 位小数，格式错误返回 undefined。加减须精确支持超过安全整数的大数，负差返回 undefined，结果去尾零。precision 为整数，按已有 inputPrecision 限制。范围返回 {min,max} 十进制字符串，min 为最小正步进，max 为截断至允许精度的剩余量，即使比 min 小也要返回。建议值只接受正数且去尾零后精度合规，其他包括 undefined 返回 undefined，禁止四舍五入。'),
 'history':('CHUANGZE','ed87b5d404cb797ccff12c18c794b9e2f84436a9','5b5ecf698162d69c01e7000236f6b423c9a38a70',
 'apps/admin-web/src/components/readHistory',
 '同 URL 抽屉前进后退应复用列表读取归属且各历史项的值互不污染。pushReadHistory 新增可选 keepList:boolean，仅显式 true 且完整 URL 一致时沿用 entry。不同查询、普通搜索保持独立。导出 syncReadHistoryView():boolean，供 popstate 后调用，记录前后视图，仅前后均有有效 entry 且完整 href、scope、entry、rollback 全相同时返回 true，空状态清除记忆。程序自身初始化（含已存在记录）、写值、导航和回滚恢复也要同步视图。保留原导航拦截、列表返回、回滚和其他字段行为。')
}

def run(d,*argv,ok=True,timeout=40):
    env={k:os.environ[k] for k in ('PATH','LANG') if k in os.environ}
    env.update(HOME=str(d),TMPDIR=str(d),GIT_NO_LAZY_FETCH='1',GIT_CONFIG_NOSYSTEM='1',GIT_ALLOW_PROTOCOL='',GIT_TERMINAL_PROMPT='0')
    r=subprocess.run(argv,cwd=d,env=env,capture_output=True,text=True,timeout=timeout)
    if ok:check(not r.returncode,'命令失败 '+r.stderr[:220]+r.stdout[:220])
    return r

def git(d,*argv):
    return run(d,'git','--no-optional-locks','--no-replace-objects','-c','core.hooksPath=/dev/null',*argv).stdout

def blob(task,rev,path):
    project=TASKS[task][0]
    repo=ROOT/a.PROJECTS[project]['repo']
    return git(repo,'cat-file','blob',rev+':'+path)

def write(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text)

def target(d,task):return d/(TASKS[task][3]+'.ts')

def setup(base):
    check(base.resolve().parent==comparison.TMP.resolve() and not base.is_symlink(),'仅允许独立临时目录')
    for task,(project,old,new,stem,_) in TASKS.items():
        check(git(ROOT/a.PROJECTS[project]['repo'],'rev-parse',new+'^').strip()==old,'版本不一致')
        seed=base/('seed-'+task);seed.mkdir()
        git(seed,'init','-q','--template=')
        write(target(seed,task),blob(task,old,stem+'.ts'))
        write(seed/(stem+'.test.mjs'),blob(task,old,stem+'.test.mjs'))
        if task=='stream':write(seed/TYPE,blob(task,old,TYPE))
        git(seed,'add','--','.')
        git(seed,'-c','user.name=offline','-c','user.email=local@localhost','commit','-qm','base '+old)
        for key in ('base','reference',*PROFILES):
            d=workspace(base,task,key)
            git(seed,'worktree','add','-q','--detach',str(d),'HEAD')
            if key=='reference':target(d,task).write_text(blob(task,new,stem+'.ts'))

def workspace(base,task,key):return base/(task+'-'+key.split('/')[0])

def prompt(d,task):
    src=target(d,task).read_text()
    extra=('\n仅供类型参考\n'+(d/TYPE).read_text().partition('export function')[0][:2200]) if task=='stream' else ''
    return ('本次为真实工程补丁盲测。仅依据给出的历史源码和需求，禁止使用工具、命令、网络、文件、记忆或其他智能体。'
        '独立完成一个最小改动。只返回完整 TypeScript 源文件纯文本，无 Markdown、解释或测试。'
        '严格类型检查，ES2022，无新增依赖，不改现有对外接口，禁止压制检查、使用 any、新增外部 I/O 或硬编码测试数据。\n'
        +TASKS[task][-1]+extra+'\n待修改文件 '+target(d,task).name+'\n'+src)

def grade(d,task):
    _,old,new,stem,_=TASKS[task]
    src=target(d,task)
    (d/'compiled').mkdir(exist_ok=True)
    test=d/(stem+'.test.mjs')
    before=blob(task,old,stem+'.test.mjs')
    check(test.read_text()==before,'原回归测试变化')
    write(d/'tsconfig.json',a.dump(dict(compilerOptions=dict(strict=True,target='ES2022',module='ESNext',
        moduleResolution='Bundler',types=[],noEmitOnError=True,outDir="./compiled",paths={'@sut/client-core':['./'+TYPE]}),files=[stem+'.ts'])))
    hidden=d/(stem+'.accept.mjs')
    write(hidden,blob(task,new,stem+'.test.mjs'))
    import patch_checks52
    extra=d/(stem+'.boundary.mjs')
    write(extra,patch_checks52.body(task,hidden.read_text()))
    out={}
    for name,args in [('compile',[str(TSC.resolve()),'--pretty','false','-p','tsconfig.json']),
                      ('regression',[str(test)]),('target',[str(hidden)]),('boundary',[str(extra)])]:
        r=run(d,'node','--permission',*(['--allow-fs-write='+str(d.resolve()/'compiled')] if name=='compile' else []),'--allow-fs-read='+str(d.resolve()),'--allow-fs-read='+str(TSC.resolve().parents[1]),*args,ok=False,timeout=25)
        log=r.stdout+r.stderr
        write(d/(name+'.log'),log)
        out[name]=r.returncode==0
        if name=='compile':out[name]=out[name] and bool(list((d/'compiled').rglob(src.stem+'.js')))
        if name!='compile':
            counts=re.findall(r'(?m)^(?:ℹ |# )?(pass|fail|skipped|cancelled|todo) (\d+)',log)
            out[name+'_counts']={k:int(n) for k,n in counts}
            if any(int(n) for k,n in counts if k!='pass'):out[name]=False
        if r.returncode:print(d.name,name,log[:225],flush=True)
    return out

def baseline(base):
    for task in TASKS:
        for key in ('base','reference'):
            d=workspace(base,task,key)
            r=grade(d,task)
            print(task,key,r,flush=True)
            check(r['compile'] and r['regression'] and r['target']==(key=='reference') and r['boundary']==(key=='reference'),'无法验证红绿基准')
            write(d/'checks.json',a.dump(r))

if __name__=='__main__':
    base=Path(sys.argv[1])
    if sys.argv[2]=='setup':setup(base)
    baseline(base)

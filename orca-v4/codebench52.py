"""Reproducible evidence for one-shot patches. Persist hashes and verdicts, not private source."""
import re,math
from pathlib import Path
import api as a,routing,worktree52 as w,patch_checks52
from api import check

GATES=('compile','regression','target','boundary')
NAMES={'stream':'断帧恢复','quantity':'精确数量运算','history':'列表历史与抽屉'}
def suite_id():
    return a.digest([w.TASKS,w.PROFILES,patch_checks52.EXTRA,'one-shot-v1'])

def inspect(base,key,task):
    d=w.workspace(base,task,key)
    rec=a.read(d/'trial.json')
    src=w.target(d,task)
    original=w.workspace(base,task,'base')
    check(rec['source']==a.digest(w.target(original,task).read_bytes()) and rec['prompt']==a.digest(w.prompt(original,task)),'不同源输入')
    check(rec['task']==task and rec['profile']==key and rec['patch']==a.digest(src.read_bytes()),'提交不匹配')
    changed=w.git(d,'diff','--name-only').splitlines()
    check(changed==[str(src.relative_to(d))],'修改范围错误')
    diff=w.git(d,'diff','-U0')
    additions='\n'.join(line[1:] for line in diff.splitlines() if line.startswith('+') and not line.startswith('+++'))
    check(not re.search(r'(?m)^\s*import\b|require\s*\(|\b(?:process|globalThis|fetch|eval|Function|Deno|Bun|WebAssembly)\b|import\s*\(|@ts-(?:ignore|nocheck)|<reference|node:',additions),'需先检查新增依赖或外部调用')
    return rec,diff

def collect(base,key,task):
    rec,diff=inspect(base,key,task)
    d=w.workspace(base,task,key)
    result=w.grade(d,task)
    check(a.digest(w.target(d,task).read_bytes())==rec['patch'],'编译后补丁变化')
    logs={g:a.digest((d/(g+'.log')).read_bytes()) for g in GATES}
    row=dict(rec,checks=result,logs=logs,diff=a.digest(diff),added=sum(l.startswith('+') for l in diff.splitlines())-1,
        removed=sum(l.startswith('-') for l in diff.splitlines())-1)
    w.write(d/'graded.json',a.dump(row))
    return row

def build(base,reviews,pilot):
    rows=[];baselines={}
    for task in w.TASKS:
        baselines[task]={label:a.read(w.workspace(base,task,label)/'checks.json') for label in ('base','reference')}
        for key in w.PROFILES:
            d=w.workspace(base,task,key)
            rec,diff=inspect(base,key,task)
            row=a.read(d/'graded.json')
            check(all(rec[k]==row[k] for k in rec) and row['diff']==a.digest(diff),'评测后修改')
            check(all(row['logs'][g]==a.digest((d/(g+'.log')).read_bytes()) for g in GATES),'测试记录变化')
            approved,reason=reviews[d.name]
            rows.append(dict(row,review=approved,note=reason))
    return dict(suite=suite_id(),baselines=baselines,rows=rows,results=score(rows,baselines),excluded=pilot)

def score(rows,baselines):
    results={}
    check(len(rows)==len(w.TASKS)*len(w.PROFILES),'实测批次不完整')
    for task in w.TASKS:
        red=baselines[task]['base'];green=baselines[task]['reference']
        check(red['compile'] and red['regression'] and not red['target'] and not red['boundary']
              and all(green[k] for k in GATES),'红绿基准失败')
        batch=[r for r in rows if r['task']==task]
        check({r['profile'] for r in batch}==set(w.PROFILES) and len({(r['prompt'],r['source']) for r in batch})==1,'未匹配相同输入')
        for row in batch:
            k=row['profile'];checks=row['checks']
            check(all(row[x]==y for x,y in routing.selection(k).items()) and 'error' not in row,'模型或调用异常')
            check(type(row['elapsed']) in (float,int) and math.isfinite(row['elapsed']) and row['elapsed']>0,'计时异常')
            check(type(row['review'])==bool and row['note'].strip() and all(type(checks[g])==bool for g in GATES),'缺少核验')
            for value in [row['prompt'],row['source'],row['patch'],row['diff'],*[row['logs'][g] for g in GATES]]:
                check(re.fullmatch('[a-f0-9]{64}',value),'摘要无效')
            complete=row['review'] and all(checks[g] and (g=='compile' or checks[g+'_counts']==green[g+'_counts']) for g in GATES)
            result=results.setdefault(k,dict(passed=[],seconds={},total=len(w.TASKS)))
            if complete:result['passed'].append(task)
            result['seconds'][task]=row['elapsed']
    return results

def verify(data):
    check(suite_id()==data['suite'] and data['results']==score(data['rows'],data['baselines']),'代码评测结果不一致')

def summary(data):
    for key in w.PROFILES:
        result=data['results'][key]
        yield [key,*[('通过' if t in result['passed'] else '未通过')+' · '+str(result['seconds'][t])+' 秒' for t in w.TASKS],
               str(len(result['passed']))+'/'+str(result['total'])]


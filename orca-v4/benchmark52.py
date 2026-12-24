"""Offline engineering set. Never invoke clients, run repository code or write to the model ledger."""
from collections import Counter
from pathlib import Path
import json,os,re,subprocess,sys
import api as a,smart
from api import check
from engineering52 import PINS,CASES

import paths as _paths
ROOT=_paths.code_root()
INSTRUCTION='仅按各题条件作答。全部下标从1开始，是为1，否为0。每题均返回整数数组，键为题号。'
def cases():
    check(set(PINS)==set(CASES) and len(PINS)==5,'项目集不完整')
    seen=set()
    for project,rows in CASES.items():
        check(len(rows)==10,'每项目应有十题 '+project)
        for index,(path,symbol,level,title,question,answer) in enumerate(rows,1):
            key=f'{project}-{index:02}'
            ref=(project,path,symbol)
            check(ref not in seen and question not in seen and answer and all(type(x)==int for x in answer),key+' 重复或答案无效')
            seen.update([ref,question])
            yield key,project,path,symbol,level,title,question,answer

def questions():
    return dict(suite=a.digest([PINS,CASES,INSTRUCTION]),instruction=INSTRUCTION,
                questions={k:q for k,_,_,_,_,_,q,_ in cases()})

def source(project,path):
    repo=a.PROJECTS[project]['repo']
    check(re.fullmatch(r'[\w.-]+/[\w.-]+',repo) and '..' not in repo,'仓库配置无效')
    check(re.fullmatch('[a-f0-9]{40}',PINS[project]) and not Path(path).is_absolute() and '..' not in Path(path).parts,'题目来源无效')
    result=subprocess.run(['git','--no-optional-locks','--no-replace-objects','-C',str(ROOT/repo),
                           'cat-file','blob',PINS[project]+':'+path],capture_output=True,timeout=10,
                          env=dict(os.environ,GIT_NO_LAZY_FETCH='1',GIT_ALLOW_PROTOCOL='',GIT_TERMINAL_PROMPT='0'))
    check(result.returncode==0,project+' 本地缺少固定提交或文件 '+path)
    return result.stdout.decode()

def verify():
    files={};counts=Counter();tiers=Counter()
    quota={'codex':dict(windows=[dict(remaining=80)])}
    state={'benchmark':[],'events':[]}
    for key,project,path,symbol,level,title,_,_ in cases():
        ref=(project,path)
        if ref not in files:files[ref]=source(*ref)
        pattern=(r"""(?m)^\s*test\(['"]"""+re.escape(symbol)+r"""['"],""" if path.endswith('.mjs')
                 else r'(?m)^\s*(?:func|fn)\s+'+re.escape(symbol)+r'\s*\(')
        check(len(re.findall(pattern,files[ref]))==1,key+' 未唯一匹配 '+symbol)
        task=smart.classify(title,private=True)
        dual=level in ('complex','critical')
        check(task['level']==level and task['dual']==dual and task['sensitivity']=='restricted',key+' 调度不符 '+str(task))
        for purpose in (['work','review'] if dual else ['work']):
            rows=smart.rank(task,quota,state,purpose=purpose,allow_external=True)
            check(len(rows)==(2 if purpose=='review' else 1) and all(r[2]['agent']=='codex' for r in rows)
                  and len({r[2]['model'] for r in rows})==len(rows),key+' 私有路由异常')
        counts[project]+=1;tiers[level]+=1
    return dict(suite=questions()['suite'],references=counts,files=len(files),routing=tiers,model_calls=0)

def unique(items):
    obj={}
    for k,v in items:
        check(k not in obj,'输入包含重复字段')
        obj[k]=v
    return obj

def score(raw):
    check(len(raw)<=1000000,'答卷过大')
    data=json.loads(raw,object_pairs_hook=unique)
    q=questions()
    check(type(data)==dict and set(data)=={'suite','runs'} and data['suite']==q['suite'],'题集版本不匹配')
    runs=data['runs']
    check(type(runs)==dict and 1<=len(runs)<=32,'请提供一至三十二组答卷')
    results={}
    for name,answers in runs.items():
        check(re.fullmatch(r'[\w./-]{1,80}',name) and type(answers)==dict and answers.keys()==q['questions'].keys(),'题号不全或答卷名称无效')
        project_scores=dict.fromkeys(PINS,0);missed=[];failed=[]
        for k,project,_,_,_,_,_,gold in cases():
            value=answers[k]
            check(value is None or type(value)==list and all(type(x)==int for x in value),k+' 应为整数数组，调用失败填 null')
            if value==gold:project_scores[project]+=1
            else:missed.append(k)
            if value is None:failed.append(k)
        results[name]=dict(correct=sum(project_scores.values()),total=len(answers),by_project=project_scores,
                           incorrect=missed,failed=failed)
    return dict(suite=data['suite'],results=results)

def command(action):
    if action=='verify':out=verify()
    elif action=='questions':out=questions()
    else:out=score(sys.stdin.read(1000001))
    print(a.dump(out))

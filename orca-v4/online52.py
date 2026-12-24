"""Run the fixed 50 synthetic engineering questions via the two membership clients.
Each batch has five questions per domain. No project names, code, paths or solutions are sent.
"""
from pathlib import Path
import json,sys,time,tempfile,subprocess,concurrent.futures
import api as a,benchmark52 as b,comparison,meter,smart,routing
from api import check

def profiles():
    return list(dict.fromkeys(k for family in ('families','secondary') for keys in smart.rules()[family].values() for k in keys))

def paper(part):
    check(part in (0,1),'未知批次')
    q=b.questions()
    pairs=list(q['questions'].items())[part::2]
    mapping={f'Q{i:02}':k for i,(k,v) in enumerate(pairs,1)}
    text={key:q['questions'][k] for key,k in mapping.items()}
    prompt=('仅处理以下合成工程测试，不使用工具、文件、网络、记忆或其他智能体。'+q['instruction']+
            '只输出一个 JSON 对象，直接以 Q01 至 Q25 为键，不得含解释或 Markdown。每题独立。\n'+a.dump(text))
    check(not any(k in prompt for k in b.PINS) and len(text)==25,'题面异常')
    return mapping,prompt

def parse(text,mapping):
    data=json.loads(text.strip().removeprefix(chr(96)*3+'json').removeprefix(chr(96)*3).removesuffix(chr(96)*3).strip(),object_pairs_hook=b.unique)
    check(type(data)==dict and data.keys()==mapping.keys(),'答卷题号不符')
    check(all(type(v)==list and len(v)<=64 and all(type(n)==int for n in v) for v in data.values()),'答卷格式异常')
    return {mapping[k]:v for k,v in data.items()}

def measure(key,part):
    sel=routing.selection(key)
    mapping,prompt=paper(part)
    record=dict(profile=key,part=part,**sel,at=a.stamp(),suite=b.questions()['suite'],prompt=a.digest(prompt))
    start=time.monotonic()
    with tempfile.TemporaryDirectory(dir=comparison.TMP,prefix='orca52-') as tmp:
        try:
            text,usage=comparison.call(sel['model'],sel['effort'],prompt,Path(tmp),240)
        except subprocess.TimeoutExpired:record['error']='timeout'
        except (ValueError,OSError,KeyError) as exc:
            print(key,'client exception',type(exc).__name__,flush=True)
            record['error']='client'
        else:
            record['tokens']={k:n for k,n in usage.items() if type(n)==int and k.endswith('tokens')}
            try:record['answers']=parse(text,mapping)
            except ValueError:record['error']='format'
    record['elapsed']=round(time.monotonic()-start,2)
    return record

def run(directory,keys):
    check(directory.resolve().parent==comparison.TMP.resolve() and directory.is_dir() and not directory.is_symlink(),'需使用独立临时目录')
    check(keys and set(keys)<=set(profiles()) and len(set(keys))==len(keys),'未知档位')
    pending=[]
    for part in (0,1):
        for key in keys:
            dest=directory/(key.replace('/','-')+'-'+str(part)+'.json')
            if not dest.exists():pending.append((key,part,dest))
    def lane(agent):
        for key,part,dest in pending:
            if routing.selection(key)['agent']!=agent:continue
            q=meter.probe([agent])[agent]
            print(agent,key,part,'quota',smart.remaining(q),flush=True)
            check(smart.remaining(q)>routing.policy()['stop'],'额度未知或不足 '+agent)
            row=measure(key,part)
            with dest.open('x') as f:f.write(a.dump(row))
            print(key,part,row['elapsed'],row.get('error','complete'),flush=True)
            if row.get('error')=='client':break
    with concurrent.futures.ThreadPoolExecutor(2) as pool:list(pool.map(lane,['codex','antigravity']))

if __name__=='__main__':
    run(Path(sys.argv[1]),sys.argv[2:])

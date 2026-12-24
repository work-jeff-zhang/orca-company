"""Isolated single-shot runs. The harness writes one source file, never a model-supplied command."""
from worktree52 import TASKS,PROFILES,workspace,target,prompt,git,comparison,Path
import api as a,os,re,json,subprocess,sys,tempfile,time,smart,meter,routing
from api import check

def trial(base,key,task):
    d=workspace(base,task,key);dest=d/'trial.json'
    check(not dest.exists() and not git(d,'status','--porcelain'),'已执行或工作树已变化')
    for k in ('base','reference'):
        proof=a.read(workspace(base,task,k)/'checks.json')
        check(proof['compile'] and proof['regression'] and proof['target']==(k=='reference'),'基线未通过')
    spec=prompt(d,task);src=target(d,task)
    check(spec==prompt(workspace(base,task,'base'),task),'输入不一致')
    sel=routing.selection(key)
    check(sel['agent']=='codex','私有项目仅限 Codex')
    q=meter.probe(['codex'])['codex']
    n=smart.remaining(q)
    print(key,task,'quota',n,flush=True)
    check(n>routing.policy()['stop'],'额度不足或未知')
    rec=dict(profile=key,task=task,**sel,prompt=a.digest(spec),source=a.digest(src.read_bytes()),at=a.stamp(),remaining=n)
    start=time.monotonic()
    args=['codex','exec','--disable','shell_tool','--disable','unified_exec','--disable','plugins',
          '--disable','apps','--disable','multi_agent','-c','web_search="disabled"','--ignore-user-config','--ephemeral','--skip-git-repo-check','--sandbox','read-only',
          '--model',sel['model'],'-c','model_reasoning_effort="'+sel['effort']+'"','--json','-']
    env={k:v for k,v in os.environ.items() if k in ('HOME','USER','LANG','PATH','LOGNAME','SHELL','TMPDIR','CODEX_HOME','TERM','XDG_CONFIG_HOME','HTTPS_PROXY','HTTP_PROXY','NO_PROXY')}
    try:
        p=subprocess.run(args,cwd=d,env=env,input=spec,capture_output=True,text=True,timeout=240)
        check(p.returncode==0,'client')
        seq=[json.loads(x) for x in p.stdout.splitlines() if x.startswith('{')]
        items=[v['item'] for v in seq if v.get('type')=='item.completed']
        rec['item_types']=sorted(set(v['type'] for v in items))
        check(not any(v['type'] in ('command_execution','file_change','mcp_tool_call','web_search','collab_tool_call','dynamic_tool_call') for v in items),'unexpected_tool')
        check(any(v.get('type')=='turn.completed' for v in seq),'incomplete')
        messages=[v['text'] for v in items if v['type']=='agent_message']
        check(messages,'empty')
        text=messages[-1].strip()
        if text.startswith(chr(96)*3):
            m=re.fullmatch(r'\x60{3}(?:typescript|ts)?\s*\n(.*?)\n\x60{3}',text,re.S)
            check(m,'format')
            text=m[1]
        check(0<len(text)<30000 and '\0' not in text,'size')
        check(not git(d,'status','--porcelain'),'side_effects')
        src.write_text(text+'\n')
        rec.update(patch=a.digest(src.read_bytes()))
    except subprocess.TimeoutExpired:rec['error']='timeout'
    except (OSError,ValueError) as err:rec['error']=str(err)[:40]
    rec['elapsed']=round(time.monotonic()-start,2)
    with dest.open('x') as f:f.write(a.dump(rec))
    print(key,task,rec['elapsed'],rec.get('error','received'),flush=True)
    return rec

if __name__=='__main__':
    base=Path(sys.argv[1]);key=sys.argv[2]
    check(base.resolve().parent==comparison.TMP.resolve() and key in PROFILES,'目录或档位错误')
    for task in TASKS:
        if (workspace(base,task,key)/'trial.json').exists():continue
        row=trial(base,key,task)
        if row.get('error') in ('client','side_effects'):break

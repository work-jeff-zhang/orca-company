"""Small, project-scoped helper. Run in Lead's Orca chat only."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import bridge as b
import automation
import federation as fed

HOME=b.HOME
PENDING=HOME/'.v4-pending'

def encode(state, brief):
    return b.MARKER+json.dumps(state,ensure_ascii=False,separators=(',',':'))+'\n'+brief

def run(a):
    b.check(re.fullmatch(b.KEY,a.key) and len(a.key)<=65, '编号如 ' + b.PID + '-TEST-01，限大写英文、数字和短横线')
    bots=b.roster()
    b.check(bots[b.LEAD].get('self') is True,'必须在 Lead 自己的 Orca 会话内操作。核对 bot list 的 self 字段。')
    import governance, breaker
    if a.action in ('new','send'):
        breaker.assert_task_active(a.key)
        governance.guard(b.PROJECT,a.title+'\n'+a.brief+'\n'+a.done,
                         a.plan.split(',') if a.action=='new' else None,getattr(a,'step',None))
    rows=[r for r in b.items(bots) if r['key']==a.key]
    if '-CROSS-' in a.key and rows:
        head,=[r for r in rows if not r['step']]
        rows=fed.select(b.flow(head),rows)
    index={r['step']:r for r in rows}
    b.check(len(index)==len(rows), '同键重复，请CEO核对已有 Item，停止自动处理')
    master=index.get('')
    from hq_guard import verify
    verify(b,a.action,a.key,bots,master,rows)
    if master:
        b.check(master['role']==b.LEAD,'主单不归 Lead')
    if a.action!='status':
        b.check(all(r['role']==b.STAGES.get(r['step']) and (r.get('madeBy') or {}).get('botId')==bots[b.LEAD]['id']
                    for r in rows if r['step']), '子单角色或来源不符')
    if a.action=='status':
        print(json.dumps({'flow':b.flow(master) if master else None,
                          'items':[(r['step'],r['number'],r['role'],r['status']) for r in rows]},ensure_ascii=False))
        return
    if a.action=='new':
        plan=a.plan.split(',')
        b.api.registry.check_plan(b.PROJECT,plan)
        if master:
            old=b.flow(master)
            b.check(old and old['plan']==plan and master['name']==a.title and master.get('doneMeans')==a.done
                    and master['description'].partition('\n')[2]==a.brief, '同键要求变化，先核对原单')
            print('已有主单',master['number'])
            return
        b.check(not rows, '已有孤立子单，请核对')
        state=dict(plan=plan,accepted={})
        return add(a, '',encode(state,a.brief))
    if a.action=='advance' and master and master['status']=='done':
        return fed.reopen(b,master,b.flow(master),index,run)
    b.check(master and master['status'] in ('planned','waiting','in_progress')
            and (master.get('assignee') or {}).get('kind')!='owner','主单缺失、已关闭或需要CEO决定')
    state=b.flow(master)
    if a.action=='send' and state:governance.guard(b.PROJECT,master['description'].partition('\n')[2],state['plan'],a.step)
    b.check(state, '无法识别主单计划，切勿重复派单')
    def verified(s):
        return b.accepted(state,index[s]) and automation.valid(b.PROJECT,master,index[s],s,state)
    if a.action=='advance':return fed.advance(b,run,master,index,state)
    if a.action=='close':
        b.check(a.proof.strip(),'必须记录最终依据')
        b.check(set(index)==set(['']+state['plan']) and all(verified(s) for s in state['plan']),
                '仍有未验收、缺失或已更新的交付物')
        ext=breaker.externalize_comment(b.PID,a.key,master['number'],'已核对所有计划环节的交付版本。'+a.proof)
        cmd=['bot','item','set',master['number'],'--expected-version',master['version'],
             '--status','done','--comment',ext['comment']]
        if ext.get('vault_file'):
            cmd+=['--file',ext['vault_file']]
        b.cli(*cmd)
        print('主单已关闭',master['number'])
        return
    step=a.step
    b.check(step in state['plan'], '不在主单计划内')
    child=index.get(step)
    target=b.STAGES[step]
    if child:
        b.check(child['role']==target and (child.get('madeBy') or {}).get('botId')==bots[b.LEAD]['id'],
                '同键子单非本 Lead 指派或归属不符')
    for pred in b.api.registry.ancestors(b.PROJECT,step):
        b.check(pred in index and verified(pred),'上游尚未通过当前版本验收 '+pred)
    if a.action=='dev-evidence':
        b.check(child and child['status']=='done' and child['version']==a.version,'先核对当前DEV完成版本')
        b.check(not verified(step),'本阶段已验收，无需补证诊断')
        import dev_evidence
        return dev_evidence.preflight(b,master,child,state,a.plan_event)
    if a.action in ('accept','precheck','rework'):
        b.check(child and child['status']=='done' and child['version']==a.version, '先读真实成果，确认已关闭且版本未变化')
        if verified(step):
            b.check(a.action!='rework','该版已验收，不得恢复旧退回')
            print('已验收该版',child['number'])
            return
        fed.check_stage_proof(b,master,child,a.proof,step,index)
        if a.action=='precheck':
            prepared=automation.prepare(b.PROJECT,master,child,step,state,a.proof)
            print('纸面演练' if prepared is None else '本地证据检查通过，未启动模型，未验收')
            return
        if a.action=='rework':
            b.check('-CROSS-' in a.key and state['plan']==['DEV','QA'],'仅限已授权的跨项目阶段返工')
            fresh=automation.full(child)
            b.check(fresh.get('lastEventId')==a.close_event and fed.commit_id(governance.delivery(fresh))==a.commit,
                    '原关闭事件或完整提交号不匹配')
            decision=automation.recover_revision(b.PROJECT,master,fresh,step,state,a.proof,a.review)
            return fed.register_stage_revision(b,master,fresh,step,state,decision,json.loads(a.reports),a.proof)
        try:
            gate=automation.accept(b.PROJECT,master,child,step,state,a.proof)
        except fed.Revision as exc:
            return fed.register_stage_revision(b,master,child,step,state,exc.decision,exc.reports,a.proof)
        state.setdefault('gates',{})[step]=gate['event']
        downstream=[s for s in state['plan'] if step in b.api.registry.ancestors(b.PROJECT,s)]
        for child_step in downstream:
            state['accepted'].pop(child_step,None)
            state['gates'].pop(child_step,None)
        state['accepted'][step]=[child['uid'],child['version']]
        desc=encode(state,master['description'].partition('\n')[2])
        b.check(a.proof.strip(),'必须记录核验依据')
        b.cli('bot','item','set',master['number'],'--expected-version',master['version'],
              '--description',desc)
        saved=b.cli('bot','item','show',master['number'])['item']
        b.check(saved['uid']==master['uid'] and saved['description']==desc and saved['version']>master['version'],'验收版本未回读，不推进')
        b.cli('bot','item','comment',master['number'],'--text',f'验收 {step} · Item {child["number"]} · v{a.version} · '+a.proof)
        if gate['work']:automation.feedback(automation.latest(gate['work']),'accepted')
        print('已登记验收',step)
        if any(s in index for s in downstream):
            print('上游版本有变化，请再次核实并验收下游',downstream)
        return
    if child:
        if not child.get('description'):
            full=b.cli('bot','item','show',child['number'])['item']
            b.check(full['uid']==child['uid'] and full['version']==child['version'], '任务已更新，请重新核对')
            child['description']=full.get('description')
        b.check(child['name']==a.title and child.get('doneMeans')==a.done and
                child.get('description')==detail(a,master),'同键内容变化，核对原单，禁止重复派单')
        print('复用原单',child['number'],child['status'])
        return
    b.check(not bots[target].get('paused'), target+' 已暂停')
    from smart import classify
    task=classify(master['description'].partition('\n')[2]+'\n'+a.title+'\n'+a.brief+'\n'+a.done,stage=step,
                  private=b.PROJECT['visibility']=='private',cross='-CROSS-' in a.key)
    b.check(task['sensitivity']!='blocked','子单含敏感标识，先脱敏')
    print('分派识别',b.api.dump(task))
    a.slot=fed.current(state,step)
    add(a,step,detail(a,master))
    # The title and real item ID allow recovery even if the comment fails.
    b.cli('bot','item','comment',master['number'],'--text',f'已派 {step} 至 {target}，子单号 {a.number}')

def detail(a,master):
    return f'主单 {master["number"]}。结果写在本单，再回复原派单请求。\n'+automation.GUIDE+'\n'+a.brief

def add(a,step,description):
    slot=getattr(a,'slot',step)
    title='['+a.key+('/'+slot if step else '')+'] '+a.title
    b.check(len(title)<=190 and len(description)<18500 and len(a.done)<1850,'内容过长')
    b.check(all(s.strip() for s in (a.done,a.title,a.brief)),'标题、输入与验收标准不得为空')
    record=PENDING/(a.key+'_'+(slot or 'ROOT')+'.json')
    b.check(not record.exists(), '上次请求结果未知。查 Orca 原单并由CEO核实，禁止自动重发。')
    b.atomic(record,json.dumps(dict(key=a.key,step=step)))
    args=['--for','bot:'+b.STAGES[step]] if step else ['--status','in-progress']
    item=b.cli('bot','item','add',*args,'--title',title,'--description',description,'--done-means',a.done)['item']
    b.check(item['title']==title and isinstance(item['number'],int) and item.get('uid') and item['owner']['botId']==b.BIND['ids'][b.STAGES[step] if step else b.LEAD],'回执不符，暂停')
    a.number=item['number']
    record.unlink()
    print('已创建',title,'Item',item['number'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    for action in ('new','send','accept','precheck','close','status','advance','rework','dev-evidence'):
        s=sub.add_parser(action)
        s.add_argument('key')
        if action in ('send','accept','precheck','rework'):
            s.add_argument('step',choices=list(b.STAGES))
        if action=='dev-evidence':
            s.set_defaults(step='DEV')
            s.add_argument('--version',type=int,required=True)
            s.add_argument('--plan-event')
        if action=='new':
            s.add_argument('--plan',required=True)
        if action in ('new','send'):
            for option in ('title','brief','done'):
                s.add_argument('--'+option,required=True)
        if action in ('accept','precheck','rework'):
            s.add_argument('--version',type=int,required=True)
        if action in ('accept','precheck','close','rework'):
            s.add_argument('--proof',required=True)
        if action=='rework':
            s.add_argument('--review',required=True)
            s.add_argument('--close-event',required=True)
            s.add_argument('--commit',required=True)
            s.add_argument('--reports',required=True,help='原双评意见 JSON 数组，保留顺序')
    args=p.parse_args()
    with b.lock(HOME/'.v4-dispatch.lock'):
        run(args)

if __name__=='__main__':
    try:
        main()
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as e:
        sys.exit('未确认操作结果。先核对原单，切勿盲重试。'+str(e))

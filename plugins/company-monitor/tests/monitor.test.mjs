import {test} from 'node:test'
import assert from 'node:assert/strict'
import {bind51,approvalRefs} from '../src/company.mjs'
import {argsFor,botRunsOf,itemsOf,plansOf,rosterOf,workersOf,quotaFromAccounts} from '../src/cli.mjs'
import {handleRpc,TOOLS} from '../src/mcp-server.mjs'
import {evaluateAutoFailover,DEFAULT_FAILOVER_CONFIG} from '../src/failover.mjs'
import {projectView,stallDetector,unclosedDetector} from '../src/domain.mjs'
import {extractSessionModel} from '../src/telemetry.mjs'
import {pickBestChat} from '../src/actions.mjs'
import {collector} from '../src/collect.mjs'
import {messagesOf,messageView} from '../src/messages.mjs'
import {candidates,retryEvidence,historyStore} from '../src/resolution.mjs'
import {readHost} from '../src/host.mjs'
import {homedir} from 'node:os'
import {join} from 'node:path'

const projects=['SUT','CHUANGZE','IDP'].map(code=>({
  name:code, code, lead:code+'-Lead', members:[code+'-Lead',code+'-Dev'],
  stages:{DEV:code+'-Dev',QA:code+'-Dev'},depends_on:{QA:['DEV']}
}))
const names=['Commander',...projects.flatMap(p=>p.members)]
const ids=Object.fromEntries(names.map(n=>[n,'id-'+n]))
const folders=Object.fromEntries(names.map(n=>[n,n.toLowerCase()]))
const binding={projects,ids,folders}
const company={schema:'5.1',commander:'Commander',projects}
const config=bind51(company,binding)
const bots=names.map(name=>({name,id:ids[name],paused:false}))
const roster=rosterOf({bots},config)
const role=name=>config.roles.find(r=>r.name===name)
const key='CROSS-20261222-001'
const raw=(n,name,title,status='done',links=[])=>({
  number:n,uid:'uid-'+n,version:3,owner:{botId:ids[name]},title,status,links,
  madeBy:{botId:ids[name.split('-')[0]+'-Lead']},lastActivityAt:10000+n
})
const cross=[
  raw(18,'Commander','['+key+'] 联合核验','waiting'),
  raw(20,'SUT-Lead','[SUT-'+key+'] 子单'),
  raw(21,'CHUANGZE-Lead','[CHUANGZE-'+key+'] 子单'),
  raw(23,'SUT-Dev','[SUT-'+key+'/DEV] 开发'),
  raw(25,'SUT-Dev','[SUT-'+key+'/QA] 独立验证','done',[
    {kind:'dispatch',ref:'old',state:'completed',settledAt:30},
    {kind:'dispatch',ref:'new',state:'running',followUpOf:'old'}]),
  raw(28,'Commander','维护质量检查','in-progress',[{kind:'dispatch',ref:'maintenance',state:'running'}])
]
const parseItems=rows=>rows.map(x=>itemsOf({items:[x]},config.roles.find(r=>r.id===x.owner.botId)).list[0])
const workers=workersOf({workers:[
  {dispatchId:'new',state:'running',runId:'run-1',taskId:'t2',startedAt:45},
  {dispatchId:'maintenance',state:'running',startedAt:50}
]}).list
const sample=extra=>projectView({config,roster,items:parseItems(cross),workers,...extra})

test('V5.1 validates local identity, rejects drift and unsupported workflow',()=>{
  assert.equal(config.roles.length,7)
  assert.throws(()=>bind51({...company,schema:'5.2'},binding))
  assert.throws(()=>bind51(company,{...binding,ids:{...ids,Commander:ids['SUT-Dev']}}))
  assert.equal(rosterOf({bots:bots.map(b=>({...b,server:'remote'}))},config).length,0)
  assert.throws(()=>itemsOf({items:[cross[0]]},role('IDP-Lead')))
})
test('only fixed read-only queries pass the boundary',()=>{
  for(const cmd of ['check','send','resume','run','__proto__','worker-start']) assert.throws(()=>argsFor(cmd))
  assert.throws(()=>argsFor('items','--help'))
  assert.throws(()=>argsFor('open'))
  assert.deepEqual(argsFor('botRuns'),['worktree','ps','--limit','200','--json'])
  assert.throws(()=>argsFor('items','Commander','a b'))
  assert.deepEqual(argsFor('workers'),['orchestration','worker-list','--full','--environment','local','--json'])
  assert.equal(argsFor('items','Commander').includes('--all'),true)
})
test('#18 and #28 overlap, follow-up stays visible and is counted once',()=>{
  const m=sample({workers:[...workers,workers[0]]})
  assert.equal(m.goals.length,2)
  assert.equal(m.running,2)
  const g=m.goals.find(g=>g.root===18)
  assert.equal(g.items.length,5)
  assert.equal(g.running,1)
  assert.equal(g.items.find(i=>i.n===25).dispatches.some(d=>d.rel==='接续'&&d.from==='old'),true)
  assert.equal(m.members.find(i=>i.name==='Commander').goals.length,2)
  assert.equal(m.decisions.length,0)
  assert.equal(m.triggers.some(t=>t.kind==='条件触发'&&t.role==='Commander'),true)
})
test('verified HQ approval is a stage of #18 and keeps its own decision even when read first',()=>{
  const data={number:19,uid:'uid-19',bot:ids.Commander,key,stage:'contract',drill:false,answer:'canary'}
  const refs=(...rows)=>approvalRefs({schema:'4.5',rows})
  const items=parseItems([raw(19,'Commander','【跨项目审批】执行计划','needs-you'),cross[0]])
  const approvals=refs(data)
  assert.doesNotMatch(JSON.stringify(approvals),/canary/)
  const m=sample({items,approvals,workers:[]})
  assert.equal(m.goals.length,1)
  assert.equal(m.goals[0].root,18)
  assert.equal(m.goals[0].title,'联合核验')
  assert.equal(m.goals[0].status,'等我决定')
  assert.deepEqual(m.goals[0].items.map(i=>[i.n,i.stage]),[[18,''],[19,'计划审批']])
  assert.deepEqual(m.decisions.map(d=>[d.n,d.key]),[[19,key]])
  assert.equal(refs({...data,stage:'accept'})[0].stage,'验收审批')
  for (const change of [{uid:'other'},{bot:ids['SUT-Lead']},{drill:true},{key:'other'},{stage:'other'}])
    assert.equal(sample({items,approvals:refs({...data,...change})}).goals.length,2)
  assert.throws(()=>refs(data,data))
  assert.equal(sample({items,approvals:[]}).goals.length,2)
  assert.equal(sample({items:[items[0]],approvals}).goals[0].root,19)
  assert.equal(sample({items:[items[0],{...items[1],stale:true}],approvals}).goals.length,2)
  assert.equal(sample({items:[...items,{...items[1],n:99,uid:'other'}],approvals}).goals.length,2)
})
test('missing and lost workers, contradictory ownership, stale decisions',()=>{
  assert.equal(sample({workers:[]}).running,0)
  assert.equal(sample({workers:workers.map(w=>({...w,lost:true}))}).running,0)
  const needs=raw(31,'IDP-Lead','[IDP-20261222-001] 开源','needs-you')
  const items=parseItems([...cross,needs])
  assert.equal(sample({items}).decisions.length,1)
  assert.equal(sample({items:items.map(i=>({...i,stale:true}))}).decisions.length,0)
  assert.equal(sample({workers:workers.map(w=>({...w,botId:ids['IDP-Lead']}))}).running,0)
})
test('paused plan keeps message wakeup and drops prompts, bodies and paths',()=>{
  const data=plansOf({automations:[{name:'日报',id:'timer',enabled:false,prompt:'canary-text'}],truncated:true})
  const m=sample({bindings:[{id:'timer',botId:ids.Commander}],plans:data.list,
    items:parseItems([{...cross[0],title:'测试 /Users/foo/a token=canary-token',description:'canary-desc'}])})  // oss-check-ignore
  assert.ok(data.partial)
  assert.ok(m.triggers.some(t=>t.kind==='已暂停'&&t.role==='Commander'))
  assert.ok(m.triggers.some(t=>t.kind==='消息唤醒'&&t.role==='Commander'))
  assert.doesNotMatch(JSON.stringify(m),/canary|\/Users\//)
})
test('stall requires two fresh observations and resets on sleep or degradation',()=>{
  const detect=stallDetector(), rows=[{id:'d',state:'running',progress:100}]
  assert.equal(detect(rows,1000000,true).size,0)
  assert.equal(detect(rows,1005000,true).size,0)
  assert.equal(detect(rows,1011000,true).size,1)
  assert.equal(detect(rows,1022000,false).size,0)
  assert.equal(detect(rows,1033000,true).size,0)
  assert.equal(detect(rows,2000000,true).size,0)
})
test('headless activity never invents a worker and permission is separate',async()=>{
  const orca={api:{major:1,minor:10},host:{has:()=>true,call:async()=>({workspaces:[
    {path:join(homedir(),'.orca/bots/commander'),status:{terminalCount:0,state:'permission'}},
    {path:'/other',status:{terminalCount:0,state:'working'}}
  ]})}}
  const model=sample({host:await readHost(orca,config,roster,{}),workers:[]})
  assert.equal(model.unassignedWorkspaces,1)
  assert.equal(model.members[0].session,'需人工操作')
  assert.equal(model.decisions.length,0)
  assert.equal(model.running,0)
})
const home=(name,agents=[])=>({bot:name,botHome:true,hostId:'local',workspaceKind:'folder-workspace',
  path:join(homedir(),'.orca','bots',folders[name]),agents})
const turn=(id,state='working')=>({address:'orca_session_id:'+id,state,stateStartedAt:12345,
  prompt:'canary-prompt',lastAssistantMessage:'canary-reply',toolInput:'canary-tool'})
test('count Bot roles separately from child dispatches, other workspaces and attention',()=>{
  const current=turn('one')
  const rows=[home('Commander',[current,current,turn('two'),turn('wait','blocked'),turn('done','done'),
    {...turn('child'),parentPaneKey:'native'}, {...turn('task'),taskTitle:'canary-task'},
    {...turn('terminal'),address:'term_test'},turn('dispatch')]),
    home('SUT-Lead',[turn('pause','waiting')]),home('IDP-Lead',[]),
    {...home('Commander',[turn('remote')]),hostId:'remote'},
    {...home('SUT-Dev',[turn('not-home')]),botHome:false},
    {...home('IDP-Dev',[turn('wrong-path')]),path:'/different'}]
  const botRuns=botRunsOf({worktrees:rows},config)
  const m=sample({botRuns,workers:[{...workers[0],terminal:'orca_session_id:dispatch'}]})
  assert.equal(m.botsRunning,1)
  assert.equal(m.botsWaiting,2)
  assert.equal(m.running,1)
  assert.equal(m.botCoverage,3)
  assert.deepEqual(m.members[0].bot,{working:2,waiting:1,since:12345,uncertain:false})
  assert.equal(m.members.find(r=>r.name==='SUT-Dev').bot,null)
  assert.equal(m.members.find(r=>r.name==='IDP-Lead').bot.working,0)
  assert.doesNotMatch(JSON.stringify(botRuns),/canary|\.orca\//)
  assert.doesNotMatch(JSON.stringify(m),/canary|orca_session_id:/)
})
test('missing and ambiguous Bot data never gives a verified idle reading',()=>{
  const row=home('Commander',[turn('one')])
  assert.equal(sample({botRuns:botRunsOf({worktrees:[row,row]},config)}).members[0].bot,null)
  const runs=botRunsOf({worktrees:[home('Commander',[turn('one'),turn('one','done')])]},config)
  assert.equal(sample({botRuns:runs}).botsRunning,0)
  assert.equal(sample({botRuns:runs}).botCoverage,0)
  const botRuns=botRunsOf({worktrees:[row],truncated:true},config)
  assert.equal(sample({botRuns}).botCoverage,0)
  assert.equal(sample({botRuns}).botsRunning,1)
  assert.equal(sample({botRuns,roster:[]}).botsRunning,0)
  assert.equal(sample({host:{sessions:[{id:ids.Commander,state:'working',agents:[]}]}}).botsRunning,0)
})
test('bounded rotating collection, partial source recovery, no prompt retention',async()=>{
  let bad=false
  const calls=[]
  const collect=collector({host:{call:async()=>({automations:[]})}},new AbortController().signal,{
    config:async()=>config,bindings:async()=>[],snapshot:async()=>({cross:[],at:1234}),
    approvals:async()=>{if(bad) throw new Error('canary-ledger');return []},
    host:async()=>({sessions:[],partial:true,unassigned:0}),
    query:async(kind,name)=>{
      calls.push(kind)
      if(kind==='roster') return {bots}
      if(kind==='messages') {
        if (bad) throw new Error('canary-mail')
        return {messages:[{...ask,created_at:Date.now()-1000,delivered_at:Date.now()-900}]}
      }
      if(kind==='botRuns') {
        if(bad) throw new Error('canary-bots')
        return {worktrees:names.map(n=>home(n,[turn(n,n==='Commander'?'working':'done')]))}
      }
      if(kind==='workers') {if(bad) throw new Error('canary-cli');return {workers:workers.map(w=>({...w,dispatchId:w.id}))}}
      return {items:cross.filter(r=>r.owner.botId===ids[name])}
    }
  })
  let model
  for(let i=0;i<4;i++) model=await collect()
  assert.equal(model.itemCoverage,7)
  assert.equal(model.botCoverage,7)
  assert.equal(model.partial,true)
  assert.equal(model.workerPartial,false)
  assert.equal(model.botsRunning,1)
  assert.equal(calls.filter(k=>k==='botRuns').length,1)
  assert.equal(calls.filter(k=>k==='messages').length,1)
  assert.equal(model.messages.waiting,1)
  assert.equal(model.running,2)
  bad=true
  model=await collect({force:true})
  assert.equal(model.workerOk,false)
  assert.equal(model.messages.available,false)
  assert.deepEqual(model.messages.rows,[])
  assert.equal(model.workerPartial,true)
  assert.equal(model.botCoverage,0)
  assert.equal(model.botsRunning,0)
  assert.equal(model.members[0].bot,null)
  assert.equal(model.health.find(h=>h.name==='审批关联').ok,false)
  assert.equal(model.running,0)
  assert.doesNotMatch(JSON.stringify(model),/canary/)
  assert.ok(calls.length<30)
})

test('V5.1 link.latest continues a closed QA item without copying the first result',()=>{
  const data=raw(25,'SUT-Dev','[SUT-'+key+'/QA] 独立验证','done',[
    {kind:'dispatch',ref:'old',state:'completed',settledAt:30,latest:'new'}])
  const items=parseItems([cross[0],data])
  const snapshot={at:1,cross:[{key,phase:'等待各方交付',items:{HQ:18,'SUT/QA':25}}]}
  const m=sample({items,snapshot,workers:[workers[0]]})
  assert.equal(m.running,1)
  assert.equal(m.goals[0].snapshotBehind,true)
  const attempts=m.goals[0].items[1].dispatches
  assert.deepEqual(attempts.map(d=>d.status),['已结束','执行中'])
  assert.equal(attempts[1].from,'old')
  assert.equal(attempts[1].end,0)
  const undated=sample({items,workers:[{...workers[0],start:0}]})
  assert.deepEqual(undated.goals[0].items[1].dispatches.map(d=>d.id),['old','new'])
  const datedChild=sample({items,workers:[{...workers[0],start:3},{id:'old',state:'completed',start:0}]})
  assert.deepEqual(datedChild.goals[0].items[1].dispatches.map(d=>d.id),['old','new'])
  const lost=sample({items,workers:[]})
  assert.equal(lost.running,0)
  assert.ok(lost.goals[0].issues)
  assert.ok(workersOf({workers:[],scope:{source:'bound'}}).partial)
})


const homes=botRunsOf({worktrees:names.map(n=>home(n,[turn(n,'done')]))},config)
const message=(id,from,to,type='question',extra={})=>({
  id,from_handle:'orca_session_id:'+from,to_handle:'orca_session_id:'+to,type,created_at:1000,
  delivered_at:1001,read:1,subject:'核对需求 token=canary /Users/canary/tmp orca_session_id:raw',  // oss-check-ignore
  body:'canary-body',payload:JSON.stringify({botRequest:{from,answer:'canary-command'}}),...extra
})
const ask=message('msg_1','Commander','SUT-Lead')
const answer=(id,at,extra={})=>message(id,'SUT-Lead','Commander','status',{
  thread_id:ask.id,created_at:at,delivered_at:at+1,subject:'canary-reply',
  payload:JSON.stringify({requestId:ask.id,botAnswer:{from:'SUT-Lead',next:'canary-next'}}),...extra
})
const messages=(rows,opts={})=>messageView(messagesOf({messages:rows}),opts.homes||homes,opts.roles||config.roles,
  opts.workers||[],opts.items||[],opts.now||10000,9000)

test('non-consuming local inbox, no command or message text survives normalization',()=>{
  assert.deepEqual(argsFor('messages'),['orchestration','inbox','--full','--limit','200','--environment','local','--json'])
  assert.throws(()=>messagesOf({messages:[{from:'preview',type:'question'}]}))
  const rows=[ask,answer('msg_a',5000)]
  assert.doesNotMatch(JSON.stringify(messagesOf({messages:rows})),/canary|\/Users\//)
  const v=messages(rows)
  assert.equal(v.rows[0].state,'已回复')
  assert.doesNotMatch(JSON.stringify(v),/canary|orca_session_id:|msg_1|botRequest|botAnswer/)
})

test('read does not mean answered, thread updates and one-way messages do not close requests',()=>{
  const note=message('n','Commander','SUT-Lead','status',{payload:null,thread_id:ask.id})
  const other=message('other','Commander','SUT-Lead','handoff',{delivered_at:null})
  const v=messages([note,ask,other,ask])
  assert.equal(v.waiting,1)
  assert.equal(v.rows.length,3)
  assert.equal(v.rows.find(r=>r.kind==='通知').state,'已送达')
  assert.equal(v.rows.find(r=>r.kind==='交接').state,'已发出')
  assert.equal(v.rows.find(r=>r.kind==='询问').state,'待回复')
  assert.equal(messages([{...ask,payload:null}]).rows.length,0)
})

test('exact request and reversed Bot identities across Run mailboxes, newest reply wins',()=>{
  const route={to_handle:'run:run_2',run_id:'run_2'}
  const first=answer('msg_a',3000,route), latest=answer('msg_b',5000,{...route,delivered_at:null})
  const second={...ask,id:'msg_2'}
  const v=messages([latest,{...ask,to_handle:'run:run_1',run_id:'run_1'},second,first,latest])
  assert.equal(v.rows[0].from,'Commander')
  assert.equal(v.rows[0].to,'SUT-Lead')
  assert.equal(v.rows[0].replies,2)
  assert.equal(v.rows[0].replyAt,5000)
  assert.equal(v.rows[0].state,'已回复 · 送达待核实')
  assert.equal(v.waiting,1)
  assert.equal(v.rows[1].state,'待回复')
  assert.equal(messages([{...ask,...route}]).rows[0].state,'待核实')
  for (const bad of [{thread_id:'other'},{from_handle:'orca_session_id:IDP-Lead'},
    {to_handle:'orca_session_id:SUT-Dev'},{created_at:100},{...route,run_id:'run_bad'}]) {
    const x=messages([ask,answer('msg_a',3000,bad)])
    assert.equal(x.rows[0].state,'待核实')
    assert.equal(x.waiting,0)
  }
})

test('unknown homes, workers, old mail, closed native items and limited coverage',()=>{
  assert.equal(messages([ask],{roles:[]}).available,false)
  assert.equal(messages([ask],{workers:[{terminal:ask.from_handle}]}).waiting,0)
  const duplicate={...homes,list:[...homes.list,{id:ids['SUT-Dev'],chats:[{id:ask.to_handle}]}]}
  assert.equal(messages([ask],{homes:duplicate}).waiting,0)
  assert.equal(messages([ask],{now:87000000}).rows[0].state,'待核实')
  const uid='12345678-abcd-abcd-abcd-123456789abc'
  const linked={...ask,id:'msg_item_'+uid.replaceAll('-','')}
  assert.equal(messages([linked]).waiting,0)
  assert.equal(messages([linked],{items:[{uid,n:5,status:'done'}]}).rows[0].state,'已关单 · 未见回复')
  assert.ok(messages(Array(200).fill(ask)).partial)
  assert.ok(messages([{...ask,from_handle:'orca_session_id:unknown'}]).partial)
  assert.ok(messages([ask,{...ask,to_handle:'orca_session_id:SUT-Dev'}]).partial)
  assert.equal(messages([{...ask,payload:'not-json'}]).waiting,0)
})

test('a later receipt on a separately numbered handoff is evidence for review, not a direct reply',()=>{
  const uid='12345678-abcd-abcd-abcd-123456789abc'
  const id='msg_item_'+uid.replaceAll('-','')
  const original={...ask,type:'handoff',id}
  const reminder={...ask,type:'handoff',subject:'原 QA 单 26 的条件已满足',created_at:2000,delivered_at:2001}
  const receipt=answer('response',4000,{thread_id:id,payload:{requestId:id,botAnswer:{from:'SUT-Lead'}}})
  const item={n:26,uid,status:'done',owner:ids['SUT-Lead'],updated:3900}
  const rows=[original,receipt,reminder]
  const v=messages(rows,{items:[item]})
  assert.equal(v.rows[0].replies,1)
  assert.equal(v.rows[1].replies,0)
  assert.equal(v.rows[1].state,'未见直接回复')
  assert.match(v.rows[1].reason,/#26 已关单/)
  assert.equal(v.waiting,0)
  assert.equal(messages([reminder],{items:[item]}).waiting,1)
  assert.equal(messages(rows,{items:[{...item,status:'working'}]}).waiting,1)
  assert.equal(messages(rows,{items:[{...item,owner:ids['IDP-Lead']}]}).waiting,1)
  assert.equal(messages([...rows.slice(0,2),{...reminder,subject:'#27'}],{items:[item]}).waiting,1)
  const starting=messageView(messagesOf({messages:rows}),homes,config.roles,[],[],10000,9000,new Set())
  assert.equal(starting.waiting,0)
  assert.ok(starting.partial)
})

test('18 roles, bursty events and automation CLI fallback stay within budget without losing fresh readings',async t=>{
  let now=Date.now(),calls=[],peak=0
  t.mock.method(Date,'now',()=>now)
  const roles=Array.from({length:18},(_,i)=>({name:'test'+i,id:'role'+i,project:'SUT',folder:'test'+i}))
  const worktrees=roles.map(r=>({...home('SUT-Lead'),bot:r.name,path:join(homedir(),'.orca','bots',r.folder)}))
  const data={roster:{bots:roles},botRuns:{worktrees},workers:{workers:[]},messages:{messages:[]},
    items:{items:[]},plans:{automations:[]}}
  const read=collector({host:{call:async()=>{throw Error('fallback')}}},new AbortController().signal,{
    config:async()=>({...config,roles}),snapshot:async()=>({cross:[],at:now}),approvals:async()=>[],
    bindings:async()=>[],host:async()=>({sessions:[],partial:false,unassigned:0}),
    query:async kind=>{
      calls=calls.filter(at=>now-at<60000)
      calls.push(now)
      peak=Math.max(peak,calls.length)
      return data[kind]
    }
  })
  for (let i=0;i<200;i++) {
    const m=await read({open:true,hostEvent:true})
    if (i>=8) {
      assert.equal(m.botCoverage,18)
      assert.equal(m.itemCoverage,18)
      assert.equal(m.messages.available,true)
      assert.equal(m.workerOk,true)
    }
    now+=1000
  }
  assert.equal(peak,30)
})

const nativeWorker=(id,state,task='task_1')=>({
  dispatchId:id,runId:'run_one',taskId:task,workerState:state,
  agentTerminalHandle:'term_'+id,dispatchStatus:state==='succeeded'?'completed':state,
  projection:{host:{kind:'local'},dispatchId:id,taskId:task,runId:'run_one',outcome:state,
    attention:{requiresAction:state==='failed'}}
})
const originalFailure=nativeWorker('ctx_bad','failed')
const success=nativeWorker('ctx_good','succeeded')
const attempt={dispatch:{id:'ctx_good',runId:'run_one',taskId:'task_1',status:'completed',hostScope:{kind:'local'},
  retryOfDispatchId:'ctx_bad',completedAt:5000},worker:{dispatchId:'ctx_good',state:'succeeded'}}
const ledger={runId:'run_one',tasks:[{id:'task_1',run_id:'run_one',status:'completed',completed_at:5001,spec:'canary'}]}

test('worker and original receipt after the reminder close only the matching done item',()=>{
  const uid='12345678-abcd-abcd-abcd-123456789abc'
  const id='msg_item_'+uid.replaceAll('-','')
  const original={...ask,type:'handoff',id}
  const reminder={...ask,type:'handoff',subject:'原 QA 单 26 的等待条件已解除',created_at:2000,delivered_at:2001}
  const receipt=answer('reply',4000,{thread_id:id,payload:{requestId:id,botAnswer:{from:'SUT-Lead'}}})
  const item={n:26,uid,status:'done',owner:ids['SUT-Lead'],updated:3900,closedAt:3900,links:[{id:'ctx_good'}]}
  const log=message('event','worker','lead','worker_done',{from_handle:'term_ctx_good',to_handle:'run:run_one',run_id:'run_one',
    payload:JSON.stringify({taskId:'task_1',dispatchId:'ctx_good',outcome:'succeeded',private:'canary'}),
    created_at:3000,delivered_at:3001})
  function check(opts={}) {
    const facts=messagesOf({messages:[original,reminder,opts.receipt||receipt,opts.log||log]})
    const resolved=[]
    const v=messageView(facts,homes,config.roles,workersOf({workers:[opts.worker||success]}).list,
      [opts.item||item],10000,9000,new Set([item.owner]),resolved)
    assert.doesNotMatch(JSON.stringify(facts.log),/canary|workerSettings|private/)
    assert.doesNotMatch(JSON.stringify([resolved,v]),/canary|msg_item|term_ctx|orca_session_id:|ctx_good|run_one|task_1/)
    return {v,resolved}
  }
  const {v,resolved}=check()
  assert.equal(v.rows.length,1)
  assert.equal(v.rows[0].replies,1)
  assert.equal(v.waiting,0)
  assert.equal(resolved[0].n,26)
  assert.equal(resolved[0].worked,3000)
  assert.equal(resolved[0].at,4000)
  for (const opts of [{log:{...log,created_at:1200}},{log:{...log,from_handle:'other'}},
    {log:{...log,payload:{taskId:'unrelated',dispatchId:'ctx_good',outcome:'succeeded'}}},
    {receipt:{...receipt,created_at:3100}},{receipt:{...receipt,delivered_at:null}},
    {worker:{...success,workerState:'failed'}},{item:{...item,stale:true}},
    {item:{...item,links:[{id:'ctx_good',latest:'ctx_unknown'}]}}]) {
    assert.equal(check(opts).resolved.length,0)
  }
  assert.equal(check({item:{...item,status:'in_progress'}}).v.waiting,1)
})

test('require exact retry, native completion and current task, not a matching name or terminal',()=>{
  const list=workersOf({workers:[originalFailure,success]}).list
  const pair=candidates(list)[0]
  assert.equal(list[1].terminal,'term_ctx_good')
  assert.deepEqual(retryEvidence(pair,attempt,ledger),{done:5000,closed:5001})
  for (const changed of [{retryOfDispatchId:'ctx_other'},{runId:'run_other'},{taskId:'other'},
    {status:'failed'},{completedAt:7000},{hostScope:{kind:'remote'}}]) {
    assert.throws(()=>retryEvidence(pair,{...attempt,dispatch:{...attempt.dispatch,...changed}},ledger))
  }
  assert.throws(()=>retryEvidence(pair,attempt,{...ledger,tasks:[{...ledger.tasks[0],status:'in_progress'}]}))
  assert.equal(candidates([...list,{...list[1],id:'ctx_more'}]).length,0)
  assert.equal(candidates([list[0],{...list[1],run:'other'}]).length,0)
  assert.ok(workersOf({workers:[success],page:{hasMore:true}}).partial)
  for(const k of ['tasks','attempt']) assert.throws(()=>argsFor(k,'--help'))
  assert.throws(()=>argsFor('tasks','ctx_bad'))
  assert.throws(()=>argsFor('attempt','ctx_valid other'))
  assert.equal(argsFor('attempt','ctx_good')[1],'worker-show')
  assert.equal(argsFor('tasks','run_one')[1],'task-list')
})

test('retained history is bounded, survives restart, and retries a failed write without retaining content',async()=>{
  let stored=null,writes=0
  const storage={get:async()=>stored,set:async(k,v)=>{writes++;if(writes===1)throw Error('busy');stored=structuredClone(v)}}
  const save=historyStore(storage)
  const records=Array.from({length:103},(_,i)=>({key:String(i).padStart(32,'0'),kind:'retry',at:5000+i,worked:4500+i}))
  assert.equal((await save(records,config)).ok,false)
  assert.equal((await save(records,config)).rows.length,100)
  await save(records,config)
  assert.equal(writes,2)
  stored[0].text='canary'
  stored.push({kind:'retry',text:'canary'})
  const restored=await historyStore(storage)([],config)
  assert.equal(restored.rows[0].at,5102)
  assert.equal(restored.rows.length,100)
  assert.doesNotMatch(JSON.stringify(restored),/canary|key/)
})

test('retained closures never silence live failures after a task reopens or a read fails',async()=>{
  let mode='closed',saved=null
  const api={storage:{get:async()=>saved,set:async(k,v)=>{saved=structuredClone(v)}},host:{call:async()=>({automations:[]})}}
  const data={roster:{bots},botRuns:{worktrees:names.map(n=>home(n,[turn(n,'done')]))},messages:{messages:[]},
    workers:{workers:[originalFailure,success]},items:{items:[]},attempt,tasks:ledger}
  const make=()=>collector(api,new AbortController().signal,{
    config:async()=>config,snapshot:async()=>({cross:[],at:1}),approvals:async()=>[],bindings:async()=>[],
    host:async()=>({sessions:[],partial:false,unassigned:0}),
    query:async kind=>{
      if(kind==='tasks' && mode==='failed') throw Error('canary')
      if(kind==='tasks' && mode==='reopen') return {...ledger,tasks:[{...ledger.tasks[0],status:'in_progress'}]}
      return data[kind]
    }
  })
  for (const state of ['closed','reopen','failed']) {
    mode=state
    const read=make()
    let m
    for(let i=0;i<4;i++)m=await read()
    assert.equal(m.unassigned.length,state==='closed'?0:1)
    assert.equal(m.resolved.length,1)
    assert.equal(m.needsReview,state!=='closed')
    assert.equal(m.partial,false)
    assert.doesNotMatch(JSON.stringify([saved,m.resolved]),/canary|ctx_|task_|run_one/)
  }
})

test('v0.3.0 builds static org, completed goal tokens/agents, and filtered live graph',()=>{
  const doneItem=raw(40,'SUT-Dev','[SUT-GOAL-1/DEV] 完成接口','done',[
    {kind:'dispatch',ref:'ctx_done_1',state:'completed',settledAt:500}
  ])
  const doneLead=raw(39,'SUT-Lead','[SUT-GOAL-1] 完成接口','done')
  const liveItem=raw(54,'SUT-Dev','[SUT-CROSS-20261223-003/DEV] 联调','in-progress',[
    {kind:'dispatch',ref:'ctx_live_1',state:'working'}
  ])
  const liveWorkers=workersOf({workers:[
    {dispatchId:'ctx_live_1',workerState:'ready',dispatchStatus:'dispatched',
      resource:{worktreeId:'repo::/tmp/wt'},
      projection:{provider:{id:'codex',model:'gpt-6.3-astra'},stage:{activity:'working'},host:{kind:'local'}}}
  ]}).list
  const telemetry={
    available:true,
    bots:new Map([[ids['SUT-Dev'],{id:ids['SUT-Dev'],name:'SUT-Dev',agent:'codex',model:'gpt-6.3-astra',effort:'high',paused:false}]]),
    dispatches:new Map([
      ['ctx_done_1',{sessionId:'sess-1',agent:'antigravity',model:'gemini-4-neon',tokens:42000,tokenSource:'usage'}],
      ['ctx_live_1',{sessionId:'sess-2',agent:'codex',model:'gpt-6.3-astra',worktreeId:'repo::/tmp/wt',tokens:15000,tokenSource:'context'}]
    ])
  }
  const adminNoise=raw(46,'Commander','创泽 DEV 36 · 项目内测试证据交接区授权','done')
  const drillNoise=raw(7,'Commander','【审批演练】执行计划 · SUT → MechLens','done')
  const approvalNoise=raw(11,'Commander','【项目接入】项目立项 · chuangze','done')
  const m=projectView({
    config,roster,items:parseItems([doneLead,doneItem,liveItem,adminNoise,drillNoise,approvalNoise]),workers:liveWorkers,telemetry,
    snapshot:{at:1000,cross:[],projects:{SUT:{openPr:1,stalePr:1,ciFailed:0,reviewPr:0,releaseTag:''}}},
    modelState:{quota:{codex:{remaining:0,reset:'2026-12-27T08:19+08:00'}},events:[]},
    strategicGoals:[{key:'GOAL-2026Q4-001',title:'战略试点',projects:['SUT','CHUANGZE'],lead_project:'SUT',status:'active',milestones:[],project_tasks:[{project:'SUT',item:54}]}]
  })
  assert.equal(m.org.counts.bots,7)
  assert.equal(m.org.counts.projects,3)
  assert.equal(m.org.counts.groups,4)
  assert.equal(m.org.counts.strategicGoals,1)
  assert.equal(m.org.projects.find(p=>p.code==='SUT').github.stalePr,1)
  assert.match(m.org.strategicGoals[0].blocker.text,/Codex 额度耗尽/)
  assert.equal(m.completed.total,1)
  assert.equal(m.completed.firstPassRate,100)
  assert.equal(m.completed.projectBreakdown[0].code,'SUT')
  assert.equal(m.completed.projectBreakdown[0].pct,100)
  assert.equal(m.completed.excluded.length,3)
  assert.equal(m.completed.totalTokens,42000)
  assert.equal(m.completed.goals[0].agents[0].agent,'antigravity')
  assert.equal(m.completed.goals[0].agents[0].model,'gemini-4-neon')
  assert.equal(m.live.bots.length,1)
  assert.equal(m.live.bots[0].name,'SUT-Dev')
  assert.equal(m.live.bots[0].model,'gpt-6.3-astra')
  assert.equal(m.live.works.length,1)
  assert.equal(m.live.works[0].id,'ctx_live_1')
  assert.equal(m.live.works[0].worktree,'repo::/tmp/wt')
  assert.equal(m.live.goals.length,1)
  assert.equal(m.live.goals[0].blocker.workId,'ctx_live_1')
  assert.equal(m.live.idleBotsCount,6)
})

test('v0.4.0 parses live dual-pool quota, prioritizes agent.listSessions exact tokens, and serves company-ops MCP',async()=>{
  const nowMs = 1798030366000
  const q=quotaFromAccounts({rateLimits:{
    codex:{status:'ok',weekly:{usedPercent:100,windowMinutes:10080,resetsAt:1798330792000},updatedAt:1798030360000},
    antigravity:{status:'ok',updatedAt:nowMs,buckets:[
      {id:'gemini-weekly',usedPercent:14,windowMinutes:10080,resetsAt:1798432921000},
      {id:'gemini-5h',usedPercent:22,windowMinutes:300,resetsAt:1798044668000},
      {id:'3p-weekly',usedPercent:0,resetsAt:null},
      {id:'3p-5h',usedPercent:0,resetsAt:null}
    ]}
  }}, nowMs)
  assert.equal(q.codex.remaining,0)
  assert.equal(q.antigravity.remaining,78)
  assert.equal(q.antigravity.shortRemaining,78)
  assert.equal(q.antigravity.weeklyRemaining,86)
  assert.ok(q.antigravity.weeklyPacing > 1.0)
  assert.equal(q.antigravity3p,undefined)

  const doneLead=raw(39,'SUT-Lead','[SUT-GOAL-2] 官方 Token 测试','done')
  const doneItem=raw(40,'SUT-Dev','[SUT-GOAL-2/DEV] 实现','done',[{kind:'dispatch',ref:'ctx_hist_1',state:'completed',settledAt:500}])
  const m=projectView({
    config,roster,items:parseItems([doneLead,doneItem]),workers:[],liveQuota:q,
    telemetry:{available:true,bots:new Map(),dispatches:new Map([['ctx_hist_1',{sessionId:'sess-exact',agent:'codex',model:'gpt-6.3-astra',tokens:12000,tokenSource:'context'}]])},
    sessions:[{sessionId:'sess-exact',agent:'codex',totalTokens:88500,messageCount:12,updatedAt:600}]
  })
  assert.equal(m.completed.totalTokens,88500)
  assert.equal(m.completed.goals[0].tokenSource,'exact')
  assert.equal(m.org.quota.antigravity3p,undefined)

  const init=await handleRpc({jsonrpc:'2.0',id:1,method:'initialize',params:{protocolVersion:'2024-11-05'}})
  assert.equal(init.result.serverInfo.name,'company-ops')
  const listed=await handleRpc({jsonrpc:'2.0',id:2,method:'tools/list'})
  assert.equal(listed.result.tools.length,TOOLS.length)
  assert.ok(listed.result.tools.some(t=>t.name==='company_handoff_worker'))
  assert.ok(listed.result.tools.some(t=>t.name==='company_goal_create'))
  assert.ok(listed.result.tools.some(t=>t.name==='company_worktrees_prune'))
})

test('v0.4.3 auto-failover guard enforces loop limits, cooldown, AGY headroom, and detects paused main chats',()=>{
  const now = 1_800_000_000_000
  const baseModel = {
    org: {
      quota: {
        codex: {remaining: 0, live: true},
        antigravity: {remaining: 65, live: true}
      },
      projects: [{code: 'SUT', members: [{name: 'SUT-Dev', agent: 'codex'}]}]
    },
    live: {
      bots: [{name: 'SUT-Dev', failed: true, failedReason: '额度耗尽'}],
      works: [
        {id: 'ctx_54', bot: 'SUT-Dev', item: 54, agent: 'codex', canHandoff: true, worktree: 'r::/tmp/wt54'},
        {id: 'ctx_55', bot: 'IDP-Dev', item: 55, agent: 'antigravity', canHandoff: true, worktree: 'r::/tmp/wt55'}
      ]
    },
    members: []
  }
  const d1 = evaluateAutoFailover(baseModel, DEFAULT_FAILOVER_CONFIG, {}, now)
  assert.equal(d1.shouldRun, true)
  assert.equal(d1.worksToHandoff.length, 1)
  assert.equal(d1.worksToHandoff[0].item, 54)
  assert.equal(d1.shouldSwitchAllBots, true)
  assert.equal(d1.pausedMainChats[0].name, 'SUT-Dev')

  const dOff = evaluateAutoFailover(baseModel, {...DEFAULT_FAILOVER_CONFIG, enabled: false}, {}, now)
  assert.equal(dOff.shouldRun, false)

  const lowAgy = structuredClone(baseModel)
  lowAgy.org.quota.antigravity.remaining = 8
  assert.equal(evaluateAutoFailover(lowAgy, DEFAULT_FAILOVER_CONFIG, {}, now).shouldRun, false)

  const hist = {items: {'item:54': {count: 1, lastAt: now - 5 * 60_000, lastDispatch: 'ctx_54'}}, lastGlobalSwitchAt: now - 5 * 60_000}
  assert.equal(evaluateAutoFailover(baseModel, DEFAULT_FAILOVER_CONFIG, hist, now).shouldRun, false)
  const histMax = {items: {'item:54': {count: 2, lastAt: now - 90 * 60_000, lastDispatch: 'ctx_old'}}, lastGlobalSwitchAt: now - 5 * 60_000}
  assert.equal(evaluateAutoFailover(baseModel, DEFAULT_FAILOVER_CONFIG, histMax, now).shouldRun, false)
})

test('v0.4.5 filters settled orphan failed workers and tracks accurate fleet & portfolio metrics',()=>{
  const agyRoster = roster.map(r => ({...r, agent: 'antigravity'}))
  const orphanFailed = {
    id: 'ctx_dfcd14f1f9ce', state: 'failed', detail: 'settled', terminalState: 'released',
    outcome: 'failed', worktree: ''
  }
  const m = projectView({config, roster: agyRoster, items: [], workers: [orphanFailed]})
  assert.equal(m.live.works.length, 0)
  assert.equal(m.org.fleet.total, 7)
  assert.equal(m.org.fleet.codex, 0)
  assert.equal(m.org.fleet.antigravity, 7)
  assert.equal(m.org.fleet.allAgy, true)
  assert.ok(m.org.projects.every(p => p.metrics && typeof p.metrics.completedGoals === 'number'))

  // v0.4.6 surfaces ready+blocked permission-waiting workers prominently
  const parsedBlocked = workersOf({workers: [{
    dispatchId: 'ctx_perm_1', workerState: 'ready', dispatchStatus: 'dispatched',
    projection: {host: {kind: 'local'}, stage: {worker: 'ready', activity: 'blocked'}, provider: {id: 'antigravity', model: 'gemini-4-neon'}}
  }]}).list
  assert.equal(parsedBlocked[0].state, 'blocked')
  assert.equal(parsedBlocked[0].attention, true)
  const devItem = raw(54, 'SUT-Dev', '[SUT-GOAL-9/DEV] 测试', 'in_progress', [{kind: 'dispatch', ref: 'ctx_perm_1'}])
  const m2 = projectView({config, roster: agyRoster, items: parseItems([devItem]), workers: parsedBlocked})
  assert.equal(m2.live.waitingPermissions.length, 1)
  assert.equal(m2.live.waitingPermissions[0].item, 54)
  assert.equal(m2.live.works[0].status, '待你点允许')
})

test('v0.5.3 paused task resumeWorks includes stopped workers of open items while skipping waiting leads and succeeded workers',()=>{
  const agyRoster = roster.map(r => ({...r, agent: 'antigravity'}))
  const leadItem = raw(62, 'SUT-Lead', '[SUT-ENTERPRISE-UI-001] 融合企业模式 UI', 'waiting', [])
  const devItem = raw(63, 'SUT-Dev', '[SUT-ENTERPRISE-UI-001/DEV] 开发融合', 'in_progress', [
    {kind: 'dispatch', ref: 'ctx_86137eae15d0', state: 'stopped', agent: 'antigravity', startedAt: 1000, settledAt: 2000}
  ])
  const qaDoneWorkerItem = raw(64, 'SUT-Dev', '[SUT-ENTERPRISE-UI-001/QA] 独立复验', 'in_progress', [
    {kind: 'dispatch', ref: 'ctx_qa_ok', state: 'succeeded', agent: 'antigravity', startedAt: 2100, settledAt: 2500}
  ])
  const parsedWorkers = workersOf({workers: [
    {dispatchId: 'ctx_86137eae15d0', state: 'stopped', terminalState: 'released', resource: {worktreeId: 'repo-1::/tmp/sut/candlefish'}},
    {dispatchId: 'ctx_qa_ok', state: 'succeeded', terminalState: 'released', resource: {worktreeId: 'repo-1::/tmp/sut/qa-wt'}}
  ]}).list
  const pausedTasks = {
    tasks: {
      'SUT-ENTERPRISE-UI-001': {state: 'paused', reason: 'manual', items: [62, 63, 64], bots: ['SUT-Lead', 'SUT-Dev']}
    }
  }
  const m = projectView({
    config, roster: agyRoster,
    items: parseItems([leadItem, devItem, qaDoneWorkerItem]),
    workers: parsedWorkers,
    pausedTasks
  })
  assert.equal(m.live.works.length, 0)
  const g = m.live.goals.find(x => x.key === 'SUT-ENTERPRISE-UI-001')
  assert.ok(g)
  assert.equal(g.paused, true)
  assert.equal(g.resumeWorks.length, 1)
  assert.deepEqual(g.resumeWorks[0], {
    id: 'ctx_86137eae15d0',
    bot: 'SUT-Dev',
    item: 63,
    agent: 'antigravity',
    worktree: 'repo-1::/tmp/sut/candlefish'
  })
})

test('v0.5.4 openChat targets active task chat instead of default Home and carries worktree/chatId in live graph',()=>{
  const chats = [
    {id: 'home-chat-1', title: 'Home', lastActivityAt: 1000, home: true, closed: false},
    {id: 'task-chat-2', title: 'Commander: 本机体验', lastActivityAt: 3000, home: false, closed: false},
    {id: 'bot-group-member-9', title: 'SUT 项目群', lastActivityAt: 4000, home: false, closed: false}
  ]
  assert.equal(pickBestChat(chats)?.id, 'task-chat-2')
  assert.equal(pickBestChat(chats, 'orca_session_id:home-chat-1')?.id, 'home-chat-1')

  const agyRoster = roster.map(r => ({...r, agent: 'antigravity'}))
  const botRuns = {
    list: [{
      id: ids['SUT-Lead'],
      chats: [
        {id: 'orca_session_id:home-chat-1', state: 'done', at: 1000, failed: false},
        {id: 'orca_session_id:task-chat-2', state: 'working', at: 3000, failed: false}
      ],
      uncertain: false, failedReason: ''
    }],
    partial: false
  }
  const devItem = {
    ...raw(63, 'SUT-Dev', '[SUT-GOAL-9/DEV] 开发', 'in_progress', [{kind: 'dispatch', ref: 'ctx_run_1'}]),
    chat: {id: 'dev-task-chat-7', kind: 'chat'}
  }
  const parsedWorkers = workersOf({workers: [
    {dispatchId: 'ctx_run_1', state: 'working', resource: {worktreeId: 'repo-1::/tmp/sut/candlefish'}}
  ]}).list
  const m = projectView({
    config, roster: agyRoster, botRuns,
    items: parseItems([devItem]),
    workers: parsedWorkers
  })
  const leadBot = m.live.bots.find(b => b.name === 'SUT-Lead')
  assert.equal(leadBot?.activeChatId, 'task-chat-2')
  const devBot = m.live.bots.find(b => b.name === 'SUT-Dev')
  assert.equal(devBot?.activeChatId, 'dev-task-chat-7')
  assert.equal(m.live.works[0]?.chatId, 'dev-task-chat-7')
  assert.equal(m.live.works[0]?.worktree, 'repo-1::/tmp/sut/candlefish')
})

test('v0.5.5 suppresses false waitingPerm alarm when projection.attention.requiresAction is explicitly false',()=>{
  const agyRoster = roster.map(r => ({...r, agent: 'antigravity'}))
  const devItem = raw(66, 'SUT-Lead', '[SUT-EXP-001] 本机体验', 'in_progress', [{kind: 'dispatch', ref: 'ctx_startup_1'}])
  const parsedWorkers = workersOf({workers: [{
    dispatchId: 'ctx_startup_1', workerState: 'ready', dispatchStatus: 'dispatched',
    projection: {
      host: {kind: 'local'},
      stage: {worker: 'ready', detail: 'input_accepted', activity: 'waiting'},
      provider: {id: 'antigravity', model: 'gemini-4-neon'},
      attention: {categories: [], requiresAction: false}
    }
  }]}).list
  assert.equal(parsedWorkers[0].attention, false)
  assert.equal(parsedWorkers[0].state, 'working')
  const m = projectView({config, roster: agyRoster, items: parseItems([devItem]), workers: parsedWorkers})
  assert.equal(m.live.waitingPermissions.length, 0)
  assert.equal(m.live.works[0].waitingPerm, false)
  assert.equal(m.live.works[0].status, '执行中')

  // v0.5.6: Orca reports real permission prompts as activity='blocked' even while requiresAction is false
  const blockedWorker = workersOf({workers: [{
    dispatchId: 'ctx_startup_1', workerState: 'ready', dispatchStatus: 'dispatched',
    projection: {
      host: {kind: 'local'},
      stage: {worker: 'ready', detail: 'input_accepted', activity: 'blocked'},
      provider: {id: 'antigravity', model: 'gemini-4-neon'},
      attention: {categories: [], requiresAction: false}
    }
  }]}).list
  assert.equal(blockedWorker[0].attention, true)
  assert.equal(blockedWorker[0].state, 'blocked')
  const m2 = projectView({config, roster: agyRoster, items: parseItems([devItem]), workers: blockedWorker})
  assert.equal(m2.live.waitingPermissions.length, 1)
  assert.equal(m2.live.works[0].waitingPerm, true)
  assert.equal(m2.live.works[0].status, '待你点允许')
})

test('v0.5.12 likelyUnclosed enforces chatId isolation, strict terminal state, 15m grace, and 2-sample debounce', () => {
  const now = Date.parse('2026-12-26T12:00:00+08:00')
  const makeItem = (n, chatId, links, updatedAt) => ({
    ...raw(n, 'SUT-Lead', `[GOAL-2026Q4-00${n}] 任务 ${n}`, 'in_progress', links),
    chat: {id: chatId, kind: 'chat'},
    updatedAt
  })
  const completedOld = [{kind: 'dispatch', ref: 'ctx_done', state: 'completed', settledAt: now - 20 * 60_000}]
  const workingTail = [
    {kind: 'dispatch', ref: 'ctx_prev', state: 'completed', settledAt: now - 20 * 60_000},
    {kind: 'dispatch', ref: 'ctx_live', state: 'working', settledAt: null}
  ]
  const failedTail = [{kind: 'dispatch', ref: 'ctx_fail', state: 'failed', settledAt: now - 20 * 60_000}]
  const withAuto = [...completedOld, {kind: 'automation', ref: 'auto-1'}]

  // 1) Chat-level isolation: same bot working in chat-B does NOT clear likelyUnclosed for chat-A; working in chat-A DOES
  const otherChatWorking = {
    list: [{id: ids['SUT-Lead'], chats: [{id: 'orca_session_id:chat-B', state: 'working', at: now, failed: false}], uncertain: false, failedReason: ''}],
    partial: false
  }
  const sameChatWorking = {
    list: [{id: ids['SUT-Lead'], chats: [{id: 'orca_session_id:chat-A', state: 'working', at: now, failed: false}], uncertain: false, failedReason: ''}],
    partial: false
  }
  const itemA = makeItem(71, 'chat-A', completedOld, now - 20 * 60_000)
  const vOther = projectView({config, roster, botRuns: otherChatWorking, items: parseItems([itemA]), workers: []}, now)
  assert.equal(vOther.live.goals[0].likelyUnclosed, true)
  const vSame = projectView({config, roster, botRuns: sameChatWorking, items: parseItems([itemA]), workers: []}, now)
  assert.equal(vSame.live.goals[0].likelyUnclosed, false)

  // 2) Non-completed tail (working / failed) or automation-linked item -> NEVER likelyUnclosed
  const vWorkTail = projectView({config, roster, items: parseItems([makeItem(75, 'chat-B', workingTail, now - 20 * 60_000)]), workers: []}, now)
  assert.equal(vWorkTail.live.goals[0].likelyUnclosed, false)
  const vFailTail = projectView({config, roster, items: parseItems([makeItem(76, 'chat-C', failedTail, now - 20 * 60_000)]), workers: []}, now)
  assert.equal(vFailTail.live.goals[0].likelyUnclosed, false)
  const vAuto = projectView({config, roster, items: parseItems([makeItem(77, 'chat-D', withAuto, now - 20 * 60_000)]), workers: []}, now)
  assert.equal(vAuto.live.goals[0].likelyUnclosed, false)

  // 3) < 15m grace period -> NOT likelyUnclosed
  const recentItem = makeItem(78, 'chat-E', [{kind: 'dispatch', ref: 'ctx_recent', state: 'completed', settledAt: now - 10 * 60_000}], now - 10 * 60_000)
  const vRecent = projectView({config, roster, items: parseItems([recentItem]), workers: []}, now)
  assert.equal(vRecent.live.goals[0].likelyUnclosed, false)

  // 4) 2-sample debounce via unclosedDetector
  const detect = unclosedDetector()
  const c1 = detect(vOther.unclosedCandidates, now, true)
  assert.equal(c1.size, 0)
  const vDebounced1 = projectView({config, roster, confirmedUnclosed: c1, items: parseItems([itemA]), workers: []}, now)
  assert.equal(vDebounced1.live.goals[0].likelyUnclosed, false)
  const c2 = detect(vOther.unclosedCandidates, now + 15_000, true)
  assert.equal(c2.size, 1)
  const vDebounced2 = projectView({config, roster, confirmedUnclosed: c2, items: parseItems([itemA]), workers: []}, now + 15_000)
  assert.equal(vDebounced2.live.goals[0].likelyUnclosed, true)
  // Reset when candidate disappears
  assert.equal(detect([], now + 30_000, true).size, 0)
  assert.equal(detect(vOther.unclosedCandidates, now + 45_000, true).size, 0)
})

test('v0.5.13 extractSessionModel reads AGY model from providerHandleChain resumeCursor', () => {
  assert.equal(extractSessionModel({options: {model: 'gpt-6.3-astra'}}), 'gpt-6.3-astra')
  assert.equal(extractSessionModel({
    provider: 'antigravity',
    providerHandleChain: [{
      handle: {
        transport: 'acp', agent: 'antigravity',
        resumeCursor: '{"v":1,"auth":"agy-login","model":"gemini-4-neon-high","mcp":["abc"]}'
      }
    }]
  }), 'gemini-4-neon-high')
  assert.equal(extractSessionModel({provider: 'antigravity', providerHandleChain: []}), '')
})

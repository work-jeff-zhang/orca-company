import {createHash} from 'node:crypto'
import {time, requireData} from './safe.mjs'

const fingerprint = value => createHash('sha256').update(value).digest('hex').slice(0,32)
const historyKey = 'resolved-v1'
const limit = 100

// A completed sibling is only a candidate. A task may have multiple distinct
// dispatches, and a reused terminal says nothing about their relationship.
export function candidates(workers) {
  const pairs=[]
  for (const failed of workers) {
    if (failed.state!=='failed' || failed.outcome!=='failed' || !failed.task || !failed.run || failed.lost) continue
    const same=workers.filter(w=>w.run===failed.run && w.task===failed.task && w.id!==failed.id)
    if (same.length!==1 || !same[0].settled || (failed.botId && same[0].botId && failed.botId!==same[0].botId)) continue
    pairs.push({failed,success:same[0]})
  }
  return pairs
}

// Store only the times. The CLI's full output includes task specs and results.
export function retryEvidence(pair, receipt, ledger) {
  const {failed,success}=pair
  const d=receipt.dispatch
  requireData(d && d.hostScope?.kind==='local' && d.id===success.id && d.retryOfDispatchId===failed.id &&
    d.runId===failed.run && d.taskId===failed.task && d.status==='completed' &&
    receipt.worker?.dispatchId===success.id && receipt.worker.state==='succeeded')
  requireData(ledger.runId===failed.run && Array.isArray(ledger.tasks) && !ledger.hasMore && !ledger.truncated)
  const rows=ledger.tasks.filter(t=>t.id===failed.task && t.run_id===failed.run)
  requireData(rows.length===1 && rows[0].status==='completed')
  const done=time(d.completedAt), closed=time(rows[0].completed_at)
  requireData(done && closed>=done && closed<=Date.now())
  return {done,closed}
}

export function retryRecord(pair, evidence) {
  return {kind:'retry',key:fingerprint('retry/'+pair.failed.id+'/'+pair.success.id),
    at:evidence.closed,worked:evidence.done}
}

// The item link proves which Worker ran. A receipt belonging to the original
// request must follow closure, and never becomes a direct reply to a follow-up.
export function handoffRecord({row,item,answer,from,to,workers,log,now}) {
  if (!item.closedAt || item.closedAt<row.at || item.closedAt>now || !row.delivered ||
      row.delivered>item.closedAt || !answer || answer.at<item.closedAt || answer.delivered>now ||
      answer.delivered<answer.at || !item.links?.length) return null
  let worked=0
  for (const link of item.links) {
    for (const id of new Set([link.id,link.latest].filter(Boolean))) {
      const matches=workers.filter(w=>w.id===id)
      const w=matches[0]
      if (matches.length!==1 || !w.settled || !w.run || !w.task || (w.botId && w.botId!==item.owner)) return null
      const event=log.find(e=>e.id===id && e.run===w.run && e.task===w.task && e.terminal===w.terminal &&
        e.at>=row.delivered && e.at<=item.closedAt)
      if (event) worked=Math.max(worked,event.at)
    }
  }
  if (!worked) return null
  return {kind:'handoff',key:fingerprint('handoff/'+row.id+'/'+item.uid+'/'+item.closedAt),at:answer.at,
    n:item.n,from:from.name,to:to.name,project:to.project,source:from.project,worked,closed:item.closedAt}
}

// Historical snapshots are display-only. They never clear a current alert.
// Rebuild a narrow record on read, even if another surface changed storage.
function restored(row,config) {
  if (!row || typeof row.key!=='string' || !/^[a-f0-9]{32}$/.test(row.key) ||
      !Number.isSafeInteger(row.at) || !Number.isSafeInteger(row.worked) ||
      row.worked<=0 || row.at<row.worked || row.at>Date.now()) return null
  const {kind,key,at,worked}=row
  if (kind==='retry') return {kind,key,at,worked}
  const from=config.roles.find(r=>r.name===row.from && r.project===row.source)
  const to=config.roles.find(r=>r.name===row.to && r.project===row.project)
  if (kind!=='handoff' || !from || !to || !Number.isSafeInteger(row.n) || row.n<=0 ||
      !Number.isSafeInteger(row.closed) || row.closed<worked || row.closed>at) return null
  return {kind,key,at,worked,n:row.n,from:from.name,to:to.name,project:to.project,source:from.project,closed:row.closed}
}

export function historyStore(storage) {
  let loaded=false, saved='', history=[]
  return async (current,config) => {
    let ok=true
    try {
      if (!loaded && storage) {
        const rows=await storage.get(historyKey)
        requireData(rows==null || Array.isArray(rows))
        const prior=(rows||[]).slice(0,limit).map(r=>restored(r,config)).filter(Boolean)
        saved=JSON.stringify(prior)
        history=[...prior,...history]
        loaded=true
      }
    } catch {ok=false}
    const unique=new Map([...history,...current].map(row=>[row.key,row]))
    history=[...unique.values()].sort((a,b)=>b.at-a.at || a.key.localeCompare(b.key)).slice(0,limit)
    const json=JSON.stringify(history)
    if (storage && loaded && json!==saved) {
      try {await storage.set(historyKey,history);saved=json} catch {ok=false}
    }
    return {ok,rows:history.map(({key,...row})=>row)}
  }
}

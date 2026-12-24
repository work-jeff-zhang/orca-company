import {label,local,ref,requireData,time} from './safe.mjs'
import {handoffRecord} from './resolution.mjs'

export const mailboxLimit = 200
const session = handle => handle.startsWith('orca_session_id:')
const run = handle => /^run:run_[\w-]+$/.test(handle)
const object = v => v && typeof v === 'object' && !Array.isArray(v)
function subject(value) {
  return label(value,300).replace(/(?:orca_session_id:|msg_|run_|dispatch:|term_)[\w.:/-]+/gi,'［标识］')
    .replace(/\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b/gi,'［标识］').slice(0,100)
}

// --full exposes the original route, requestId, thread and delivery timestamps.
// Discard body, reply text, commands, and payload before putting anything in cache.
export function messagesOf(data) {
  requireData(Array.isArray(data.messages))
  const rows = new Map(), log=[]
  let partial = data.messages.length >= mailboxLimit || !!(data.truncated || data.hasMore || data.nextCursor)
  for (const m of data.messages.slice(0,mailboxLimit)) {
    requireData(m && typeof m.from_handle === 'string' && typeof m.type === 'string')
    const from=ref(m.from_handle), to=ref(m.to_handle), id=ref(m.id)
    if (!local(m) || !(session(to) || run(to)) || (!session(from) && m.type!=='worker_done')) continue
    let p = m.payload
    if (typeof p === 'string' && p) {
      try { p=JSON.parse(p) } catch {partial=true;continue}
    }
    if (m.type==='worker_done') {
      if (from && run(to) && to==='run:'+ref(m.run_id) && p?.outcome==='succeeded' &&
          ref(p.dispatchId) && ref(p.taskId) && time(m.created_at) && time(m.delivered_at)) {
        log.push({id:p.dispatchId,run:m.run_id,task:p.taskId,terminal:from,at:time(m.created_at)})
      }
      continue
    }
    const answer=object(p?.botAnswer)
    const request=object(p?.botRequest) && ['question','handoff'].includes(m.type)
    if (!answer && !request && (m.type!=='status' || p?.requestId || !session(to))) continue
    if (!id || !time(m.created_at)) {partial=true;continue}
    const kind=answer?'answer':request?m.type:'notice'
    const row={id,from,to,kind,at:time(m.created_at),delivered:time(m.delivered_at),
      sender:label(answer?p.botAnswer.from:p?.botRequest?.from,80),
      reason:answer?'':subject(m.subject),request:answer?ref(p.requestId):'',
      thread:ref(m.thread_id),runOk:!run(to) || to==='run:'+ref(m.run_id)}
    if (rows.has(id) && JSON.stringify(rows.get(id))!==JSON.stringify(row)) {
      rows.set(id,null)
      partial=true
    } else rows.set(id,row)
  }
  return {list:[...rows.values()].filter(Boolean),partial,log}
}

// A follow-up can name a closed item whose original handoff received a later
// answer. Return the two pieces of evidence separately.
function separateReceipt(row, to, items, mail, replies, addresses, now) {
  const numbers=[...row.reason.matchAll(/(?:#|单号?\s*#?)\s*(\d{1,9})(?!\d)/gu)].map(m=>Number(m[1]))
  if (new Set(numbers).size!==1) return null
  const related=items.filter(i=>i.n===numbers[0] && !i.stale && i.owner===to.id && i.status==='done' &&
    i.updated>=row.at && i.updated<=now)
  if (related.length!==1) return null
  const item=related[0]
  const id='msg_item_'+item.uid.replaceAll('-','')
  const original=mail.list.find(q=>q.id===id && q.kind==='handoff' && q.at<row.at &&
    q.from===row.from && q.to===row.to && q.sender===row.sender)
  if (!original) return null
  const answer=replies.get(id)?.slice().sort((a,b)=>b.at-a.at).find(a=>a.at>=row.at && a.at<=now && a.thread===id && a.delivered &&
    a.runOk && a.from===row.to && a.sender===to.name && (run(a.to) || addresses.get(a.to)===addresses.get(row.from)))
  return answer ? {item,answer} : null
}

// A Run mailbox is not a Bot identity. Only an explicitly linked answer
// from a verified home can identify the recipient of a Run-routed request.
export function messageView(mail, homes, roles, workers, items, now, at, itemCoverage, resolved=[]) {
  const result={available:!!mail && !!homes && !!roles.length,at,partial:false,unresolved:0,waiting:0,rows:[]}
  if (!result.available) return result
  result.partial=mail.partial || homes.partial
  const addresses=new Map(), replies=new Map()
  const dispatched=new Set(workers.map(w=>w.terminal).filter(Boolean))
  for (const home of homes.list) {
    const role=roles.find(r=>r.id===home.id)
    if (!role) continue
    for (const chat of home.chats) {
      if (dispatched.has(chat.id)) continue
      addresses.set(chat.id,addresses.has(chat.id)?null:role)
    }
  }
  for (const row of mail.list) {
    if (row.kind!=='answer') continue
    if (!row.request) {result.partial=true;continue}
    if (!replies.has(row.request)) replies.set(row.request,[])
    replies.get(row.request).push(row)
  }
  for (const row of mail.list) {
    if (row.kind==='answer') continue
    const from=addresses.get(row.from)
    let to=addresses.get(row.to)
    if (!from || (row.sender && row.sender!==from.name)) {
      if (to && row.kind!=='notice') result.unresolved++
      continue
    }
    const answers=(replies.get(row.id)||[]).sort((a,b)=>b.at-a.at)
    const notice=row.kind==='notice'
    if (!to && run(row.to) && row.runOk && answers.length) to=addresses.get(answers[0].from)
    if (from===to || (notice && !to)) continue
    let reason='', state=''
    const invalid=answers.some(a=>{
      const sender=addresses.get(a.from)
      return a.at<row.at || a.thread!==row.id || !a.runOk || !sender || sender!==to ||
        a.sender!==sender.name || (!run(a.to) && addresses.get(a.to)!==from)
    })
    const itemId=/^msg_item_([a-f0-9]{32})$/i.exec(row.id)?.[1]
    const item=itemId && items.find(i=>i.uid.replaceAll('-','')===itemId && !i.stale)
    const separate=!itemId && !answers.length && row.kind==='handoff' && to &&
      separateReceipt(row,to,items,mail,replies,addresses,now)
    if (!to || !row.runOk || invalid || row.at>now || answers[0]?.at>now) {
      state='待核实'
      reason=!to?'未核实收件岗位':'回执身份、时间或路由不一致'
    } else if (notice) state=row.delivered?'已送达':'已发出'
    else if (answers.length) state=answers[0].delivered?'已回复':'已回复 · 送达待核实'
    else if (item && ['done','canceled','cancelled'].includes(item.status)) state='已关单 · 未见回复'
    else if (separate) {
      const record=(!itemCoverage || itemCoverage.has(to.id)) && !homes.partial && row.sender===from.name &&
        handoffRecord({row,...separate,from,to,workers,log:mail.log || [],now})
      if (record) {resolved.push(record);continue}
      state='未见直接回复'
      reason='主题提及的 #'+separate.item.n+' 已关单，原交接另有后续回执。'
    } else if (row.kind==='handoff' && itemCoverage && !itemCoverage.has(to.id) && /(?:#|单号?\s*#?)\s*\d/u.test(row.reason)) {
      state='待核实'
      reason='正在核对收件岗位的工单'
    } else if ((itemId && !item) || now-row.at>=86400000) {
      state='待核实'
      reason=itemId && !item?'关联工单状态未核实':'超过 24 小时未见回执'
    } else if (!row.delivered) state='已发出'
    else {state='待回复';result.waiting++}
    if (state==='待核实') result.unresolved++
    const valid=state!=='待核实' && !notice
    result.rows.push({from:from.name,source:from.project,to:to?.name||'收件方待核实',target:to?.project||'',
      kind:notice?'通知':row.kind==='question'?'询问':'交接',subject:row.reason||'未提供主题',
      state,reason,at:row.at,delivered:row.delivered,replies:valid?answers.length:0,
      replyAt:valid && answers.length?answers[0].at:0,item:item?.n||0})
  }
  result.rows.sort((a,b)=>(b.replyAt||b.at)-(a.replyAt||a.at))
  result.partial ||= result.unresolved>0
  return result
}

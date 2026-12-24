import {join} from 'node:path'
import {homedir} from 'node:os'
import {local, ref, requireData} from './safe.mjs'

export async function readHost(orca, config, roster, signal) {
  const call = (method,args) => orca.host.call(method,args,{signal})
  const canList = orca.api?.major === 1 && orca.api.minor >= 10 && orca.host.has('agents.list')
  const {workspaces} = await call('workspace.list',{includeStatus:true})
  requireData(Array.isArray(workspaces))
  const known = new Map()
  const roles = config.roles.filter(r => roster.some(b => b.id === r.id))
  const sessions = []
  let unassigned = 0, partial = false
  const queue = []
  for (const w of workspaces.filter(local)) {
    const found = roles.filter(r => w.path === join(homedir(),'.orca','bots',r.folder)
      || (w.id && roster.find(b => b.id === r.id)?.workspace === w.id))
    if (found.length !== 1) {
      if (['permission','working'].includes(w.status?.state)) unassigned++
      continue
    }
    const role = found[0]
    if (known.has(role.id)) {known.set(role.id,null);partial = true;continue}
    const home = {id:role.id,state:ref(w.status?.state),agents:[]}
    known.set(role.id,home)
    if (canList && w.status?.terminalCount > 0) queue.push(async () => {
      try {
        const reply = await call('agents.list',{workspaceId:w.id})
        home.agents = reply.agents.map(a => ({terminal:ref(a.terminalId),state:ref(a.state)}))
      } catch { partial = true }
    })
  }
  await Promise.all(Array.from({length:3}, async () => {
    while (queue.length && !signal.aborted) await queue.shift()()
  }))
  for (const row of known.values()) if (row) sessions.push(row)
  return {sessions,unassigned, partial:partial || sessions.length < roles.length || !canList}
}

#!/usr/bin/env python3
"""Isolated protocol fixture. This file never invokes Orca."""
import os,sys,json
from pathlib import Path
a=sys.argv[1:]
assert a.pop()=='--json'
store=Path(os.environ['FIXTURE'])
db=json.loads(store.read_text())
me=os.environ['ACTOR']
def val(k,d=None):return a[a.index(k)+1] if k in a else d
def item():return db['items'][int(a[3])-1]
def bid(name):return 'id-'+name
def home(name):
    path=store.parent/'company/.orca-hq-v4/managed/identities.json'
    return json.loads(path.read_text())[name]['home'] if path.exists() else 'H'
def emit(row,kind,data):
    events=db.setdefault('events',{}).setdefault(row['uid'],[])
    n='e'+str(1+len(events))
    events.append(dict(id=n,kind=kind,actor=dict(kind='bot',botId=bid(me),chatId=home(me)),data=data,at=1797850000000+len(events)))
    row['lastEventId']=n
    row['version']=len(events)
    return n
key=' '.join(a[:2])
if key=='status':out={}
elif key=='bot chats':out=dict(chats=[dict(id=home(me),self=True,home=True,closed=False)])
elif key=='bot list':
    out={'bots':[dict(id=bid(n),name=n,self=n==me,chats=dict(home=True),paused=False,linked=[]) for n in db['names']]}
elif key=='bot item':
    cmd=a[2]
    if cmd=='list':
        name=val('--bot')
        data=[r for r in db['items'] if r['owner']['botId']==bid(name)]
        start=int(val('--cursor','0'))
        out=dict(botId=bid(name),items=data[start:start+1],nextCursor=str(start+1) if len(data)>start+1 else None)
    elif cmd=='add':
        target=val('--for','bot:'+me)[4:]
        assert me in db['names'] and target in db['names']
        i=len(db['items'])+1
        r=dict(number=i,uid='n'+str(i),owner={'botId':bid(target)},madeBy={'botId':bid(me)} if me!=target else None,
               status='working' if me==target else 'planned',title=val('--title'),doneMeans=val('--done-means'),
               description=val('--description'),version=1,links=[],updatedAt=1797850000000)
        if r['title'].startswith(('【经营审批】','【跨项目审批】','【审批演练】','【纸面协作】','【项目接入】','【接入演练】')):
            r.update(status='in_progress',chat=dict(kind='home',id=home(me)),assignee=dict(kind='bot',botId=bid(me)),question=None)
            emit(r,'made',{k:r[k] for k in ['title','status','description','doneMeans']})
        db['items'].append(r)
        out={'item':r}
    elif cmd=='show':out=dict(item=item(),events=db.get('events',{}).get(item()['uid'],[]))
    elif cmd in ('set','comment'):
        r=item()
        assert r['owner']['botId']==bid(me)
        if val('--expected-version'):assert str(r['version'])==val('--expected-version')
        if r.get('chat'):
            assert val('--status') in ('needs-you','done')
            nxt=val('--status').replace('-','_')
            data=dict(text=val('--comment'))
            if nxt=='needs_you':
                opts=[dict(label=a[i+1]) for i,k in enumerate(a) if k=='--option']
                data['ask']=dict(context=data['text'],questions=[dict(prompt=val('--ask'),options=opts)])
                eid=emit(r,'commented',data)
                r['question']=dict(eventId=eid,decisions=[dict(question=val('--ask'),replies=[dict(**o,recommended=False) for o in opts])])
            else:emit(r,'commented',data)
            emit(r,'status',{'from':r['status'],'to':nxt})
            r['status']=nxt
        else:
            if val('--comment') and not val('--status'):raise ValueError('comment requires matching status')
            if val('--status')=='done':r['closeNote']=val('--comment')
            for opt in ['status','description']:
                if val('--'+opt):r[opt]=val('--'+opt).replace('-','_') if opt=='status' else val('--'+opt)
            r['version']+=1
        out={'item':r}
    else:raise ValueError(cmd)
elif key=='automations list':out={'automations':db['jobs']}
elif key=='automations trigger-options':out={}
elif key=='automations create':
    assert '--disabled' in a
    j={'id':str(len(db['jobs'])+1),'name':val('--name'),'timezone':val('--timezone'),'rrule':val('--trigger'),'prompt':val('--prompt'),
       'enabled':False,'bot':dict(botId=bid(val('--bot')),runsIn=val('--runs-in'),resultsTo=val('--results-to'),agentSetup=dict(agent=val('--agent'),launch=dict(model=val('--model'),options=dict(effort=val('--effort')))))}
    db['jobs'].append(j)
    out={'automation':j}
elif key=='automations show':out={'automation':db['jobs'][int(a[2])-1]}
else:raise ValueError(a)
if key=='automations create' or a[:3] in (['bot','item','set'],['bot','item','comment'],['bot','item','add']):
    store.write_text(json.dumps(db))
    if a[:3]==['bot','item','add'] and os.environ.get('DROP_ACK')==val('--for','self'):sys.exit(1)
print(json.dumps({'ok':True,'result':out}))

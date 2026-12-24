import subprocess,json,os,select,time,sys
def rate():
 p=subprocess.Popen(['codex','app-server','--listen','stdio://'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
 try:
  end=time.monotonic()+25
  def rpc(i,m,args):
   p.stdin.write(json.dumps(dict(id=i,method=m,params=args))+'\n');p.stdin.flush()
   while time.monotonic()<end and select.select([p.stdout],[],[],max(0,end-time.monotonic()))[0]:
    line=p.stdout.readline()
    if not line:break
    val=json.loads(line)
    if val.get('id')==i:return val.get('result',{})
   raise ValueError('rate query timed out')
  rpc(1,'initialize',{'clientInfo':{'name':'orca_hq','title':'Orca HQ','version':'4.8'}})
  p.stdin.write('{"method":"initialized"}\n');p.stdin.flush()
  return rpc(2,'account/rateLimits/read',{})
 finally:
  p.terminate()
  try:p.wait(3)
  except subprocess.TimeoutExpired:p.kill();p.wait()

from datetime import datetime,timezone
import re
from api import check
import api as a
import routing

def fraction(v):
    check(type(v) in (float,int) and 0<=v<=1,'未知额度')
    return round(100*v,2)

def _iso_ms(ms):
    if not isinstance(ms,(int,float)) or ms<=0:return '—'
    return datetime.fromtimestamp(ms/1000,a.TZ).isoformat(timespec='minutes')

def _rem_from_used(used):
    if not isinstance(used,(int,float)) or not 0<=used<=100:return None
    return round(max(0.0,100.0-float(used)),2)

def infer_window_mins(row):
    wm=row.get('window_mins') or row.get('windowMinutes')
    if isinstance(wm,(int,float)) and wm>0:return int(wm)
    name=str(row.get('window') or '').lower()
    m=re.search(r'(\d+)\s*min',name)
    if m:return int(m.group(1))
    if '5h' in name or 'session' in name:return 300
    if 'month' in name or '30d' in name:return 43200
    if 'week' in name or '7d' in name:return 10080
    return 10080

def _parse_reset(reset_str):
    if not isinstance(reset_str,str) or not reset_str or reset_str=='—':return None
    try:
        dt=datetime.fromisoformat(reset_str.replace('Z','+00:00'))
        return dt if dt.tzinfo else dt.replace(tzinfo=a.TZ)
    except ValueError:
        return None

def window_metrics(row,now=None):
    """Compute remaining, duration, time-left ratio and burn-rate pacing for one quota window."""
    rem=row.get('remaining')
    if type(rem) not in (int,float) or not 0<=rem<=100:return None
    wm=infer_window_mins(row)
    kind='short' if wm<=720 else 'long'
    now_dt=now or datetime.now(a.TZ)
    reset_dt=_parse_reset(row.get('reset'))
    mins_left=None
    if reset_dt is not None:
        delta=(reset_dt-now_dt).total_seconds()/60.0
        if 0<delta<=wm*1.15:
            mins_left=round(delta,1)
    time_ratio=min(1.0,max(0.0,mins_left/wm)) if mins_left is not None else 0.5
    pacing=round((rem/100.0)/max(time_ratio,0.08),3)
    return dict(
        window=str(row.get('window') or ''),
        kind=kind,
        window_mins=wm,
        remaining=float(rem),
        reset=row.get('reset','—'),
        mins_left=mins_left,
        time_ratio=round(time_ratio,4),
        pacing=pacing,
    )

def pool_health(q,now=None):
    """Summarize a provider's short (5h) and long (weekly) quota windows for Pacing routing."""
    cfg=routing.pacing_policy()
    rows=[window_metrics(w,now=now) for w in (q or {}).get('windows',[])]
    if not rows or any(r is None for r in rows):
        return dict(available=False,min_remaining=0.0,weekly_remaining=0.0,weekly_pacing=0.0,
                    weekly_hours_left=None,weekly_expiring=False,short=None,
                    short_constrained=False,short_use_bonus=False,windows=[])
    min_rem=min(r['remaining'] for r in rows)
    longs=sorted([r for r in rows if r['kind']=='long'],key=lambda r:r['window_mins'],reverse=True)
    shorts=sorted([r for r in rows if r['kind']=='short'],key=lambda r:r['window_mins'])
    weekly=longs[0] if longs else rows[0]
    short=shorts[0] if shorts else None
    w_hours=round(weekly['mins_left']/60.0,2) if weekly['mins_left'] is not None else None
    w_expiring=bool(w_hours is not None and 0<w_hours<=cfg['weekly_expiry_hours'] and weekly['remaining']>=cfg['weekly_expiry_min'])
    s_constrained=bool(short and short['remaining']<=cfg['short_warn'] and (short['mins_left'] is None or short['mins_left']>cfg['short_cooldown_mins']))
    s_use_bonus=bool(short and short['remaining']>=cfg['short_use_min'] and short['mins_left'] is not None
                     and 0<short['mins_left']<=cfg['short_use_window_mins'] and weekly['pacing']>=0.9)
    return dict(
        available=min_rem>routing.policy()['stop'],
        min_remaining=min_rem,
        weekly_remaining=weekly['remaining'],
        weekly_pacing=weekly['pacing'],
        weekly_hours_left=w_hours,
        weekly_expiring=w_expiring,
        short=short,
        short_constrained=s_constrained,
        short_use_bonus=s_use_bonus,
        windows=rows,
    )

def orca_accounts():
    """Read unified multi-window rate limits from Orca's native account list when available."""
    try:
        data=a.cli('account','list',timeout=15)
    except Exception:
        return {}
    rl=(data or {}).get('rateLimits') or {}
    out={}
    cx=rl.get('codex') or {}
    if cx.get('status')=='ok':
        wins=[]
        for key in ('session','weekly'):
            w=cx.get(key)
            if not isinstance(w,dict):continue
            rem=_rem_from_used(w.get('usedPercent'))
            if rem is None:continue
            wm=int(w.get('windowMinutes') or (300 if key=='session' else 10080))
            wins.append(dict(window=f'{wm} min',window_mins=wm,remaining=rem,reset=_iso_ms(w.get('resetsAt'))))
        if wins:out['codex']=wins
    ag=rl.get('antigravity') or {}
    if ag.get('status')=='ok':
        wins=[]
        buckets=[b for b in (ag.get('buckets') or []) if isinstance(b,dict) and str(b.get('id','')).startswith('gemini-')]
        if buckets:
            for b in buckets:
                rem=_rem_from_used(b.get('usedPercent'))
                if rem is None:continue
                wm=int(b.get('windowMinutes') or (300 if '5h' in b['id'] else 10080))
                wins.append(dict(window=b['id'],window_mins=wm,remaining=rem,reset=_iso_ms(b.get('resetsAt'))))
        else:
            for key,bid,def_wm in (('session','gemini-5h',300),('weekly','gemini-weekly',10080)):
                w=ag.get(key)
                if not isinstance(w,dict):continue
                rem=_rem_from_used(w.get('usedPercent'))
                if rem is None:continue
                wm=int(w.get('windowMinutes') or def_wm)
                wins.append(dict(window=bid,window_mins=wm,remaining=rem,reset=_iso_ms(w.get('resetsAt'))))
        if wins:out['antigravity']=wins
    return out

def codex():
    value=rate()['rateLimits']
    check(value.get('limitId') in (None,'codex'),'未知账户窗口')
    result=[]
    for key in ('primary','secondary'):
        v=value.get(key)
        if not v:continue
        wm=int(v['windowDurationMins'])
        result.append(dict(window=str(wm)+' min',window_mins=wm,remaining=fraction(1-v['usedPercent']/100),
                   reset=datetime.fromtimestamp(v['resetsAt'],a.TZ).isoformat(timespec='minutes')))
    return result

def gemini():
    p=subprocess.run(['agy','usage','--json'],text=True,stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=40)
    buckets=json.loads(p.stdout)['command']['data']['groups']
    return [dict(window=b['id'],window_mins=300 if '5h' in b['id'] else 10080,remaining=fraction(b['remaining_fraction']),
        reset=datetime.fromisoformat(b['reset_time'].replace('Z','+00:00')).astimezone(a.TZ).isoformat(timespec='minutes'))
        for g in buckets for b in g['buckets'] if b['id'].startswith('gemini-')]

def probe(agents=('codex','antigravity')):
    result={}
    cached=orca_accounts()
    for agent in dict.fromkeys(agents):
        windows=cached.get(agent)
        if not windows:
            try:windows={'codex':codex,'antigravity':gemini}[agent]()
            except (KeyError,TypeError,ValueError,IndexError,OSError,subprocess.SubprocessError):
                windows=[]
        result[agent]=dict(at=a.stamp(),windows=windows)
    return result

def status(row):
    if not row['windows']:return '未知'
    h=pool_health(row)
    if h['min_remaining']<=routing.policy()['stop']:return '暂停调用'
    if h['min_remaining']<=routing.policy()['warn'] and not h['weekly_expiring']:return '偏低'
    if h['short_constrained']:return '5h偏紧'
    if h['weekly_pacing']<0.85:return '消耗偏快'
    return '正常'

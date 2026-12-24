"""Recompute the two matched batches from the original receipts. No client calls."""
import math
from pathlib import Path
import api as a,benchmark52 as bench,online52,routing
from api import check

def load(directory):
    rows=[]
    for path in sorted(Path(directory).glob('*.json')):
        row=a.read(path)
        check(path.name==row['profile'].replace('/','-')+'-'+str(row['part'])+'.json','答卷文件与档位不符')
        rows.append(row)
    return build(rows)

def build(rows):
    q=bench.questions()
    pairs={};papers=[online52.paper(i) for i in (0,1)]
    keys=online52.profiles()
    for row in rows:
        key=row['profile'];part=row['part']
        check(key in keys and type(part)==int and part in (0,1),'非计划档位或批次')
        check(row['suite']==q['suite'] and row['prompt']==a.digest(papers[part][1]),'非同版盲测题')
        check(all(row[k]==v for k,v in routing.selection(key).items()),'模型身份不符')
        elapsed=row['elapsed']
        check(type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed>0,'耗时错误')
        check(part not in pairs.setdefault(key,{}),'同一档位重复批次')
        pairs[key][part]=row
    runs={}
    for key,parts in pairs.items():
        check(set(parts)=={0,1},'缺少配对批次 '+key)
        runs[key]={}
        for part,row in parts.items():
            ids=set(papers[part][0].values())
            if 'error' in row:
                check(row['error'] in ('client','timeout','format') and 'answers' not in row,'错误类型无效')
                runs[key].update(dict.fromkeys(ids,None))
            else:
                check(row['answers'].keys()==ids and None not in row['answers'].values(),'批次题号或答卷无效')
                runs[key].update(row['answers'])
    grades=bench.score(a.dump(dict(suite=q['suite'],runs=runs)))['results']
    for key,grade in grades.items():
        ordered=[pairs[key][i] for i in (0,1)]
        grade['seconds']=[row['elapsed'] for row in ordered]
        grade['errors']=[row.get('error') for row in ordered]
        grade['mean']=round(sum(grade['seconds'])/2,2)
    return dict(suite=q['suite'],rows=rows,results=grades)

def verify(data):
    check(data==build(data['rows']),'工程实测结果与原始答卷不一致')

def table_rows(data):
    for k,grade in sorted(data['results'].items(),key=lambda pair:(-pair[1]['correct'],pair[1]['mean'])):
        missed=[i for i in grade['incorrect'] if i not in grade['failed']]
        yield [k,str(grade['correct'])+'/50',*grade['seconds'],grade['mean'],
               '、'.join(missed) or '—','、'.join(err for err in grade['errors'] if err) or '—']

"""Local daily CSV, no network, no account credentials."""
import argparse
import csv
from datetime import date
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
import re

FIELDS="product,date,platform,account,creative,window,currency,spend,impressions,clicks,registrations".split(',')

def aggregate(paths,day,product):
    date.fromisoformat(day)
    sums={}
    for ix,path in enumerate(paths,1):
        if path.is_symlink() or not path.is_file():
            raise ValueError('文件不可读或为链接')
        with path.open('r',encoding='utf-8-sig',newline='') as f:
            rows=csv.DictReader(f,strict=True)
            if rows.fieldnames!=FIELDS:
                raise ValueError(f'文件 {ix} 的表头不匹配')
            n=1
            for n,row in enumerate(rows,2):
                if None in row or any(not v or not v.strip() or not v.isprintable() or len(v)>100 for v in row.values()):
                    raise ValueError(f'文件 {ix} 第 {n} 行缺值、过长或多列')
                if row['product']!=product:
                    raise ValueError(f'文件 {ix} 第 {n} 行产品不属于 {product}，整日报表拒绝汇总')
                if row['date']!=day:
                    raise ValueError(f'文件 {ix} 第 {n} 行不是目标日期')
                dim=tuple(row[k].strip() for k in ('platform','account','window','currency'))
                creative=row['creative'].strip()
                group=sums.setdefault(dim,{})
                if creative in group:
                    raise ValueError(f'文件 {ix} 第 {n} 行重复，请核对分组与素材')
                if not re.fullmatch('[0-9]{1,15}([.][0-9]{1,4})?',row['spend']) or any(
                        not re.fullmatch('[0-9]{1,15}',row[k]) for k in FIELDS[-3:]):
                    raise ValueError(f'文件 {ix} 第 {n} 行金额或计数错误')
                group[creative]=(Decimal(row['spend']),*(int(row[k]) for k in FIELDS[-3:]))
            if n==1:
                raise ValueError('只有表头，不能认作零')
    return sums

def region(data):
    spend,views,clicks,regs=data
    def fmt(x):
        return str(x.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))
    return [str(spend),str(views),str(clicks),str(regs),fmt(Decimal(clicks)*100/views)+'%' if views else '不可计算',
            fmt(spend/regs) if regs else '无转化']

def totals(group):
    return region(tuple(sum(column) for column in zip(*group.values())))

def daily(folder,day,product):
    sub=folder/day
    root=folder/(day+'.csv')
    if folder.is_symlink() or sub.is_symlink() or root.is_symlink():
        raise ValueError('拒绝读取链接')
    files=sorted(sub.glob('*.csv')) if sub.is_dir() else []
    if root.exists():
        if files:
            raise ValueError('同一天有单文件及子目录报表，请保留一种输入')
        files=[root]
    return aggregate(files,day,product)


if __name__=='__main__':
    import api
    p=argparse.ArgumentParser()
    p.add_argument('reports',type=Path)
    p.add_argument('day')
    args=p.parse_args()
    project,=[x for x in api.PROJECTS.values() if 'ADS' in x['stages'] and Path.cwd().resolve()==api.ROOT/'bots'/api.binding()['folders'][x['stages']['ADS']]]
    expected=api.ROOT/project['data']/'reports'
    api.check(api.safe(args.reports)==expected,'报表目录与项目不符')
    groups=daily(expected,args.day,project['code'])
    api.check(groups,'未找到报表')
    for dim,group in groups.items():
        print(args.day,*dim,sep=' | ')
        print('素材 | 消耗 | 曝光 | 点击 | 注册 | CTR | 注册成本')
        for creative,row in group.items():
            print(creative,*region(row),sep=' | ')
        print('合计',*totals(group),sep=' | ')

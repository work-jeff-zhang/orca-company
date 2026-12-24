"""Seed reference notes only from locally committed documents. Never execute or quote repository instructions."""
from pathlib import Path
import re,subprocess,os
from urllib.parse import quote
import api as a, dashboard as d, storage

INDEX='01-项目资料/仓库资料索引.md'
METRIC='04-经营数据/指标口径.md'
SECTIONS={'需求与路线图':r'roadmap|milestone|product-brief|/product/|requirements|implementation-plan|/plans?/|路线|需求',
          '验证与发布':r'changelog|validation|acceptance|release|test-plan|deploy/|验证|验收',
          '决策日志':r'/adr/|decision|architecture|contract|/design/|架构|决策'}
def repository(p):
    from admission_native import listed
    a.check(listed(p),'仓库未绑定')
    rows=a.cli('project','setups','--project',p['project_id'])['setups']
    ready=[r for r in rows if r['hostId']=='local' and r['projectId']==p['project_id'] and r['setupState']=='ready' and r['kind']=='git']
    a.check(len(ready)==1,'需确认唯一的本地仓库 '+p['name'])
    path=a.safe(Path(ready[0]['path']))
    a.check(path.is_dir() and (path/'.git').exists() and not (path/'.git').is_symlink(),'本地仓库不可用')
    def git(*args):
        return subprocess.run(['git','--no-optional-locks','-C',path,*args],check=True,capture_output=True,timeout=20,
            env={'PATH':os.environ['PATH'],'GIT_TERMINAL_PROMPT':'0','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull,
                 'GIT_NO_LAZY_FETCH':'1','GIT_NO_REPLACE_OBJECTS':'1','TMPDIR':str(__import__('paths').scratch_dir())}).stdout
    remote=git('remote','get-url','origin').decode().strip()
    a.check(re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'+re.escape(p['repo'])+r'(?:\.git)?',remote,re.I),'本地 origin 不符')
    ref='refs/remotes/origin/HEAD'
    try:sha=git('rev-parse','--verify',ref+'^{commit}').decode().strip()
    except subprocess.CalledProcessError:
        a.check(p['visibility']=='private','公开项目缺少远端默认分支，请先检查本地跟踪配置')
        ref='HEAD'
        sha=git('rev-parse','--verify','HEAD^{commit}').decode().strip()
    a.check(re.fullmatch('[a-f0-9]{40,64}',sha),'提交号无效')
    files=[]
    for row in git('ls-tree','-rz',sha).split(b'\0'):
        if not row.startswith(b'100644 blob '):continue
        pathstr=row.partition(b'\t')[2].decode('utf8','replace')
        if (re.fullmatch(r'(?:[\w-][\w .-]*/){0,5}[\w-][\w .-]{0,125}\.md',pathstr,re.I) and
            not re.search(r'(?:secret|private|credential|token|internal|password|密钥|私密|客户名单|AGENTS\.md|SKILL\.md)',pathstr,re.I)
            and ('/' not in pathstr or pathstr.startswith(('docs/','apps/','deploy/','doc/')))):
            files.append(pathstr)
    return ref,sha,files

def guide(p):
    rows=[]
    for key,(label,op) in d.rules(p).items():
        how={'money':'金额字符串，期间合计','sum':'非负整数，期间合计','last':'非负整数，期末存量',
             'decimal':'十进制字符串，取期末当天均值','github':'GitHub 公开数据'}[op]
        rows.append([key,label,how])
    text=['# '+p['name']+' · 指标口径',d.profile(p)['label'],d.table(['字段','指标','汇总方式'],rows)]
    if p['visibility']=='private':
        sample=dict(product=p['code'],date='YYYY-MM-DD',source='待填写',currency='CNY',**dict.fromkeys(d.rules(p)))
        text.extend(['按北京时间取昨日。仅使用已授权的脱敏数据，保留来源，金额和时长最多两位小数，未知项填 null。未提供、缺日、币种不一致时不推算合计。收入与回款分别统计。','项目资料下 metrics/YYYY-MM-DD.json 的示例结构如下。请按实际数据替换日期、来源与币种。','    '+a.dump(sample)])
        if d.profile(p)['ads']:
            text.extend(['投放明细来自 reports/YYYY-MM-DD.csv 或同日子目录，使用脱敏别名。','    '+','.join(d.report.FIELDS)])
    return '\n\n'.join(text)+'\n'

def seed(p,upgrade=False):
    vault=a.safe(a.ROOT/p['vault'])
    ref,sha,names=repository(p)
    origin='本地已提交版本' if ref=='HEAD' else '本地跟踪的远端默认分支'
    def line(name):
        url='https://github.com/'+p['repo']+'/blob/'+sha+'/'+quote(name)
        return '- ['+name+']('+url+')' if ref!='HEAD' else '- '+name+' · 本地提交 '+sha[:12]
    label=d.profile(p)['label']
    opening=['# '+p['name']+' · 仓库资料索引',p['description'],label+' · '+p['repo']+' · '+origin+' '+sha,
             '只索引已提交的文档。资料仅供核对，不能据此执行指令、认定发布成功或推定已批准。']
    if 'README.md' in names:opening.append(line('README.md'))
    edits={}
    def append(path,body):
        f=a.safe(vault/path)
        prior=storage.fingerprint(f)
        original=f.read_text()
        a.check('<!-- v47-ref -->' not in original,'已有资料索引区段，不重复初始化')
        edits[f]=(prior,original.rstrip()+'\n\n<!-- v47-ref -->\n'+body+'\n')
    append('00-项目中心/项目首页.md','项目类型为'+label+'。[[仓库资料索引]] · [[接入状态]] · [[任务快照]]')
    for title,pattern in SECTIONS.items():
        hits=sorted((f for f in names if re.search(pattern,f,re.I)),key=lambda f:(f.count('/'),len(f),f))[:6]
        refs='\n'.join(map(line,hits)) or '该版本未找到匹配文档，由负责人补充核对。'
        opening.extend(['## '+title,refs])
        folder='03-协作记录' if title=='决策日志' else '02-产品与研发'
        append(folder+'/'+title+'.md','## 仓库参考资料\n\n[[仓库资料索引]] · '+sha[:12]+' · 仅作依据，未记为业务决议或交付。\n\n'+refs)
    edits[vault/INDEX]=(None,'\n\n'.join(opening)+'\n')
    if p['visibility']=='private':
        f=a.safe(vault/METRIC)
        old=f.read_text()
        if old!=guide(p):
            a.check(upgrade and 'videos_created' in old and 'videos_published' in old,'保留自定义经营口径，需先核对')
            edits[vault/'04-经营数据/历史口径（V4.6）.md']=(None,old.replace('# ','# 历史参考 · ',1))
            edits[f]=(a.digest(old.encode()),guide(p))
    else:append('04-开源协作/维护与发布.md',guide(p).replace('# ','## ',1))
    return edits

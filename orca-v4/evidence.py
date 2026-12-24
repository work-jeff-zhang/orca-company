"""Local completeness checks only. Never execute submitted commands or read referenced files."""
import re
import unicodedata
import api as a
from api import check

_EMPTY=re.compile(r'(?:无|暂无|待补(?:充)?|待定|待填写|稍后补充|见上|略|已?完成|已?通过|测试通过|全部通过|成功|已验证|已核对|正确|正常|符合预期|ok|done|pass(?:ed)?|todo|tbd|n/?a|null|none|[-.。…]+)[。.!！]*',re.I)
_HASH=r'(?<![\da-fA-F])[\da-fA-F]{12,64}(?![\da-fA-F])'
_MARKED=r'(?i)(?<![a-z])commit\s*[:=]\s*('+_HASH+r')'
_RUN=re.compile(r'(?:命令|复现步骤|运行步骤|操作步骤|执行步骤|步骤|command|repro)\s*[:=]?\s*[^\s:;,。]+|'
                r'\b(?:go test|cargo (?:test|check)|pytest|python3? |node |pnpm |npm |yarn |bun |gradlew|xcodebuild|swift test|make |curl |bash |sh |ctest|mvn |docker )|\./[\w.-]+',re.I)
_RESULT=re.compile(r'(?:实测|实际(?:输出|结果)?|输出|观测|得到|返回|观察到|actual|observed|result)\s*[:=为]?\s*[^\s:;,。]+|'
                   r'\d+\s*(?:/\s*\d+|项?通过|失败|passed|tests?)|(?:通过|passed)\s*[=:]?\s*\d+|'
                   r'\b(?:exit|rc)\s*(?:code)?\s*[=:]?\s*\d+|(?:只计|计入|生成|拒绝|保留|剩余|写入|新增)[了为 ]*[一二三四五六七八九十零\d]+',re.I)

def meaningful(value):
    return isinstance(value,str) and bool(value.strip()) and not _EMPTY.fullmatch(value.strip())

def require(missing):
    check(not missing,'双评前缺少以下证据，请在原单补充后重试：'+'、'.join(missing))

def observed(text,*,steps):
    text=unicodedata.normalize('NFKC',text)
    text=text.replace('按原单核对版本与实测,后续阶段另审。','')
    text=text.replace('实际命令','命令').replace('实际步骤','步骤')
    # Missing-field declarations cannot stand in for a recorded observation.
    text=re.sub(r'(?:未提供|缺少|缺失|暂无|无|未记录|没有)(?:实际|实测)?(?:结果|输出|命令|步骤|记录)[^。;\n]*','',text)
    text=re.sub(r'(?:命令|步骤|实测|实际|输出|观测|返回|observed|actual|result)(?:结果|输出)?\s*[:=]?\s*(?:待补充?|待定|暂无|未测|无记录|缺失|未提供|未执行|todo|tbd|n/a)[^。;\n]*','',text,flags=re.I)
    missing=[]
    if steps and not _RUN.search(text):missing.append('实际命令或复现步骤')
    if not _RESULT.search(text):missing.append('可核对的实测输出或测试计数')
    return missing

def stage(step,data,work,*,cross=False,fixture=False):
    import federation
    missing=[name for key,name in [('requirement','子单要求'),('objective','主单目标'),('delivery','实际交付'),('proof','核验依据')]
             if not meaningful(data.get(key))]
    if type(data.get('version'))!=int or data['version']<1:missing.append('当前子单版本')
    require(missing)
    if step not in ('DEV','QA') or fixture:return
    delivery=data['delivery'];proof=data['proof']
    # The scenario package has its own exact oracle and paired receipt checks.
    if cross:
        version=federation.commit_id(delivery)
    else:
        hits=re.findall(_MARKED,delivery) or re.findall(_HASH,delivery)
        check(len(set(hits))==1,'双评前请明确唯一交付版本，用 commit= 或附单一产物摘要（12–64 位十六进制）')
        version=hits[0]
    declared=re.findall(_MARKED,proof)
    check(all(x.lower()==version.lower() for x in declared),'补证与交付提交号不一致')
    # Only use reports from the matched Worker. Never count requirements or
    # unrelated links as observed results. Cross-project reports stay local.
    reports=[v['report'] for v in data['links'] if isinstance(v,dict) and v.get('kind')=='dispatch'
             and v.get('ref')==work['results'][0].get('dispatch') and isinstance(v.get('report'),str)]
    require(observed('\n'.join([delivery,proof,*reports]),steps=cross))

def joint(s,test):
    import cross
    cross.validate(s)
    codes=cross.slots(s)
    require([k for k in ('contract','acceptance',*codes) if not meaningful(s[k])])
    if test is None:return
    check(test.get('environment')=='staging' and test.get('result')=='pass'
          and re.fullmatch('[a-f0-9]{64}',test.get('snapshot','')),'联合验收缺少成功的同版 staging 快照')
    require([code+' 完整提交号' for code in codes if not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}',test.get(code,''))])
    text=test.get('evidence')
    check(meaningful(text),'联合验收缺少实测记录')
    require(observed(text,steps=any('DEV' in a.PROJECTS[c]['cross_plan'] for c in codes)))

def check_evidence_pack(material):
    """Zero-token deterministic preflight for JSON evidence packs before invoking LLM review."""
    import json
    from pathlib import Path
    s=(material or '').strip()
    if not (s.startswith('{') and s.endswith('}')):
        return []
    try:
        pack=json.loads(s)
    except ValueError:
        return []
    if not isinstance(pack,dict) or not ({'commit','commands','actual'} & set(pack)):
        return []
    missing=[]
    commit=str(pack.get('commit') or '').strip()
    if not re.fullmatch(r'[0-9a-fA-F]{7,64}',commit):
        missing.append('有效 commit 提交号')
    if 'exit_code' in pack and pack['exit_code']!=0:
        missing.append(f"测试命令退出码非零 ({pack['exit_code']})")
    if not meaningful(str(pack.get('actual') or '')):
        missing.append('实测结果 actual')
    ev_path=pack.get('evidence_path')
    if ev_path:
        p=Path(ev_path)
        if not p.is_absolute():p=a.ROOT/p
        if not p.is_file():missing.append('证据文件不存在: '+str(ev_path))
    return missing

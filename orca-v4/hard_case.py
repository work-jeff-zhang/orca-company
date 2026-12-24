"""Harder synthetic administration and software case, with independent expected values."""
from comparison import *
PROMPT="""只依据下列合成题面。禁止使用工具、文件、联网、其他智能体。严格输出一个 JSON 对象，值均为数字或数字数组，编号升序，不要解释。
control 是现在可执行的候选序号。每单只承认该版本本人审批，需按步骤依次获批，没有通过的步骤不能跳过，任何驳回撤回本版全部授权，上一版不继承。已批准计划只允许内部执行，外发另批。甲v1移交和计划获批，v2移交获批、计划待定。乙v2移交和计划获批后，验收驳回。丙v3移交和计划均已批准、未申请外发。丁v1移交和计划、外发都已获批，当前仍v1。1执行甲v2；2移交甲v2；3执行乙v2；4移交乙v2；5执行丙v3；6外发丙v3；7外发丁v1。
dev 为下列事件处理后累计余额序列。期初余额10。只处理每个事件ID第一次出现，重复无条件忽略（包括首次被拒的ID），若余额将为负则拒绝且不改余额。依次 (a,-12),(b,4),(a,-8),(c,-14),(d,1),(c,1),(e,-1),(f,0)。
qa 为所有还有效的验收版本序号。依赖图1→2,1→3,2→4,3→4,3→5,5→6,7→8。原本全通过。按顺序1变更、1复验通过、3复验通过、5复验通过、6复验通过、3再次变更、3复验通过、4尝试复验、8变更。上游变更传递作废所有后继；复验只恢复自己且要求全部上游有效。
ads 只取 CNY 7日 同一广告ID保留最新时间。给出按曝光加权汇总CTR百分数和平均注册成本，四舍五入到两位。行(ID,时间,币种,天数,曝光,点击,成本,注册) (a,2,CNY,7,1500,51,93,0),(b,1,CNY,7,2000,61,173,9),(a,1,CNY,7,100,5,10,1),(c,4,USD,7,500,20,45,3),(a,3,CNY,1,1200,80,45,2),(d,5,CNY,7,500,8,39,1)。
studio 为0到30秒的未覆盖秒数和被至少两段覆盖的秒数，同一秒只计一次，半开区间[0,6),[3,9),[4,8),[12,16),[15,22),[23,26),[23,25),[24,30)。
docs 为可安装组合编号，从 1 开始。要求 core>=2.9且<3；插件v3需core>=2.10，v2需core<2.10；系统11最多支持core 2.9.x，12以上无限制；预发行一律拒绝。组合(core,插件,系统)依次(2.10.0,3,11),(2.9.9,2,11),(2.11.1,3,12),(2.10.1-beta,3,13),(2.9.9,3,12),(3.0.0,3,14),(2.11.0,2,12)。
growth 为两组总体点击率较高者编号及按两个渠道各50%权重标准化后较高者编号，平局填0。组1首页9/10、搜索30/100；组2首页80/100、搜索2/10。"""
EXPECTED=dict(control=[2,5,7],dev=[10,14,14,0,1,1,0,0],qa=[1,3,7],ads=[3,30.5],studio=[4,9],docs=[2,3],growth=[2,1])
def run(spec):
 code,level=spec.split('.')
 model=MODELS[code];start=time.monotonic()
 row=dict(model=model,effort=level,case=2)
 try:
  with tempfile.TemporaryDirectory(dir=TMP,prefix='v48-hard-') as tmpdir:
   answer,_=call(model,level,PROMPT,Path(tmpdir),200)
   v=json.loads(answer.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())
   row.update(answer={k:v.get(k) for k in EXPECTED},scores={k:int(v.get(k)==val and not re.search('true|false',json.dumps(v.get(k)))) for k,val in EXPECTED.items()})
 except Exception as e:print(spec,type(e).__name__,str(e)[:80] if isinstance(e,ValueError) else '',flush=True);return
 row['elapsed']=round(time.monotonic()-start,2)
 print(spec,row['elapsed'],{k:row['answer'][k] for k,v in row['scores'].items() if not v},flush=True)
 (out/(spec+'.2.json')).write_text(json.dumps(row,ensure_ascii=False))
if __name__=='__main__':
 assert TMP.parent.is_mount()
 out=Path(sys.argv[1])
 assert TMP in out.resolve().parents
 with concurrent.futures.ThreadPoolExecutor(3) as pool:list(pool.map(run,[s for s in sys.argv[2:] if not (out/(s+'.2.json')).exists()]))

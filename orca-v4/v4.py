"""Personal AI company management. Owner terminal entry point."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import argparse, json, re, time
from urllib.parse import parse_qs, urlparse
import api as a, dashboard, cross
from api import check, read, ROOT, BASE, runtime

import registry, native

import scheduler, operations, meetings, project_meetings as pm

def schedules():
    rows=scheduler.audit()
    print(len(rows),'条任务均已核对，暂停',sum(not r['enabled'] for r in rows))
    return rows

def check_vaults():
    import paths as pmod
    entrances=read(runtime()/'managed/vaults.json')
    obs_cfg=pmod.obsidian_config_path()
    paths_reg=[x['path'] for x in read(obs_cfg)['vaults'].values()] if obs_cfg else None
    names={Path(k).name:ROOT/k for k in entrances}
    check(entrances==registry.entrances(a.COMPANY),'知识库映射异常')
    links=0
    for rel,home in entrances.items():
        folder=a.safe(ROOT/rel)
        check((paths_reg is None or paths_reg.count(str(folder))==1) and (folder/(home+'.md')).is_file(),'知识库缺失 '+rel)
        all_notes={x.relative_to(folder).with_suffix('').as_posix() for x in folder.rglob('*.md')}
        for note in sorted(all_notes):
            text=a.safe(folder/(note+'.md')).read_text()
            scan_text=re.sub(r'```[\s\S]*?```|`[^`\n]+`','',text)
            for part in re.findall(r'\[\[([^\]]+)\]\]',scan_text):
                target=part.split('|')[0].split('#')[0].removesuffix('.md')
                if not target:continue
                check(target in all_notes or any(x.endswith('/'+target) for x in all_notes),'失效笔记链接 '+note+' → '+target)
                links+=1
            for url in re.findall(r'\((obsidian://open\?[^)]+)\)',text):
                query=parse_qs(urlparse(url).query)
                target=names[query['vault'][0]]/(query['file'][0]+'.md')
                check(target.is_file(),'失效跨库链接 '+note)
                links+=1
    print(f'{len(entrances)} 个库已登记，主页可用，已核对',links,'处笔记与跨库链接。')

def verify(actor='',check_cards=True):
    bind=a.binding()
    ids=bind['ids']
    current,identities,sidebar=native.discover(a.COMPANY,actor)
    ref=read(runtime()/'managed/identities.json')
    folders=read(runtime()/'managed/sidebar.json')
    check(set(ref)==set(ids) and sidebar==folders,'团队或群聊登记不一致')
    native.stable(bind,current,ref,identities,folders,sidebar)
    native.check_tools(bind)
    import readiness
    readiness.audit(bind,ref)
    import routing, models
    import smart
    smart.validate()
    import governance
    governance.audit()
    import federation
    federation.audit()
    routing.audit(ref)
    models.verify_board()
    for p in a.PROJECTS.values():
        team=read(ROOT/p['data']/'.team.json')
        check(team==registry.team(p,ids),'项目资料绑定异常 '+p['name'])
        needed={'project-dispatch','hq-intake','project-meetings'}
        check(needed<=set(ref[p['lead']]['skills']),'缺少负责人技能 '+p['lead'])
    print(len(ids),'位 Bot 的身份、主聊天、技能、项目、MCP 和审批模式一致。')
    print(len(sidebar),'个文件夹与群聊、默认回复人和全体成员一致。')
    check_vaults()
    schedules()
    operations.verify_reports()
    groups=native.live_groups()
    native.check_sessions(a.COMPANY,ref,sidebar,groups)
    meetings.verify(bind,groups)
    pm.verify(bind,ref,sidebar,groups)
    import approvals
    if check_cards:
        approvals.verify(bind)
        import intake
        intake.verify()
    dashboard.sync(ids,verify=True)
    print('V5.1 核对通过，受管看板无手工覆盖。')

def main():
    parser=argparse.ArgumentParser(description='个人 AI 公司 V5.1')
    modes=parser.add_subparsers(dest='mode',required=True)
    for mode in ['verify','status']:modes.add_parser(mode)
    cmd=modes.add_parser('schedules',help='核验或预览、应用模板')
    mode=cmd.add_mutually_exclusive_group()
    mode.add_argument('--plan',action='store_true')
    mode.add_argument('--apply',action='store_true')
    cmd.add_argument('--allow-enable',action='store_true',help='仅CEO显式启用配置中指定的现有任务')
    cmd=modes.add_parser('inspect',help='只读核对一个项目的真实来源')
    cmd.add_argument('code',choices=list(a.PROJECTS))
    cmd=modes.add_parser('report',help='手工生成经营报告，默认只预览')
    cmd.add_argument('kind',choices=['daily','weekly','both'])
    cmd.add_argument('--write',action='store_true')
    cmd=modes.add_parser('job',help='只允许已启用计划对应的 Bot 本人执行')
    cmd.add_argument('name')
    cmd=modes.add_parser('selfcheck',help='本机核对主聊天回执，--send 才发起只读自检')
    cmd.add_argument('key')
    cmd.add_argument('--send',action='store_true')
    cmd.add_argument('--code',choices=['HQ',*a.PROJECTS])
    cmd=modes.add_parser('sync')
    cmd.add_argument('--watch',action='store_true')
    cmd=modes.add_parser('register',help='预览项目登记或团队扩充。默认只读')
    cmd.add_argument('file',type=Path)
    action=cmd.add_mutually_exclusive_group()
    action.add_argument('--prepare',action='store_true',help='初始化尚不存在的项目知识库及资料目录')
    action.add_argument('--apply',action='store_true',help='核对原生资源后登记、同步并验证')
    meetings.register(modes)
    pm.register(modes)
    import approvals
    approvals.register(modes)
    import intake
    intake.register(modes)
    import models
    models.register(modes)
    import automation
    automation.register(modes)
    import governance
    governance.register(modes)
    import strategy
    strategy.register(modes)
    import worktree_policy
    worktree_policy.register(modes)
    import breaker
    breaker.register(modes)
    rb=modes.add_parser('render-bots',help='从模板统一渲染精简版 Bot SOUL.md (<=2KB)')
    rb.add_argument('--apply',action='store_true')
    modes.add_parser('kb-sync',help='零 Token 增量刷新 Obsidian 受管看板')
    args=parser.parse_args()
    if args.mode=='render-bots':
        import obsidian_sync
        print(json.dumps(obsidian_sync.render_bot_souls(apply=args.apply),ensure_ascii=False,indent=2))
        return
    if args.mode=='kb-sync':
        import obsidian_sync
        print(json.dumps(obsidian_sync.sync_zero_token(),ensure_ascii=False,indent=2))
        return
    if args.mode in ('ticket','task'):return breaker.command(args)
    if args.mode=='worktrees':return worktree_policy.command(args)
    if args.mode=='goal':return strategy.command(args)
    if args.mode=='ops':return governance.command(args)
    if args.mode=='auto':return automation.command(args)
    if args.mode=='models':return models.command(args)
    if args.mode=='intake':return intake.command(args)
    if args.mode=='approvals':return approvals.command(args)
    if args.mode=='project-meeting':return pm.project(args)
    if args.mode=='cooperation':return pm.company(args)
    if args.mode=='meeting':return meetings.command(args)
    if args.mode=='register':
        import onboard
        return onboard.register(args,verify)
    ids=a.binding()['ids']
    if args.mode=='selfcheck':
        import readiness
        team=([a.COMPANY['commander']] if args.code=='HQ' else a.TEAMS[args.code]) if args.code else a.NAMES
        check(args.key.startswith('CHECK-'),'自检编号必须使用 CHECK- 前缀')
        if args.send:verify()
        check(readiness.test(team,args.key,issue=args.send,seconds=45),'自检未齐，请核对原回执后继续')
    elif args.mode=='verify':verify()
    elif args.mode=='schedules':scheduler.display(args)
    elif args.mode=='inspect':operations.inspect(args.code,ids)
    elif args.mode=='job':operations.job(args.name)
    elif args.mode=='report':
        kinds=list(operations.KINDS) if args.kind=='both' else [args.kind]
        if args.write:operations.publish(ids,kinds)
        else:
            snapshot=dashboard.snapshot(ids)
            for kind in kinds:print(operations.report(snapshot,kind)[1])
    elif args.mode=='status':
        a.roster(ids,'')
        for p in a.PROJECTS.values():print(p['name'],p['lead'],len(p['members']),'人')
        print('跨项目',json.dumps(list(cross.rows(cross.collect(ids),ids)),ensure_ascii=False))
    elif args.mode=='sync':
        with a.lock(runtime()/'sync.lock'):
            while True:
                a.binding()
                dashboard.sync(ids)
                if not args.watch:break
                time.sleep(600)
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:sys.exit('已停止。')
    except Exception as error:sys.exit('未通过，请核对。'+str(error))

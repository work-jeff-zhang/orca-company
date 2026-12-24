"""De-versioned unified CLI entry point for Personal AI Company (Orca Best-Practice Reference)."""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEGACY_DIR = ROOT / 'orca-v4'
if str(LEGACY_DIR) not in sys.path:
    sys.path.insert(0, str(LEGACY_DIR))

OSS_PATTERNS = [
    ('abs_user_path', re.compile(r'/Users/[A-Za-z0-9._-]+/')),  # oss-check-ignore
    ('external_volume', re.compile(r'/Volumes/Workspace')),  # oss-check-ignore
    ('private_repo', re.compile(r'\b(?:ooctoo|stardream-link)/[a-z0-9_-]+\b', re.I)),  # oss-check-ignore
    ('secret_token', re.compile(r'(?:sk-|gh[pousr]_|github_pat_|AIza)[A-Za-z0-9_-]{12,}')),  # oss-check-ignore
    ('email_addr', re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')),  # oss-check-ignore
]
OSS_SCAN_ROOTS = ('README.md', 'LICENSE', 'engine', 'templates', 'docs', 'orca-v4', 'plugins/company-monitor/src', 'plugins/company-monitor/panel', 'plugins/company-monitor/orca-plugin.json')


def run_oss_check(root=ROOT):
    import subprocess
    findings = []
    tracked = None
    if (root / '.git').exists():
        proc = subprocess.run(['git', 'ls-files'], cwd=root, text=True, capture_output=True)
        if proc.returncode == 0:
            tracked = [root / line for line in proc.stdout.splitlines() if line.strip()]
    if tracked is not None:
        files = tracked
        roots = ['git:ls-files']
    else:
        files = []
        roots = list(OSS_SCAN_ROOTS)
        for rel in OSS_SCAN_ROOTS:
            target = root / rel
            files.extend([target] if target.is_file() else (sorted(target.rglob('*')) if target.is_dir() else []))
    for f in files:
        if not f.is_file() or '__pycache__' in f.parts or f.suffix in ('.pyc', '.png', '.jpg'):
            continue
        try:
            text = f.read_text(encoding='utf-8')
        except Exception:
            continue
        for idx, line in enumerate(text.splitlines(), 1):
            if 'oss-check-ignore' in line or 'example.com' in line or 'your-org/' in line:
                continue
            for kind, rx in OSS_PATTERNS:
                if rx.search(line):
                    findings.append({'file': str(f.relative_to(root)), 'line': idx, 'kind': kind, 'sample': line.strip()[:120]})
    return {'ok': len(findings) == 0, 'scanned_roots': roots, 'files_scanned': len(files), 'findings': findings}


def run_init(target_dir):
    dest = Path(target_dir).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    tmpl = ROOT / 'templates' / 'company.example.json'
    (dest / 'company.json').write_text(tmpl.read_text(encoding='utf-8'), encoding='utf-8')
    for sub in (
        'ai-hq/00-公司管理中心',
        'ai-hq/01-公司战略',
        'ai-hq/10-会议管理',
        'vaults/Alpha/05-材料与证据',
        'vaults/Alpha/06-复盘',
        'vaults/Beta/05-材料与证据',
        'vaults/Beta/06-复盘',
        '.state/managed',
    ):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    (dest / 'ai-hq/00-公司管理中心/CEO经营总看板.md').write_text('# CEO 经营总看板\n\n<!-- MANAGED:START -->\n尚未同步\n<!-- MANAGED:END -->\n', encoding='utf-8')
    return {'ok': True, 'workspace': str(dest), 'config': str(dest / 'company.json')}


def run_lightweight_verify():
    """SSOT lightweight verify: checks structural config & vaults without failing on Orca UI model/schedule toggles."""
    import api as a
    import smart
    import v4
    smart.validate()
    v4.check_vaults()
    print(f'轻量校验通过：{len(a.PROJECTS)} 个项目，{len(a.NAMES)} 位在册 Bot（运行态模型/计划开关以 Orca 原生为准）。')


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == 'daemon':
        import daemon
        return daemon.serve()
    if len(sys.argv) >= 2 and sys.argv[1] == 'oss-check':
        res = run_oss_check()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if not res['ok']:
            sys.exit(1)
        return
    if len(sys.argv) >= 2 and sys.argv[1] == 'init':
        p = argparse.ArgumentParser(prog='cli.py init')
        p.add_argument('target', help='目标工作区目录')
        args = p.parse_args(sys.argv[2:])
        print(json.dumps(run_init(args.target), ensure_ascii=False, indent=2))
        return
    if len(sys.argv) >= 2 and sys.argv[1] == 'verify' and '--strict' not in sys.argv[2:]:
        return run_lightweight_verify()
    if len(sys.argv) >= 2 and sys.argv[1] == 'verify' and '--strict' in sys.argv[2:]:
        sys.argv = [sys.argv[0], 'verify']
    import v4
    return v4.main()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('已停止。')
    except Exception as err:
        sys.exit('未通过，请核对。' + str(err))

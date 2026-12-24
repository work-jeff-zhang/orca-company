"""Cross-platform path resolution with zero hardcoded user paths or external volume assumptions."""
import os
import sys
import tempfile
from pathlib import Path


def scratch_dir():
    env = os.environ.get('COMPANY_SCRATCH_DIR')
    if env:
        p = Path(env).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.gettempdir())


def code_root():
    env = os.environ.get('COMPANY_CODE_ROOT')
    if env:
        return Path(env).expanduser()
    return Path.home() / 'code'


def backup_root():
    env = os.environ.get('COMPANY_BACKUP_DIR')
    if env:
        return Path(env).expanduser()
    return scratch_dir() / 'orca-company-backups'


def is_obsidian_headless():
    return os.environ.get('OBSIDIAN_HEADLESS', '').strip().lower() in ('1', 'true', 'yes')


def obsidian_config_path():
    if is_obsidian_headless():
        return None
    home = Path.home()
    if sys.platform == 'darwin':
        p = home / 'Library' / 'Application Support' / 'obsidian' / 'obsidian.json'
    elif sys.platform == 'win32':
        appdata = Path(os.environ.get('APPDATA', home / 'AppData' / 'Roaming'))
        p = appdata / 'obsidian' / 'obsidian.json'
    else:
        xdg = Path(os.environ.get('XDG_CONFIG_HOME', home / '.config'))
        p = xdg / 'obsidian' / 'obsidian.json'
    return p if p.is_file() else None

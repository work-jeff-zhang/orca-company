from pathlib import Path
import sys,runpy,os
sys.dont_write_bytecode=True
base=Path(__file__).resolve().parents[4]/'orca-v4'
os.chdir(Path(__file__).resolve().parents[2])
sys.path.insert(0,str(base))
runpy.run_path(str(base/'ticket.py'),run_name='__main__')

"""Fixed child-side handshake for a reviewed DEV evidence probe.

A probe must reach the declared observation window before calling arrive(),
then wait for the matching acknowledgement before advancing. After its last
phase it must call before_cleanup() while the environment still exists.
"""
import json
import os
import re
import sys

MAX_FRAME=4096
NAME=r'[A-Za-z0-9_-]{1,40}'

def frame(kind,batch,artifact,case,phase,seq):
    return (json.dumps(dict(kind=kind,batch=batch,artifact_sha256=artifact,case=case,
                            phase=phase,seq=seq),ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n').encode()

class Barrier:
    def __init__(self):
        self.batch=os.environ['ORCA_DEV_EVIDENCE_BATCH']
        self.case=os.environ['ORCA_DEV_EVIDENCE_CASE']
        self.artifact=os.environ['ORCA_DEV_EVIDENCE_ARTIFACT']
        ready=int(os.environ['ORCA_DEV_EVIDENCE_READY_FD'])
        ack=int(os.environ['ORCA_DEV_EVIDENCE_ACK_FD'])
        if not (re.fullmatch('[a-f0-9]{32}',self.batch) and re.fullmatch(NAME,self.case)
                and re.fullmatch('[a-f0-9]{64}',self.artifact) and ready>2 and ack>2 and ready!=ack):
            raise ValueError('invalid managed observation channel')
        self.ready=os.fdopen(ready,'wb',buffering=0)
        try:self.ack=os.fdopen(ack,'rb')
        except BaseException:
            self.ready.close()
            raise
        self.seq=0
        self.cleaned=False

    def _wait(self,phase,cleanup):
        if self.cleaned or not re.fullmatch(NAME,phase):
            raise ValueError('invalid or repeated observation phase')
        sys.stdout.flush()
        sys.stderr.flush()
        self.seq+=1
        ready=frame('cleanup_ready' if cleanup else 'ready',self.batch,self.artifact,self.case,phase,self.seq)
        ack=frame('cleanup_continue' if cleanup else 'continue',self.batch,self.artifact,self.case,phase,self.seq)
        if self.ready.write(ready)!=len(ready):
            raise RuntimeError('incomplete ready frame')
        if self.ack.readline(MAX_FRAME+1)!=ack:
            raise RuntimeError('missing or mismatched managed acknowledgement')

    def arrive(self,phase):
        if phase in ('before','after','cleanup'):
            raise ValueError('reserved observation phase')
        self._wait(phase,False)

    def before_cleanup(self):
        self._wait('cleanup',True)
        self.cleaned=True

    def __enter__(self):
        return self

    def __exit__(self,exc_type,exc,tb):
        try:self.ready.close()
        finally:self.ack.close()

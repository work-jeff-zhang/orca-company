"""Bound, non-authorizing DEV evidence collection. No project adapter is installed.

Only adapters shipped in managed code may construct a Definition. The CLI never
accepts a command, file path, test outcome or previously collected raw bytes.
The returned diagnostic is not an acceptance receipt.
"""
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
import errno
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Protocol

import dev_evidence_barrier as barriers

import paths as _paths
SCRATCH = _paths.scratch_dir()
MAX_INPUT = 65536
MAX_OUTPUT = 64 * 1024 * 1024

# These pure helpers deliberately retain the managed API's canonical encoding,
# duplicate-key rejection and link checks without loading company/identity data.
def check(condition, message):
    if not condition:
        raise ValueError(message)

def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def _digest(value):
    if not isinstance(value, bytes):
        value = _dump(value).encode()
    return hashlib.sha256(value).hexdigest()

def _parse(raw):
    def pairs(items):
        obj = {}
        for key, value in items:
            check(key not in obj, 'JSON 字段重复 ' + key)
            obj[key] = value
        return obj
    return json.loads(raw, object_pairs_hook=pairs)

def _safe(path):
    path = Path(path).expanduser()
    check(path.is_absolute() and '..' not in path.parts, '请用绝对路径或 ~/ 路径')
    for candidate in [path, *path.parents]:
        check(not candidate.is_symlink() and not getattr(candidate, 'is_junction', lambda: False)(),
              '目录或文件为链接 ' + str(candidate))
    return path

@dataclass(frozen=True)
class FilePin:
    path: Path
    sha256: str
    identity: tuple[int, int, int, int, int]

def pin_file(path: Path) -> FilePin:
    """Only reviewed adapters call this on their explicitly fixed paths."""
    path = _safe(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        check(stat.S_ISREG(before.st_mode), '固定身份必须为普通文件')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        after = os.fstat(stream.fileno())
    current = path.stat()
    def identity(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
    check(identity(before) == identity(after) == identity(current), '核验期间文件身份变化')
    return FilePin(path, digest, identity(after))

@dataclass(frozen=True)
class Phase:
    name: str
    expected: dict
    source: dict

@dataclass(frozen=True)
class StageObservation:
    values: dict
    source: dict
    wall_ns: int
    monotonic_ns: int

@dataclass(frozen=True)
class Case:
    name: str
    argv: tuple[str, ...]
    stdin: bytes
    exit_code: int
    before: dict
    after: dict
    output: dict
    pre_cleanup_output: dict
    timeout: int = 120
    output_limit: int = 8 * 1024 * 1024
    phases: tuple[Phase, ...] = ()
    cleanup: Phase | None = None

@dataclass(frozen=True)
class Definition:
    name: str
    executable: FilePin
    artifact: FilePin
    dependencies: tuple[FilePin, ...]
    build: dict
    environment: dict
    cases: tuple[Case, ...]

@dataclass(frozen=True)
class Decoded:
    values: dict
    stdout_consumed: int
    stderr_consumed: int

@dataclass(frozen=True, repr=False)
class CapturedCase:
    name: str
    exit_code: int
    stdout: bytes
    stderr: bytes
    observations: bytes

@dataclass(frozen=True, repr=False)
class Collection:
    # Raw records remain accessible to the trusted caller in this invocation
    # only. The diagnostic projection cannot act as a verification credential.
    nonce: str
    binding: dict
    definition: str
    cases: tuple[CapturedCase, ...]

    def diagnostic(self):
        return dict(kind='DEV_EVIDENCE_DIAGNOSTIC_V1',acceptance=False,collection=self.nonce,
                    binding=self.binding,definition=self.definition,cases=[
                        dict(case=c.name,exit_code=c.exit_code,stdout_bytes=len(c.stdout),stdout_sha256=_digest(c.stdout),
                             stderr_bytes=len(c.stderr),stderr_sha256=_digest(c.stderr),observation_sha256=_digest(c.observations),
                             stages=[dict(phase=x['phase'],seq=x['seq'],kind=x['kind']) for x in _parse(c.observations.decode())['stages']])
                        for c in self.cases])

class ObservationSession(Protocol):
    """The trusted session observes live targets independently of the probe.

    decode_before_cleanup consumes both complete live snapshots before ACK.
    decode independently verifies both complete final streams after exit.
    """
    def observe(self, case: Case, phase: str) -> dict | StageObservation: ...
    def decode_before_cleanup(self, case: Case, stdout: bytes, stderr: bytes) -> Decoded: ...
    def decode(self, case: Case, stdout: bytes, stderr: bytes) -> Decoded: ...

class Adapter(Protocol):
    def define(self, binding: dict) -> Definition: ...
    def session(self, definition: Definition, scratch: Path, nonce: str) -> AbstractContextManager[ObservationSession]:
        # Own independent fallback resource reclamation on entry failure,
        # exceptional exit and normal exit; bound all native operations.
        # The collector only owns the child process group and its channels.
        ...

# Reviewed, source-defined project adapters only. No configuration, dynamic
# module import, caller-provided executable or production fallback is supported.
_ADAPTERS: dict[str, Adapter] = {}

def _pins(definition, adapter_pin):
    return (adapter_pin, pin_file(Path(__file__).resolve()), pin_file(Path(barriers.__file__).resolve()),
            definition.executable, definition.artifact, *definition.dependencies)

def _pin_data(pin):
    return dict(path=str(pin.path), sha256=pin.sha256, identity=list(pin.identity))

def _fixed_definition(definition, adapter_pin):
    def case_data(case):
        return dict(name=case.name, argv_sha=_digest(list(case.argv)), stdin_sha=_digest(case.stdin),
                    exit_code=case.exit_code, before=case.before, after=case.after, output=case.output,
                    pre_cleanup_output=case.pre_cleanup_output,
                    timeout=case.timeout, output_limit=case.output_limit,
                    phases=[dict(name=p.name,expected=p.expected,source=p.source) for p in case.phases],
                    cleanup=dict(name=case.cleanup.name,expected=case.cleanup.expected,source=case.cleanup.source))
    check(isinstance(definition, Definition) and definition.name and definition.dependencies
          and isinstance(definition.build, dict) and definition.build
          and isinstance(definition.environment, dict) and definition.environment, '适配器的探针、依赖、构建或环境定义不完整')
    check(isinstance(definition.cases, tuple) and len(definition.cases)>=2
          and definition.cases[0].name=='BASE'
          and len({case.name for case in definition.cases})==len(definition.cases), '须固定完整基线与独立分项')
    def facts(v):
        return (isinstance(v,dict) and v.get('artifact_sha256')==definition.artifact.sha256
                and bool(set(v)-{'artifact_sha256','pass','passed','ok','result','status','verdict','success'}))
    for case in definition.cases:
        check(isinstance(case, Case) and re.fullmatch(barriers.NAME,case.name)
              and isinstance(case.argv,tuple) and all(isinstance(v,str) and '\x00' not in v for v in case.argv)
              and isinstance(case.stdin,bytes) and len(case.stdin)<=MAX_INPUT and type(case.exit_code)==int
              and all(facts(v) for v in (case.before,case.after,case.pre_cleanup_output,case.output))
              and (definition.executable.path==definition.artifact.path
                   or case.argv.count(str(definition.artifact.path))==1)
              and type(case.timeout)==int and case.timeout>0 and type(case.output_limit)==int
              and 0<case.output_limit<=MAX_OUTPUT, '分项执行、固定产物和实际预期定义不完整')
        check(isinstance(case.phases,tuple) and (case.name=='BASE' or case.phases)
              and isinstance(case.cleanup,Phase) and case.cleanup.name=='cleanup'
              and all(isinstance(p,Phase) and re.fullmatch(barriers.NAME,p.name)
                      and p.name not in ('before','after','cleanup') for p in case.phases)
              and len({p.name for p in case.phases})==len(case.phases)
              and all(facts(p.expected) and isinstance(p.source,dict) and p.source for p in (*case.phases,case.cleanup)),
              '须固定完整案中阶段、独立来源及清理前观察；退出后观察不能替代')
    pins=_pins(definition,adapter_pin)
    check(all(pin_file(pin.path)==pin for pin in pins),'固定探针、产物或依赖身份已变化')
    private=dict(name=definition.name,pins=[_pin_data(pin) for pin in pins],
                 build=definition.build,environment=definition.environment,cases=[case_data(c) for c in definition.cases])
    return dict(name=definition.name,definition_sha256=_digest(private),adapter_sha256=adapter_pin.sha256,
               executable_sha256=definition.executable.sha256,artifact_sha256=definition.artifact.sha256,
               dependency_sha256=[p.sha256 for p in definition.dependencies],build_sha256=_digest(definition.build),
               build=definition.build,environment_sha256=_digest(definition.environment),environment=definition.environment,
               cases=[case_data(c) for c in definition.cases])

def _clock():
    return dict(wall_ns=time.time_ns(),monotonic_ns=time.monotonic_ns())

def _bounded(deadline, operation):
    # The CLI runs in the main thread. Adapter I/O must also use its own
    # bounded native queries; Python cannot interrupt every blocking C call.
    remaining=deadline-time.monotonic()
    check(remaining>0,'独立观察超时')
    check(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0),'存在其他活动定时器，无法安全观察')
    old=signal.getsignal(signal.SIGALRM)
    def timeout(*_):
        raise ValueError('独立观察或清理超时')
    signal.signal(signal.SIGALRM,timeout)
    try:
        signal.setitimer(signal.ITIMER_REAL,remaining)
        result=operation()
        check(time.monotonic()<deadline,'独立观察或清理超时')
        return result
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,old)

def _describe_error(error):
    return str(error) or type(error).__name__

class RecoveryFailure(ValueError):
    def __init__(self, original, *failures):
        self.original = original
        self.failures = failures
        super().__init__('原失败：'+_describe_error(original)+'；回收失败：'+' / '.join(map(_describe_error, failures)))

@dataclass(frozen=True)
class SignalResult:
    signal: int
    status: str
    error: BaseException | None = None
    ownership: str | None = None

    @property
    def errno(self):
        return getattr(self.error, 'errno', None)

    def summary(self):
        return dict(signal=self.signal,status=self.status,errno=self.errno,
                    attempted=self.status in ('returned','absent','failed'),ownership=self.ownership,
                    error=_describe_error(self.error) if self.error is not None else None)

def _group_signal(group, sig, ownership=None):
    try:
        os.killpg(group, sig)
    except BaseException as error:
        return SignalResult(int(sig), 'absent' if isinstance(error, ProcessLookupError) and error.errno==errno.ESRCH else 'failed', error, ownership)
    return SignalResult(int(sig), 'returned', ownership=ownership)

def _terminate_group(proc):
    # A reaped PID cannot establish ownership of a remaining/reused PGID.
    # While the direct child is unreaped, verify the new session before KILL.
    if proc.returncode is not None:
        return SignalResult(int(signal.SIGKILL), 'skipped_reaped')
    try:
        check(os.getpgid(proc.pid)==os.getsid(proc.pid)==proc.pid, '专有子进程组身份不符')
        ownership='live_group_identity'
    except ProcessLookupError as error:
        # On macOS a zombie can be invisible to getpgid/getsid before wait.
        # A non-consuming waitid proves this is still our unreaped child, so
        # its original start_new_session PGID cannot have been recycled.
        try:
            if error.errno!=errno.ESRCH:raise error
            info=os.waitid(os.P_PID,proc.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
            check(info is not None and info.si_pid==proc.pid,'缺直接子进程未收割证明')
            ownership='unreaped_exit_verified'
        except BaseException as uncertainty:
            return SignalResult(int(signal.SIGKILL), 'identity_unconfirmed', uncertainty)
    except BaseException as error:
        return SignalResult(int(signal.SIGKILL), 'identity_unconfirmed', error)
    return _group_signal(proc.pid, signal.SIGKILL, ownership)

@dataclass
class ProcessRecovery:
    kill: SignalResult
    wait_code: int | None
    wait_error: BaseException | None
    group: SignalResult
    fds_closed: bool
    close_error: BaseException | None
    normal_probe: SignalResult | None
    session: str = 'unconfirmed'

    @property
    def confirmed(self):
        return (self.wait_code is not None and self.wait_error is None and self.group.status=='absent'
                and self.fds_closed and self.close_error is None and self.session=='completed')

    def summary(self):
        return dict(kill=self.kill.summary(),wait_code=self.wait_code,
                    wait_error=(dict(type=type(self.wait_error).__name__,message='子进程清理未确认',timeout=self.wait_error.timeout)
                                if isinstance(self.wait_error,subprocess.TimeoutExpired) else
                                dict(type=type(self.wait_error).__name__,message=_describe_error(self.wait_error))
                                if self.wait_error is not None else None),
                    group=self.group.summary(),fds_closed=self.fds_closed,
                    close_error=_describe_error(self.close_error) if self.close_error is not None else None,
                    normal_probe=self.normal_probe.summary() if self.normal_probe is not None else None,
                    session=self.session,confirmed=self.confirmed)

class CaptureFailure(ValueError):
    def __init__(self, original, recovery):
        self.original = original
        self.recovery = recovery
        super().__init__(_describe_error(original))

    def __str__(self):
        # Keep the first failure visible in ticket.py, plus actual signal and
        # independent recovery outcomes. A denied KILL never becomes success.
        return '原失败：'+_describe_error(self.original)+'；回收：'+_dump(self.recovery.summary())

@contextmanager
def _session(adapter,definition,directory,nonce):
    duration=max(case.timeout for case in definition.cases)
    manager=adapter.session(definition,directory,nonce)
    session=_bounded(time.monotonic()+duration,manager.__enter__)
    try:
        yield session
    except BaseException:
        # An adapter cannot suppress a failed observation or partial run.
        exc=sys.exc_info()
        try:_bounded(time.monotonic()+duration,lambda:manager.__exit__(*exc))
        except BaseException as recovery:
            if isinstance(exc[1],CaptureFailure):exc[1].recovery.session='failed'
            raise RecoveryFailure(exc[1],recovery) from recovery
        if isinstance(exc[1],CaptureFailure):exc[1].recovery.session='completed'
        raise
    else:
        _bounded(time.monotonic()+duration,lambda:manager.__exit__(None,None,None))

def _capture(definition, case, scratch, nonce, observe_stage):
    """Collect all data streams and independently verify every child barrier."""
    with ExitStack() as resources:
        def pipe():
            reader,writer=os.pipe()
            try:
                stream=os.fdopen(reader,'rb',buffering=0)
            except BaseException:
                os.close(reader);os.close(writer)
                raise
            resources.enter_context(stream)
            try:
                return stream,resources.enter_context(os.fdopen(writer,'wb',buffering=0))
            except BaseException:
                os.close(writer)
                raise
        ready_reader,ready_writer=pipe()
        ack_reader,ack_writer=pipe()
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C','TMPDIR':str(scratch),
             'ORCA_DEV_EVIDENCE_READY_FD':str(ready_writer.fileno()),'ORCA_DEV_EVIDENCE_ACK_FD':str(ack_reader.fileno()),
             'ORCA_DEV_EVIDENCE_BATCH':nonce,'ORCA_DEV_EVIDENCE_CASE':case.name,
             'ORCA_DEV_EVIDENCE_ARTIFACT':definition.artifact.sha256}
        proc=subprocess.Popen([str(definition.executable.path),*case.argv],cwd=scratch,env=env,
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              pass_fds=(ready_writer.fileno(),ack_reader.fileno()),start_new_session=True)
        normal_probe=None
        try:
            # Close remaining streams even when group termination or wait fails.
            for stream in (proc.stdin,proc.stdout,proc.stderr):
                resources.callback(stream.close)
            ready_writer.close();ack_reader.close()
            data=memoryview(case.stdin)
            output={proc.stdout:bytearray(),proc.stderr:bytearray()}
            deadline=time.monotonic()+case.timeout
            stages=(*case.phases,case.cleanup)
            observed=[]
            control=bytearray()
            cleanup_snapshot=None
            with selectors.DefaultSelector() as sel:
                for stream in output:
                    os.set_blocking(stream.fileno(),False);sel.register(stream,selectors.EVENT_READ)
                os.set_blocking(ready_reader.fileno(),False);sel.register(ready_reader,selectors.EVENT_READ)
                os.set_blocking(ack_writer.fileno(),False)
                if data:
                    os.set_blocking(proc.stdin.fileno(),False);sel.register(proc.stdin,selectors.EVENT_WRITE)
                else:proc.stdin.close()
                def read_output(stream):
                    if stream.closed:return False
                    try:chunk=os.read(stream.fileno(),65536)
                    except BlockingIOError:return False
                    if not chunk:
                        sel.unregister(stream);stream.close()
                        return False
                    output[stream].extend(chunk)
                    check(sum(map(len,output.values()))<=case.output_limit,'原始输出超过定义上限，拒绝部分证据')
                    return True
                while sel.get_map():
                    remaining=deadline-time.monotonic()
                    check(remaining>0,'采集超时，原始结果未完整')
                    events=sel.select(remaining)
                    check(events,'采集超时，原始结果未完整')
                    for key,mask in events:
                        stream=key.fileobj
                        if mask==selectors.EVENT_WRITE:
                            try:written=os.write(stream.fileno(),data[:32768])
                            except BlockingIOError:continue
                            except BrokenPipeError:raise ValueError('固定输入未完整送达')
                            data=data[written:]
                            if not data:
                                sel.unregister(stream);stream.close()
                        elif stream==ready_reader:
                            try:chunk=os.read(ready_reader.fileno(),barriers.MAX_FRAME+1)
                            except BlockingIOError:continue
                            if not chunk:
                                check(not control and len(observed)==len(stages),'子程序早退或缺少案中/清理前屏障')
                                sel.unregister(ready_reader);continue
                            control.extend(chunk)
                            check(len(control)<=barriers.MAX_FRAME,'屏障帧超限')
                            if b'\n' not in control:continue
                            check(control.count(b'\n')==1 and control.endswith(b'\n'),'重复、提前或附加屏障帧')
                            check(len(observed)<len(stages),'超出固定屏障次序')
                            phase=stages[len(observed)];seq=len(observed)+1
                            cleanup=phase is case.cleanup
                            expected=barriers.frame('cleanup_ready' if cleanup else 'ready',nonce,definition.artifact.sha256,case.name,phase.name,seq)
                            check(bytes(control)==expected,'屏障批次、产物、分项、阶段或次序不符')
                            check(not data,'固定输入未完整送达即收到屏障')
                            received=_clock()
                            check(proc.poll() is None,'子程序未等待独立观察')
                            snapshot=None
                            if cleanup:
                                # The fixed probe flushes both streams before READY
                                # and must wait without producing further evidence.
                                for raw in output:
                                    while read_output(raw):
                                        check(time.monotonic()<deadline,'清理前读取超时')
                                snapshot=tuple(bytes(raw) for raw in output.values())
                            start=_clock()
                            sample=observe_stage(phase,deadline,snapshot)
                            finish=_clock()
                            check(isinstance(sample,StageObservation) and _same(sample.values,phase.expected)
                                  and _same(sample.source,phase.source)
                                  and type(sample.wall_ns)==int and sample.wall_ns>0
                                  and type(sample.monotonic_ns)==int and start['monotonic_ns']<=sample.monotonic_ns<=finish['monotonic_ns'],
                                  '独立案中观察、来源或时钟不符 '+case.name+'/'+phase.name)
                            check(time.monotonic()<deadline and proc.poll() is None,'屏障等待已失效')
                            try:pending=os.read(ready_reader.fileno(),barriers.MAX_FRAME+1)
                            except BlockingIOError:pending=None
                            check(pending is None,'子程序提前推进屏障或关闭观察通道')
                            if cleanup:
                                for raw in output:
                                    check(not read_output(raw),'清理确认前出现未核验追加输出')
                            check(time.monotonic()<deadline and proc.poll() is None,'屏障等待已失效')
                            ack=barriers.frame('cleanup_continue' if cleanup else 'continue',nonce,definition.artifact.sha256,case.name,phase.name,seq)
                            try:written=os.write(ack_writer.fileno(),ack)
                            except (BlockingIOError,BrokenPipeError):raise ValueError('屏障确认未完整送达')
                            check(written==len(ack),'屏障确认未完整送达')
                            observed.append(dict(case=case.name,batch=nonce,artifact_sha256=definition.artifact.sha256,
                                                 phase=phase.name,seq=seq,kind='cleanup' if cleanup else 'phase',
                                                 ready_sha256=_digest(expected),ack_sha256=_digest(ack),received=received,start=start,finish=finish,
                                                 acknowledged=_clock(),source=sample.source,observed=sample.values,
                                                 sample_wall_ns=sample.wall_ns,sample_monotonic_ns=sample.monotonic_ns))
                            if snapshot is not None:
                                cleanup_snapshot=snapshot
                                observed[-1]['pre_cleanup_output']={
                                    'stdout_bytes':len(snapshot[0]),'stdout_sha256':_digest(snapshot[0]),
                                    'stderr_bytes':len(snapshot[1]),'stderr_sha256':_digest(snapshot[1])}
                            control.clear()
                        else:
                            read_output(stream)
            remaining=deadline-time.monotonic()
            check(remaining>0,'采集超时，进程未结算')
            try:code=proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:raise ValueError('采集超时，进程未结算')
            check(len(observed)==len(stages),'缺完整案中/清理前观察')
            normal_probe=_group_signal(proc.pid,0)
            if normal_probe.status=='failed':raise normal_probe.error
            check(normal_probe.status=='absent','子程序退出后仍有未回收进程组成员')
            stdout,stderr=bytes(output[proc.stdout]),bytes(output[proc.stderr])
            check(cleanup_snapshot is not None and stdout.startswith(cleanup_snapshot[0])
                  and stderr.startswith(cleanup_snapshot[1]),'最终双流未保留完整清理前前缀')
            return code,stdout,stderr,observed
        except BaseException as original:
            # No further ACK. Terminate only the verified unreaped child group,
            # then bounded wait and independent group observation, before closing
            # remaining streams. ESRCH after wait does not prove KILL delivery.
            kill=_terminate_group(proc)
            wait_code=None
            wait_error=None
            try:wait_code=proc.wait(timeout=5)
            except BaseException as error:
                wait_error=error
            group=_group_signal(proc.pid,0)
            close_error=None
            try:resources.close()
            except BaseException as error:close_error=error
            closed=all(stream.closed for stream in (proc.stdin,proc.stdout,proc.stderr,ready_reader,ready_writer,ack_reader,ack_writer))
            recovery=ProcessRecovery(kill,wait_code,wait_error,group,closed,close_error,normal_probe)
            raise CaptureFailure(original,recovery) from original


def _same(actual,expected):
    return _dump(actual)==_dump(expected)

def _collect(adapter,definition,adapter_pin,plan,recheck):
    """Everything stays in this invocation; no portable success credential."""
    check(SCRATCH.parent.is_mount() and SCRATCH.is_dir(),'外置工作卷不可用')
    nonce=secrets.token_hex(16)
    captures=[]
    total=0
    def current():
        recheck()
        check(_fixed_definition(definition,adapter_pin)==plan['definition'],'预期、输入或固定定义发生变化')
    current()
    with tempfile.TemporaryDirectory(dir=SCRATCH,prefix='orca-dev-evidence-') as work:
        directory=Path(work)
        with _session(adapter,definition,directory,nonce) as session:
            check(callable(getattr(session,'decode_before_cleanup',None)) and callable(getattr(session,'decode',None)),
                  '适配器须显式提供清理前与最终两段解码器')
            for case in definition.cases:
                current()
                before=_bounded(time.monotonic()+case.timeout,lambda:session.observe(case,'before'))
                check(_same(before,case.before),'独立前置观察不符 '+case.name)
                current()
                def decode(decoder,expected,stdout,stderr,label):
                    decoded=decoder(case,stdout,stderr)
                    check(isinstance(decoded,Decoded) and type(decoded.stdout_consumed)==int and type(decoded.stderr_consumed)==int
                          and decoded.stdout_consumed==len(stdout) and decoded.stderr_consumed==len(stderr),label+'原始输出未完整验证 '+case.name)
                    check(_same(decoded.values,expected),label+'实际原始观测与固定预期不符 '+case.name)
                    return decoded
                pre_decoded=None
                def observe_stage(phase,deadline,snapshot):
                    def take():
                        nonlocal pre_decoded
                        current()
                        if snapshot is not None:
                            pre_decoded=_parse(_dump(decode(session.decode_before_cleanup,case.pre_cleanup_output,*snapshot,'清理前').values))
                        sample=session.observe(case,phase.name)
                        current()
                        return sample
                    return _bounded(deadline,take)
                code,stdout,stderr,stages=_capture(definition,case,directory,nonce,observe_stage)
                current()
                check(code==case.exit_code,'实际退出码不符 '+case.name)
                after=_bounded(time.monotonic()+case.timeout,lambda:session.observe(case,'after'))
                check(_same(after,case.after),'独立后置观察不符 '+case.name)
                decoded=_bounded(time.monotonic()+case.timeout,lambda:decode(session.decode,case.output,stdout,stderr,'最终'))
                current()
                total+=len(stdout)+len(stderr)
                check(total<=MAX_OUTPUT,'整批原始证据超过内存上限，拒绝部分结果')
                captures.append(CapturedCase(case.name,code,stdout,stderr,_dump(dict(before=before,stages=stages,after=after,pre_cleanup_decoded=pre_decoded,decoded=decoded.values)).encode()))
        current()
    return Collection(nonce,dict(plan['binding']),plan['definition']['definition_sha256'],tuple(captures))

def _binding(b,master,child,state):
    import api as a
    import approvals, automation as au, federation as fed, governance as gov
    approvals.actor(b.LEAD,b.BIND)
    key,root,s=fed.project_scope(b.PROJECT,master)
    m=au.full(master);c=au.full(child)
    check(m['description']==master['description'] and m['status'] in a.OPEN and not a.owner_wait(m)
          and c['status']=='done' and not a.owner_wait(c),'原单状态或范围变化')
    check(b.flow(m)==state and state['plan']==['DEV','QA'] and not state['accepted'].get('DEV')
          and c.get('lastEventId') and c['title'].startswith('['+master['key']+'/'+fed.current(state,'DEV')+']'),'须为当前未验收的原DEV交付')
    delivery=gov.delivery(c);commit=fed.commit_id(delivery)
    fed.receipt_text(delivery,s,{b.PID:commit},c)
    _,bind=au.context(b.PROJECT,m,c,'DEV')
    work=next((e for e in reversed(au.history()) if e.get('purpose')=='work' and e.get('binding')==bind
               and e['bot']==b.STAGES['DEV'] and e.get('scope')!='synthetic' and e['results'][0].get('ok')
               and e['results'][0].get('dispatch')),None)
    check(work,'缺正式执行回执')
    link,=fed.completion(c,work)
    return dict(project=b.PID,key=key,permit=a.approval_scope(root['uid'],s,b.BIND['ids']),
                master=m['uid'],master_description=a.digest(m['description'].encode()),child=c['uid'],number=c['number'],
                version=c['version'],close_event=c['lastEventId'],commit=commit,delivery_sha256=a.digest(delivery.encode()),
                lead=b.BIND['ids'][b.LEAD],executor=c['owner']['botId'],work=work['event'],dispatch=link['ref'],settled=link['settledAt'])

def _verify_plan_event(b,master,plan,plan_event):
    import api as a
    data=b.cli('bot','item','show',master['number'])
    item=data['item']
    events=[e for e in data['events'] if e.get('id')==plan_event]
    check(item['uid']==master['uid'] and item['version']==master['version']
          and item.get('lastEventId')==plan_event and len(events)==1,'计划事件非当前原主单最新确认')
    event=events[0]
    home=a.read(a.runtime()/'managed/identities.json')[b.LEAD]['home']
    check(event['kind']=='commented' and event['actor']['kind']=='bot'
          and event['actor']['botId']==plan['binding']['lead'] and event['actor']['chatId']==home
          and event['data']['text']==a.dump(plan),'负责人事前确认与固定定义不符')

def preflight(b,master,child,state,plan_event=None):
    """Run only in the bound Lead's chat, never from the acceptance path."""
    check('-CROSS-' in master['key'] and b.PROJECT['cross_plan']==['DEV','QA'],'仅限受管跨项目DEV诊断')
    adapter=_ADAPTERS.get(b.PID)
    check(adapter is not None,'本项目未安装受信DEV观测适配器，保持阻断，未开始采集')
    import api as a
    binding=_binding(b,master,child,state)
    definition=adapter.define(binding)
    implementation=Path(inspect.getfile(type(adapter))).resolve()
    check(implementation.is_relative_to(a.BASE),'适配器须来自受管工具代码')
    adapter_pin=pin_file(implementation)
    plan=dict(kind='DEV_EVIDENCE_PLAN_V1',binding=binding,definition=_fixed_definition(definition,adapter_pin))
    import federation as fed
    fed.check_brief(a.dump(plan))
    if plan_event is None:
        print(a.dump(plan))
        print('仅供负责人核对固定计划，未执行、未验收')
        return
    check(re.fullmatch(r'e[0-9]+',plan_event),'须提供负责人事前核对事件')
    def recheck():
        check(_binding(b,master,child,state)==binding,'原单或授权在采集期间发生变化')
        _verify_plan_event(b,master,plan,plan_event)
    result=_collect(adapter,definition,adapter_pin,plan,recheck)
    diagnostic=result.diagnostic()
    fed.check_brief(a.dump(diagnostic))
    print(a.dump(diagnostic))
    print('采集诊断完成，未送审、未验收；本索引不授予验收权限')

"""Bounded local subprocess runner for explicitly validated official CLI argv.

This module does not choose providers, fetch credentials, inject environment
settings, create accounts, authenticate, switch accounts, or retry. It inherits only
an explicit minimal allowlist of ordinary OS environment names. It only
executes the literal argv supplied by the caller. A post-spawn uncertainty is
never represented as an eligible retry.
"""
from __future__ import annotations

import os
import pathlib
import re
import struct
import subprocess
import threading
import time

BYTE_CAP = 8 * 1024 * 1024
STDIN_CAP = 8 * 1024 * 1024
CHUNK = 64 * 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1,10)), *(f"lpt{i}" for i in range(1,10))}
_SHELLS = {"cmd", "command", "powershell", "pwsh", "wscript", "cscript",
           "mshta", "rundll32", "regsvr32", "bash", "sh", "dash", "zsh",
           "fish", "wsl", "wslhost", "runas", "conhost", "powershell_ise", "pwsh-preview", "ash", "ksh", "busybox"}


# Minimal inherited environment, selected by NAME before reading values.
# Official CLI login files stay in the normal user HOME/USERPROFILE and
# application directories. This is not an authentication attestation; caller
# must independently verify official login. Never copy unknown names, even
# if they do not look like provider or credential variables.
_ALLOWED_ENV = frozenset({
    "SYSTEMROOT","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT","PATH",
    "TEMP","TMP","TMPDIR","USERPROFILE","HOME","HOMEDRIVE","HOMEPATH",
    "APPDATA","LOCALAPPDATA","PROGRAMDATA","ALLUSERSPROFILE","PUBLIC",
    "PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMW6432",
    "COMMONPROGRAMFILES","COMMONPROGRAMFILES(X86)","COMMONPROGRAMW6432",
    "OS","PROCESSOR_ARCHITECTURE","PROCESSOR_ARCHITEW6432",
    "PROCESSOR_IDENTIFIER","PROCESSOR_LEVEL","PROCESSOR_REVISION",
    "NUMBER_OF_PROCESSORS",
    "LANG","LANGUAGE","LC_ALL","LC_CTYPE","LC_MESSAGES","TERM","COLORTERM","TZ",
})


def safe_env(source=None):
    """Inherit only a small, case-insensitive allowlist of ordinary OS names.

    Iterate names first: no unrecognized name's value is accessed, copied or
    logged. Optional mapping is for deterministic dummy-only tests, not CLI
    inputs. No API credentials, proxy, provider or interpreter overrides.
    """
    base = os.environ if source is None else source
    result = {}
    for key in base:
        if type(key) is str and key.upper() in _ALLOWED_ENV:
            result[key] = base[key]
    return result


class _Invalid(Exception):
    """Fixed validation reason only (no untrusted command/path contents)."""


def _local_absolute(value):
    if type(value) is not str or not value or "\x00" in value:
        raise ValueError()
    p=pathlib.Path(value)
    if not p.is_absolute() or (os.name == "nt" and str(p.drive).startswith("\\\\")):
        raise ValueError()
    r=p.resolve(strict=True)
    if os.name == "nt" and str(r.drive).startswith("\\\\"):
        raise ValueError()
    return r


def _is_executable(path):
    if not path.is_file() or path.stem.lower() in _SHELLS or path.name.lower() in _SHELLS:
        return False
    if os.name != "nt":
        return path.suffix.lower() not in {".cmd",".bat",".ps1"} and os.access(path, os.X_OK)
    if path.suffix.lower() != ".exe":
        return False
    # Inspect only the executable's format signature, not environment or secrets.
    with path.open("rb") as f:
        header=f.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            return False
        offset=struct.unpack_from("<I",header,60)[0]
        if not 64 <= offset <= 1024*1024:
            return False
        f.seek(offset)
        return f.read(4) == b"PE\x00\x00"


def _validate(argv,stdin_text,cwd,result_dir,job_id,timeout_s):
    if type(job_id) is not str or _ID.fullmatch(job_id) is None or job_id.lower() in _RESERVED:
        raise _Invalid("invalid_job_id")
    if type(timeout_s) is not int or not 1 <= timeout_s <= 86400:
        raise _Invalid("invalid_timeout")
    if (type(argv) is not list or not 1 <= len(argv) <= 256
        or any(type(a) is not str or "\x00" in a or len(a)>32760 for a in argv)
        or not argv[0]):
        raise _Invalid("invalid_argv")
    try:
        # Windows CreateProcess length bound after quoting; never log this value.
        if len(subprocess.list2cmdline(argv).encode("utf-16-le")) // 2 > 32760:
            raise ValueError()
        if stdin_text is not None and type(stdin_text) is not str:
            raise ValueError()
        prompt=None if stdin_text is None else stdin_text.encode("utf-8")
        if prompt is not None and len(prompt)>STDIN_CAP:
            raise ValueError()
    except (ValueError,UnicodeError):
        raise _Invalid("invalid_input") from None
    try:
        executable=_local_absolute(argv[0])
        supplied=pathlib.Path(argv[0])
        if supplied.stem.lower() in _SHELLS or (os.name=="nt" and supplied.suffix.lower()!=".exe") or not _is_executable(executable):
            raise ValueError()
    except (OSError,ValueError,RuntimeError):
        raise _Invalid("invalid_executable") from None
    try:
        work=_local_absolute(cwd)
        if not work.is_dir():
            raise ValueError()
    except (OSError,ValueError,RuntimeError):
        raise _Invalid("invalid_cwd") from None
    try:
        output=_local_absolute(result_dir)
        if not output.is_dir():
            raise ValueError()
    except (OSError,ValueError,RuntimeError):
        raise _Invalid("invalid_result_dir") from None
    paths=[output/(job_id+".stdout.txt"),output/(job_id+".stderr.txt")]
    if any(p.parent!=output for p in paths):
        raise _Invalid("invalid_result_dir")
    return executable,work,paths,prompt


def _private_file(path):
    """Create new, non-inheritable owner-private result file; never truncate.

    On Windows mode=0600 alone is not an ACL. The installed pywin32 provides
    a protected DACL whose only ACE is the current process user's SID. No
    existing directory or file ACL is modified. Failure is fail-closed.
    """
    if os.name != "nt":
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_NOFOLLOW",0),0o600)
        try:
            return os.fdopen(fd,"wb",buffering=0)
        except BaseException:
            os.close(fd)
            raise
    import msvcrt
    import pywintypes
    import win32api
    import win32con
    import win32file
    import win32security

    token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
    try:
        sid=win32security.GetTokenInformation(token,win32security.TokenUser)[0]
        acl=win32security.ACL()
        acl.AddAccessAllowedAce(win32security.ACL_REVISION,0x1F01FF,sid) # FILE_ALL_ACCESS
        sd=win32security.SECURITY_DESCRIPTOR()
        sd.SetSecurityDescriptorDacl(True,acl,False)
        sd.SetSecurityDescriptorControl(win32security.SE_DACL_PROTECTED,win32security.SE_DACL_PROTECTED)
        sa=pywintypes.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR=sd
        sa.bInheritHandle=False
        handle=win32file.CreateFile(str(path),win32con.GENERIC_WRITE,win32con.FILE_SHARE_READ,
                                  sa,win32con.CREATE_NEW,win32con.FILE_ATTRIBUTE_NORMAL,None)
    finally:
        token.Close()
    raw=handle.Detach()
    try:
        fd=msvcrt.open_osfhandle(raw,os.O_WRONLY|os.O_BINARY|getattr(os,"O_NOINHERIT",0))
    except BaseException:
        win32api.CloseHandle(raw)
        raise
    try:
        return os.fdopen(fd,"wb",buffering=0)
    except BaseException:
        os.close(fd)
        raise


class _Transfer:
    def __init__(self,files):
        self.files=files
        self.count=[0,0]
        self.stop=threading.Event()
        self.problem=threading.Event()
        self.reason=None
        self.lock=threading.RLock()

    def fail(self,reason):
        with self.lock:
            if self.reason is None:
                self.reason=reason
                self.problem.set()
            self.stop.set()

    def reader(self,pipe,index):
        name="stdout" if index==0 else "stderr"
        try:
            while not self.stop.is_set():
                block=pipe.read(CHUNK)
                if not block:
                    break
                with self.lock:
                    if self.stop.is_set():
                        break
                    space=BYTE_CAP-self.count[index]
                    part=memoryview(block)[:space]
                    offset=0
                    while offset<len(part):
                        n=self.files[index].write(part[offset:])
                        if not isinstance(n,int) or n<=0:
                            raise OSError("short write")
                        offset+=n
                        self.count[index]+=n
                    if len(block)>space:
                        self.fail(name+"_limit")
                        break
        except Exception:
            if not self.stop.is_set():
                self.fail(name+"_io")
        finally:
            try: pipe.close()
            except Exception:
                if not self.stop.is_set():
                    self.fail(name+"_io")

    def writer(self,pipe,prompt):
        try:
            offset=0
            while offset<len(prompt) and not self.stop.is_set():
                n=pipe.write(prompt[offset:offset+CHUNK])
                if not isinstance(n,int) or n<=0:
                    raise OSError("short write")
                offset+=n
            if offset!=len(prompt) and not self.stop.is_set():
                self.fail("stdin_incomplete")
        except Exception:
            if not self.stop.is_set():
                self.fail("stdin_incomplete")
        finally:
            try: pipe.close()
            except Exception:
                if not self.stop.is_set():
                    self.fail("stdin_io")

    def close_results(self):
        # No worker may write after stop is set and these handles are closed.
        with self.lock:
            self.stop.set()
            for f in self.files:
                try: f.close()
                except Exception:
                    if self.reason is None:
                        self.reason="result_io"


def _terminate_only_process(proc):
    """Never use taskkill, process groups, or a child-process-tree sweep."""
    try:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=0.6)
            except subprocess.TimeoutExpired:
                proc.kill()
                try: proc.wait(timeout=0.6)
                except subprocess.TimeoutExpired: pass
    except (OSError,ValueError):
        pass


def run_once(argv: list[str], stdin_text: str | None, cwd: str, result_dir: str,
             job_id: str, timeout_s: int=1800) -> dict:
    """Run at most one subprocess with bounded private stdout and stderr.

    completed: observed exit 0, nonempty stdout, fully drained pipes, no fault.
    known_failure: local refusal/failure before a successful Popen.
    unknown: anything less certain following Popen (including termination).
    On unknown, descendants may continue: termination targets only Popen's
    process, and no retry is attempted or suggested. Never returns raw output.
    """
    begun=time.monotonic()
    paths=[None,None]
    files=[]
    observed=None

    def result(state,reason):
        return {"state":state,"exit_code":0 if state=="completed" else -1 if state=="known_failure" else None,
                "observed_exit_code":observed,"result_path":paths[0],"stderr_path":paths[1],
                "duration_ms":max(0,int((time.monotonic()-begun)*1000)),"reason":reason}

    try:
        executable,work,targets,prompt=_validate(argv,stdin_text,cwd,result_dir,job_id,timeout_s)
    except _Invalid as e:
        return result("known_failure",str(e))
    except Exception:
        return result("known_failure","invalid_input")

    # The pre-check avoids needless partial files; CREATE_NEW/O_EXCL remains
    # authoritative if another caller races us.
    if any(os.path.lexists(p) for p in targets):
        return result("known_failure","result_conflict")
    try:
        for index,path in enumerate(targets):
            f=_private_file(path)
            files.append(f)
            paths[index]=str(path)
    except Exception:
        for f in files:
            try:f.close()
            except Exception:pass
        return result("known_failure","result_conflict" if any(os.path.lexists(p) and paths[i] is None for i,p in enumerate(targets))
                      else "result_unavailable")

    try:
        proc=subprocess.Popen(
            list(argv), executable=str(executable), cwd=str(work), shell=False,
            stdin=subprocess.DEVNULL if prompt is None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
            close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,
            env=safe_env(), # name allowlist; no injected values or unknown variables
        )
    except Exception:
        for f in files:
            try:f.close()
            except Exception:pass
        return result("known_failure","spawn_failed")

    stream=_Transfer(files)
    threads=[]
    deadline=time.monotonic()+timeout_s
    outcome=None
    try:
        jobs=[(stream.reader,(proc.stdout,0)),(stream.reader,(proc.stderr,1))]
        if prompt is not None:
            jobs.append((stream.writer,(proc.stdin,prompt)))
        for fn,args in jobs:
            t=threading.Thread(target=fn,args=args,daemon=True)
            t.start()
            threads.append(t)
        observed_at=None
        while True:
            if stream.problem.is_set():
                outcome=stream.reason
                break
            now=time.monotonic()
            rc=proc.poll()
            if rc is not None:
                if observed_at is None:
                    observed_at=now
                if all(not thread.is_alive() for thread in threads):
                    if stream.problem.is_set():
                        outcome=stream.reason
                    else:
                        observed=rc
                    break
                if now-observed_at>=1.0:
                    outcome="pipe_unfinished"
                    break
            if now>=deadline:
                outcome="timeout"
                break
            stream.problem.wait(min(0.02,max(0,deadline-now)))
    except KeyboardInterrupt:
        outcome="interrupted"
    except Exception:
        outcome="runner_error"

    if outcome is not None:
        stream.stop.set()
        _terminate_only_process(proc)
        # Descendants may inherit anonymous pipes. Never wait indefinitely for
        # them or terminate them. Daemon readers cannot write after stop.
        end=time.monotonic()+1.0
        for thread in threads:
            thread.join(timeout=max(0,end-time.monotonic()))
    stream.close_results()
    if outcome is None and stream.reason is not None:
        outcome=stream.reason
    if outcome is not None:
        observed=None # termination code is not an authoritative provider result
        return result("unknown",outcome)
    if observed!=0:
        return result("unknown","nonzero_exit")
    if stream.count[0]==0:
        return result("unknown","empty_stdout")
    return result("completed","exit_zero_stdout")

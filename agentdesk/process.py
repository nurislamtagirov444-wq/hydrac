"""Bounded subprocess for trusted foreground argv, not a sandbox."""
import os
import selectors
import signal
import subprocess
import tempfile
import threading
import time

# Bound stalled cleanup resources as well as running leaders in this interpreter.
_SLOTS = threading.BoundedSemaphore(64)

def _reap_later(proc):
    try:
        proc.wait()
    finally:
        _SLOTS.release()

def command(argv, cwd, *, env=None, data=b'', timeout=30, limit=4194304):
    if not 0 < timeout <= 3600 or not isinstance(limit, int) or not 1 <= limit <= 64*1024*1024:
        raise ValueError('invalid process limits')
    if signal.getsignal(signal.SIGCHLD) not in (signal.SIG_DFL, None):
        raise RuntimeError('unsupported custom SIGCHLD handler')
    clean_env = {'PATH':'/usr/bin:/bin', 'HOME':'/nonexistent', 'LC_ALL':'C.UTF-8'}
    if env:
        clean_env.update(env)
    buf = [bytearray(), bytearray()]
    end = time.monotonic() + timeout
    with tempfile.TemporaryFile() as inp:
        inp.write(data); inp.seek(0)
        if not _SLOTS.acquire(blocking=False):
            raise RuntimeError('local child capacity exhausted')
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=clean_env, shell=False,
                stdin=inp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                close_fds=True, start_new_session=True)
        except BaseException:
            _SLOTS.release(); raise
        signalled = False
        def stop_group():
            nonlocal signalled
            if not signalled:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                signalled = True
        try:
            observed = False
            with selectors.DefaultSelector() as sel:
                for i, pipe in enumerate((proc.stdout, proc.stderr)):
                    sel.register(pipe, selectors.EVENT_READ, i)
                while True:
                    if not observed:
                        # Keep the leader unreaped: its PID/PGID cannot be recycled.
                        try:
                            info = os.waitid(os.P_PID, proc.pid,
                                os.WEXITED | os.WNOHANG | os.WNOWAIT)
                        except ChildProcessError:
                            signalled = True
                            raise RuntimeError('child was reaped externally') from None
                        if info is not None and info.si_pid == proc.pid:
                            observed = True
                            stop_group()
                    if observed and not sel.get_map():
                        break
                    left = end - time.monotonic()
                    if left <= 0:
                        raise TimeoutError('operation timed out')
                    tick = left if observed else min(left, 0.05)
                    if not sel.get_map():
                        time.sleep(tick); continue
                    for key, _ in sel.select(tick):
                        block = os.read(key.fd, 8192)
                        if not block:
                            sel.unregister(key.fd); continue
                        b = buf[key.data]
                        if len(block) > limit - len(b):
                            raise ValueError('output limit exceeded')
                        b.extend(block)
            return proc.wait(timeout=0.5), bytes(buf[0]), bytes(buf[1])
        finally:
            try:
                stop_group()
            finally:
                proc.stdout.close(); proc.stderr.close()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    threading.Thread(target=_reap_later, args=(proc,), daemon=True).start()
                else:
                    _SLOTS.release()

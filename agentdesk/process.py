"""Bounded subprocess for trusted argv. No shell, no inherited credentials."""
import os,selectors,signal,subprocess,tempfile,time
def command(argv,cwd,*,env=None,data=b'',timeout=30,limit=4194304):
    safe={'PATH':'/usr/bin:/bin','HOME':'/nonexistent','LC_ALL':'C.UTF-8'}
    if env:safe.update(env)
    out=[bytearray(),bytearray()];end=time.monotonic()+timeout
    with tempfile.TemporaryFile() as inp:
        inp.write(data);inp.seek(0)
        finished=False
        with subprocess.Popen(argv,cwd=cwd,env=safe,shell=False,stdin=inp,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,close_fds=True) as proc:
            try:
                with selectors.DefaultSelector() as sel:
                    for idx,s in enumerate([proc.stdout,proc.stderr]):sel.register(s,selectors.EVENT_READ,idx)
                    while sel.get_map():
                        left=end-time.monotonic()
                        if left<=0:raise TimeoutError('operation timed out')
                        for key,_ in sel.select(left):
                            b=os.read(key.fd,8192)
                            if not b:sel.unregister(key.fd);continue
                            if len(out[key.data])+len(b)>limit:raise ValueError('output limit exceeded')
                            out[key.data].extend(b)
                rc=proc.wait(timeout=max(0.01,end-time.monotonic()))
                finished=True
            except subprocess.TimeoutExpired:
                raise TimeoutError("operation timed out") from None
            finally:
                if not finished or proc.poll() is None:
                    try:os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    proc.wait()
    return rc,bytes(out[0]),bytes(out[1])

"""Exact source edits, prevalidation and rollback within a private owned worktree."""
import fcntl,os,re,stat,tempfile
from contextlib import ExitStack
from pathlib import Path
from .queue import need,Error
MAX=262144
def name(s):
    need(isinstance(s,str) and len(s)<=240 and all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}',p) for p in s.split('/')),'invalid source path')
    need(Path(s).suffix in {'.py','.txt','.md','.js','.ts','.c','.h','.go','.rs','.json','.toml','.css'},'unsupported source type')
    need(not re.search(r'credential|secret|password|token|keyring|id_rsa|private[-_]key',s,re.I),'sensitive path');return s
def parent(root,rel):
    root=Path(root);need(root.resolve(strict=True)==root,'canonical worktree required')
    d=root/name(rel);need(d.parent.resolve(strict=True)==d.parent and d.parent.is_relative_to(root),'symlink or traversal')
    return d
def source(root,rel):
    p=parent(root,rel)
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st=os.fstat(f.fileno());need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size<=MAX and not st.st_mode&0o7000 and not os.listxattr(f.fileno()),'unsafe file or size')
        b=f.read(MAX+1);need(len(b)<=MAX and b'\x00' not in b,'binary/large data');return b.decode('utf-8'),st
def ident(s):return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
def validate_apply(worktree,edits,allow):
    need(isinstance(edits,list) and 1<=len(edits)<=32,'empty or excessive edits');scope={name(x) for x in allow}
    root=Path(worktree);fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    changes=[];seen=set();total=0
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for e in edits:
            need(isinstance(e,dict) and set(e)=={'path','before','after'},'bad edit fields')
            rel=name(e['path']);need(rel in scope and rel not in seen,'out of scope or duplicate');seen.add(rel)
            original,st=source(root,rel);a,b=e['before'],e['after'];need(isinstance(a,str) and a and isinstance(b,str) and a!=b and '\x00' not in b,'invalid replacement')
            start=original.find(a);need(start>=0 and original.find(a,start+1)==-1,'before must match exactly once')
            new=original.replace(a,b,1);total+=len(original.encode())+len(new.encode());need(len(new.encode())<=MAX and total<=2097152,'patch too large')
            changes.append((root/rel,original,new,st))
        with ExitStack() as cleanup:
            prepared=[];applied=[];keep=set()
            def discard(p):
                if p not in keep:p.unlink(missing_ok=True)
            for dst,old,new,st in changes:
                stages=[]
                for body in (old,new):
                    with tempfile.NamedTemporaryFile(dir=dst.parent,prefix='.agentdesk-',delete=False) as t:
                        tmp=Path(t.name);cleanup.callback(discard,tmp);t.write(body.encode());t.flush();os.fchmod(t.fileno(),stat.S_IMODE(st.st_mode));os.fsync(t.fileno())
                    stages.append(tmp)
                prepared.append((dst,*stages,old,ident(st)))
            try:
                for dst,undo,forward,old,sig in prepared:
                    current,cst=source(root,str(dst.relative_to(root)))
                    need(current==old and ident(cst)==sig,'source changed during apply');os.replace(forward,dst);applied.append((undo,dst))
            except BaseException as initial:
                failed=[]
                for undo,dst in reversed(applied):
                    try:os.replace(undo,dst)
                    except OSError:
                        keep.add(undo);failed.append(f'{dst.relative_to(root)} <- {undo.relative_to(root)}')
                if failed:raise Error('rollback incomplete; manual recovery: '+', '.join(failed)) from initial
                raise
        return sorted(seen)
    finally:os.close(fd)

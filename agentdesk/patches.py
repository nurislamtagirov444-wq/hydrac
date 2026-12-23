"""Exact source edits, prevalidation and rollback within a private owned worktree."""
import fcntl,os,re,stat,tempfile
from contextlib import ExitStack
from pathlib import Path
from .queue import need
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
            prepared=[];applied=[]
            for dst,old,new,st in changes:
                stages=[]
                for body in (old,new):
                    with tempfile.NamedTemporaryFile(dir=dst.parent,prefix='.agentdesk-',delete=False) as t:
                        tmp=Path(t.name);cleanup.callback(tmp.unlink,missing_ok=True);t.write(body.encode());t.flush();os.fchmod(t.fileno(),stat.S_IMODE(st.st_mode));os.fsync(t.fileno())
                    stages.append(tmp)
                prepared.append((dst,*stages,old))
            try:
                for dst,undo,forward,old in prepared:
                    need(source(root,str(dst.relative_to(root)))[0]==old,'source changed during apply');os.replace(forward,dst);applied.append((undo,dst))
            except BaseException:
                for undo,dst in reversed(applied):os.replace(undo,dst)
                raise
        return sorted(seen)
    finally:os.close(fd)

"""Builtin tests interpret four whitelisted string/arithmetic operations, not repo code."""
import ast,os,re
from pathlib import Path
from .patches import source
from .process import command
from .queue import need
def result(rc,out='',err='',timeout=False):return dict(ok=not rc and not timeout,exit_code=rc,stdout=out[:8192],stderr=err[:8192],timed_out=timeout)
def expression(text,fn,args):
    need(len(text.encode())<=16384,'fixture too large');tree=ast.parse(text);need(sum(1 for _ in ast.walk(tree))<=96 and len(tree.body)==1,'invalid AST')
    f=tree.body[0];need(isinstance(f,ast.FunctionDef) and f.name==fn and not f.decorator_list and not f.returns and not getattr(f,'type_params',[]) and len(f.body)==1 and isinstance(f.body[0],ast.Return),'invalid function')
    a=f.args;need(not(a.defaults or a.kw_defaults or a.kwonlyargs or a.posonlyargs or a.vararg or a.kwarg) and [p.arg for p in a.args]==args and all(p.annotation is None for p in a.args),'invalid arguments')
    return f.body[0].value
def value(n,vals):
    if isinstance(n,ast.Name) and n.id in vals:return vals[n.id]
    if isinstance(n,ast.BinOp) and type(n.op) in (ast.Add,ast.Sub):
        a,b=value(n.left,vals),value(n.right,vals);need(type(a) is int and type(b) is int,'invalid operands');return a+b if type(n.op) is ast.Add else a-b
    if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and not n.keywords:
        s=value(n.func.value,vals);need(type(s) is str,'expected string');f=n.func.attr
        if not n.args and f=='strip':return s.strip()
        if not n.args and f=='lower':return s.lower()
        if f=='replace' and len(n.args)==2 and all(isinstance(x,ast.Constant) and type(x.value) is str for x in n.args) and [x.value for x in n.args]==[' ','-']:return s.replace(' ','-')
    raise ValueError('operation outside fixture language')
def run(kind,root,argv=None):
    try:
        if kind=='owner':
            need(type(argv) is list and 1<=len(argv)<=32 and all(isinstance(x,str) and len(x)<=2048 and '\0' not in x for x in argv),'fixed, owner-approved argv required')
            p=Path(argv[0]);need(p.is_absolute() and p.resolve().is_file() and p.resolve().parent in (Path('/usr/bin'),Path('/usr/local/bin'),Path('/bin')),'unsupported executable location')
            rc,out,err=command(argv,root,timeout=5,limit=8192);return result(rc,out.decode('utf-8','replace'),err.decode('utf-8','replace'))
        if kind=='sum':
            e=expression(source(root,'src/calc.py')[0],'pair_sum',['a','b'])
            cases=[({'a':a,'b':b},a+b) for a,b in [(3,5),(-4,2),(0,-7),(9,0)]]
        elif kind=='slug':
            e=expression(source(root,'src/text.py')[0],'slug',['text'])
            cases=[({'text':s},v) for s,v in [(' RED FOX ','red-fox'),('A  B','a--b'),(' ÉTÉ ','été'),('  ','')]]
        else:raise ValueError('unknown check')
        for v,w in cases:
            if value(e,v)!=w:return result(1,err='fixture mismatch: expected '+repr(w))
        return result(0,kind+': four cases passed')
    except TimeoutError:return result(124,err='owner test timeout',timeout=True)
    except Exception as e:return result(2,err='check refused: '+type(e).__name__)

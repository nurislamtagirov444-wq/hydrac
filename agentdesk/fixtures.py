"""Create only a new local example with two intentional harmless bugs."""
import os,subprocess
from pathlib import Path
from .queue import need
def seed_fixture_repo(path):
    d=Path(path).absolute();need(not d.is_symlink() and (not d.exists() or d.is_dir() and not any(d.iterdir())),'fixture target must be empty')
    d.mkdir(parents=True,exist_ok=True);(d/'src').mkdir()
    env={'PATH':'/usr/bin:/bin','HOME':'/nonexistent','GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1','GIT_TERMINAL_PROMPT':'0','GIT_AUTHOR_NAME':'Fixture','GIT_COMMITTER_NAME':'Fixture','GIT_AUTHOR_EMAIL':'fixture@localhost.invalid','GIT_COMMITTER_EMAIL':'fixture@localhost.invalid','GIT_AUTHOR_DATE':'2001-01-01T00:00:00+0000','GIT_COMMITTER_DATE':'2001-01-01T00:00:00+0000'}
    def git(*args):subprocess.run(['git','-c','core.hooksPath=/dev/null','-c','commit.gpgSign=false',*args],cwd=d,env=env,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
    git('init','--template=','--initial-branch=main','.')
    for f,s in {'calc.py':'def pair_sum(a,b):\n    return a - b\n','text.py':"def slug(text):\n    return text.strip().replace(' ', '-')\n"}.items():
        (d/'src'/f).write_text(s,encoding='utf-8');git('add','--','src/'+f);git('commit','-m','seed '+f)
    return d

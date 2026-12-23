"""Build the standalone Linux SSFX batch zipapp (stdlib only)."""
from pathlib import Path
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parent
FILES=("__init__.py","batch.py","batch_cli.py","batch_web.py","batch_dashboard.html")
def build():
    out=ROOT/"dist"
    out.mkdir(exist_ok=True)
    target=out/"ssfx-batch.pyz"
    with tempfile.NamedTemporaryFile(dir=out,prefix=".ssfx-",delete=False) as t:
        temp=Path(t.name)
    try:
        with zipfile.ZipFile(temp,"w",compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("__main__.py","from ssfx.batch_cli import main\nraise SystemExit(main())\n")
            for f in FILES:z.write(ROOT/"ssfx"/f,"ssfx/"+f)
        with zipfile.ZipFile(temp) as z:
            if z.testzip() is not None or len(z.namelist())!=len(FILES)+1:raise RuntimeError("archive verification failed")
        temp.replace(target)
    finally:
        if temp.exists():temp.unlink()
    print(target)
if __name__=="__main__":build()

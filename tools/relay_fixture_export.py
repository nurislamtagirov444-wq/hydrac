"""Export and verify the exact public RELAY09 read-only fixture source.

Only 11 byte-pinned, unchanged runtime files and generated MANIFEST.json.
No runtime install, DB, credential, hidden file, network, account or provider.
Trusted local checkout and output parent; no hostile concurrent directory
replacement or OS-level sandbox is claimed. Explicit new output directory
and fixed output filename. No overwrite; canonical deterministic ZIP_STORED
with fixed metadata, separate manifest and exact SHA256SUMS receipt.
Usage: python tools/relay_fixture_export.py export --source-root ABS --output ABS/new/relay-fixture.zip
       python tools/relay_fixture_export.py verify --archive ABS/new/relay-fixture.zip
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import zipfile

BASE="30e2242f02a83e0276183b2475912ede4e43acc0"
MANIFEST_NAME="MANIFEST.json"
ARCHIVE_NAME="relay-fixture.zip"
SUMS_NAME="SHA256SUMS"
MODE=stat.S_IFREG | 0o644
FIXED_DATE=(1980,1,1,0,0,0)
PINNED = (
    ("ssfx/__init__.py", 40,
     "4cc10cb19ff2c7e06ce6af04c95e7d948fda65f3",
     "246f1b24012ba5e30528fd9b94b5c2b27dfebcb6582667a0a5ed680d41093053"),
    ("ssfx/coordination.py", 13451,
     "42874e5bd23531d41dd1a10c437b8d9365bbab1d",
     "63dc22652c9b4893f12580d6b50d66f6da8d76f9113fc34161c721a8a83ec283"),
    ("ssfx/task_protocol.py", 9214,
     "ed04487b971312625ed631acd78f6e7594be215f",
     "b8850211d1562b4feccc68f6442a0594a594de4881d66b70089e65f50b8537c3"),
    ("ssfx/relay_vnext/__init__.py", 104,
     "b9701f1cbc6eeb7f2a03cdc6b42cae695231bc7d",
     "94f2ee0a026b6258dc7c87d87e0f8da3e96aa63160282c9c594f6583d562f6be"),
    ("ssfx/relay_vnext/mcp.py", 19238,
     "f0a0831d5df1775da98319e4e6f970222645e131",
     "0938f0374af709990d655c70637bdc50a7a0f48e21485c0b645081a450e65741"),
    ("ssfx/relay_vnext/results.py", 9119,
     "61904f2c59ba6533ee6c99585c0dd73150e3780c",
     "8908ea85a82cab255495bb8e0ad131e8b79a8b3324ba073a6502b571a5118f16"),
    ("ssfx/relay_vnext/security.py", 5964,
     "8934615aba6606ec09b5ebd4fe639a53c3a4d112",
     "7a0da73a8930331b731fa31113e06a0b994e9aa584fa248699599fc8993baf8e"),
    ("ssfx/relay_vnext/service.py", 18945,
     "8fc216c7fe8d0588bd750e41fe89fc5183696a60",
     "bc06b5988821e89737fc70449761182bcfa7bef52841881b2923549ef81c1609"),
    ("ssfx/relay_vnext/stdio_fixture.py", 8160,
     "c029267220444dcfca8449655262705a5ef23c0e",
     "fe1a11d878ed47066f7487fbd68163341ddf42a553ca0e17fccfd505157cfcd7"),
    ("ssfx/relay_vnext/stdio_fixture_launcher.py", 11262,
     "5af6f1cfbadecbbd2e182bd5a7c0090aeb595396",
     "66a1c36a42ed5e86469dc0303506c67787f99ba7066de53f8b9ad4c3702399ee"),
    ("ssfx/relay_vnext/store.py", 13937,
     "ac269451c5ed96544f3bfd2068fd1aeb93d07bd2",
     "09a3630d0866ca2199468820980802d539892c94880eccca8a5f9e70c24cf3fb"),
)
BY_NAME={name:(size,blob,digest) for name,size,blob,digest in PINNED}
MEMBERS=tuple(sorted((*BY_NAME,MANIFEST_NAME)))
SEGMENT=re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*",re.ASCII)


def _require(ok,reason="invalid_fixture_export"):
    if not ok:
        raise ValueError(reason)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _git(data):
    return hashlib.sha1(("blob "+str(len(data))).encode("ascii")+b"\0"+data,
                        usedforsecurity=False).hexdigest()


def _manifest():
    value={"schema":1,"pack":"relay-readonly-fixture-source","source_revision":BASE,
           "members":[{"path":name,"bytes":BY_NAME[name][0],"git_blob":BY_NAME[name][1],
                       "sha256":BY_NAME[name][2]} for name in sorted(BY_NAME)]}
    return (json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")


def _reparse(info):
    return bool(getattr(info,"st_file_attributes",0) &
                getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0))


def _absolute(value):
    raw=os.fspath(value)
    p=Path(raw)
    _require(type(raw) is str and p.is_absolute() and raw==str(p) and
             not any(x in (".","..") for x in p.parts),"noncanonical_path")
    return p


def _directory(p):
    p=_absolute(p)
    # Check every ancestor, not a resolved alias that hides a symlink.
    for current in (*reversed(p.parents),p):
        info=current.lstat()
        _require(stat.S_ISDIR(info.st_mode) and not _reparse(info),"directory_not_regular")
    _require(p.resolve(strict=True)==p,"noncanonical_directory")
    return p


def _regular(p,limit):
    _directory(p.parent)
    info=p.lstat()
    _require(stat.S_ISREG(info.st_mode) and not _reparse(info) and
             info.st_nlink==1 and info.st_size<=limit and p.resolve(strict=True)==p,
             "unsafe_or_oversized_file")
    flags=os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0)
    fd=os.open(p,flags)
    with os.fdopen(fd,"rb") as f:
        opened=os.fstat(f.fileno())
        _require(stat.S_ISREG(opened.st_mode) and opened.st_nlink==1 and
                 not _reparse(opened) and
                 (info.st_dev,info.st_ino,info.st_size)==
                 (opened.st_dev,opened.st_ino,opened.st_size),"file_changed")
        data=f.read(limit+1)
        _require(len(data)==opened.st_size<=limit,"file_changed")
    return data


def _validate(name,data):
    if name==MANIFEST_NAME:
        _require(data==_manifest(),"invalid_manifest")
    else:
        size,blob,digest=BY_NAME[name]
        _require(len(data)==size and _git(data)==blob and _hash(data)==digest,
                 "pinned_source_mismatch")


def _collect(root):
    root=_directory(root)
    _require(len(PINNED)==len(BY_NAME)==11)
    result={name:_regular(root.joinpath(*name.split("/")),BY_NAME[name][0])
            for name in sorted(BY_NAME)}
    result[MANIFEST_NAME]=_manifest()
    for name,data in result.items():
        _validate(name,data)
    return result


def _zip_bytes(sources):
    _require(tuple(sorted(sources))==MEMBERS)
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as z:
        for name in MEMBERS:
            _validate(name,sources[name])
            info=zipfile.ZipInfo(name,date_time=FIXED_DATE)
            info.create_system=3
            info.external_attr=MODE<<16
            info.compress_type=zipfile.ZIP_STORED
            z.writestr(info,sources[name])
    return stream.getvalue()


def _receipt(data):
    return (_hash(data)+"  "+ARCHIVE_NAME+"\n").encode("ascii")


def _archive_sources(data):
    cap=sum(size for _,size,_,_ in PINNED)+len(_manifest())+8192
    _require(len(data)<=cap,"oversized_archive")
    with zipfile.ZipFile(io.BytesIO(data),"r") as z:
        infos=z.infolist()
        _require(tuple(x.filename for x in infos)==MEMBERS and not z.comment,
                 "unexpected_archive_members")
        for info in infos:
            size=len(_manifest()) if info.filename==MANIFEST_NAME else BY_NAME[info.filename][0]
            _require(not info.is_dir() and info.create_system==3 and
                     info.external_attr==MODE<<16 and info.date_time==FIXED_DATE
                     and info.compress_type==zipfile.ZIP_STORED and info.flag_bits==0
                     and info.file_size==size and info.compress_size==size
                     and not info.comment and not info.extra,"invalid_member_metadata")
        _require(z.testzip() is None,"crc_mismatch")
        sources={info.filename:z.read(info) for info in infos}
    for name,value in sources.items():
        _validate(name,value)
    # Byte-for-byte canonical rebuild rejects trailing data, hidden ZIP
    # structures, alternate local headers and any other representation.
    _require(_zip_bytes(sources)==data,"noncanonical_archive")
    return sources


def verify(archive):
    path=_absolute(archive)
    _require(path.name==ARCHIVE_NAME,"invalid_archive_filename")
    data=_regular(path,sum(size for _,size,_,_ in PINNED)+len(_manifest())+8192)
    result=_archive_sources(data)
    _require(_regular(path.parent/MANIFEST_NAME,len(_manifest()))==result[MANIFEST_NAME],
             "manifest_receipt_mismatch")
    receipt=_receipt(data)
    _require(_regular(path.parent/SUMS_NAME,len(receipt))==receipt,"sha256_receipt_mismatch")
    return result


def build(root,output):
    root=_directory(root)
    dest=_absolute(output)
    _require(dest.name==ARCHIVE_NAME and SEGMENT.fullmatch(dest.parent.name),
             "invalid_output_name")
    _directory(dest.parent.parent)
    _require(root!=dest.parent and root not in dest.parents,"output_inside_source")
    # Exclusive directory creation is the reservation. Validate bytes first.
    sources=_collect(root)
    data=_zip_bytes(sources)
    _archive_sources(data)
    dest.parent.mkdir(mode=0o700,exist_ok=False)
    created=[]
    try:
        for p,content in ((dest,data),(dest.parent/MANIFEST_NAME,sources[MANIFEST_NAME]),
                          (dest.parent/SUMS_NAME,_receipt(data))):
            with p.open("xb") as f:
                created.append(p)
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
        _require(verify(dest)==sources,"export_readback_mismatch")
    except Exception:
        # Only clean up files created by this invocation in its fresh
        # directory; no recursive removal or overwrite of prior data.
        for p in reversed(created):
            p.unlink()
        dest.parent.rmdir()
        raise
    return _hash(data)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    b=sub.add_parser("export")
    b.add_argument("--source-root",required=True)
    b.add_argument("--output",required=True)
    v=sub.add_parser("verify")
    v.add_argument("--archive",required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=="export":
            digest=build(args.source_root,args.output)
        else:
            sources=verify(args.archive)
            digest=_hash(_zip_bytes(sources))
        print(json.dumps({"schema":1,"fixture_only":True,"source_revision":BASE,
                          "members":len(MEMBERS),"sha256":digest,"archive":ARCHIVE_NAME},
                         sort_keys=True,separators=(",",":")))
        return 0
    except (OSError,ValueError,TypeError,RuntimeError,zipfile.BadZipFile):
        print("fixture export rejected",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())

"""Architecture Palace offline profile and permission planning CLI.

This module never executes a tool, reads a secret or authenticates an account.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys

IDENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z")
LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,127}\Z")
REF = re.compile(r"(none|env:[A-Z][A-Z0-9_]{0,79}|oauth:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63})\Z")
FIELDS = {"id","provider","auth","credential_ref","model","effort","servers"}

# Distinct from Relay and legacy, unmarked Palace state. Not authentication.
STATE_APP = 0x50414C31  # PAL1
STATE_VERSION = 1
STATE_SQL = ("CREATE TABLE selection (slot INTEGER PRIMARY KEY CHECK(slot=1), "
             "profile_id TEXT NOT NULL, namespace TEXT NOT NULL, mode_pin TEXT, grants_pin TEXT)")
STATE_OBJECTS = [("table", "selection", "selection", STATE_SQL)]

class Invalid(ValueError):
    pass


class StateUnavailable(Invalid):
    """Fixed diagnostic only; never disclose a DB path or contents."""


def _state_require(ok):
    if not ok:
        raise StateUnavailable("unavailable state")

def distinct(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise Invalid("duplicate JSON field")
        out[k]=v
    return out

def ident(s):
    return isinstance(s,str) and bool(IDENT.fullmatch(s)) and ".." not in s

def label(s):
    return isinstance(s,str) and bool(LABEL.fullmatch(s)) and ".." not in s

def load_profiles(path: Path):
    with path.open("rb") as f:
        raw=f.read(262145)
    if len(raw)>262144: raise Invalid("profile configuration too large")
    doc=json.loads(raw.decode("utf-8"), object_pairs_hook=distinct)
    if not isinstance(doc,dict) or set(doc)!={"profiles"} or not isinstance(doc["profiles"],list) or len(doc["profiles"])>128:
        raise Invalid("invalid profile configuration")
    result={}
    for row in doc["profiles"]:
        if not isinstance(row,dict) or set(row)!=FIELDS: raise Invalid("invalid profile fields")
        if not ident(row["id"]) or not ident(row["provider"]) or not label(row["model"]) or not label(row["effort"]): raise Invalid("invalid profile metadata")
        if row["auth"] not in ("fixture","api_key","official_oauth"): raise Invalid("unsupported auth type")
        ref=row["credential_ref"]
        if not isinstance(ref,str) or not REF.fullmatch(ref): raise Invalid("credential reference required, not secret")
        auth=row["auth"]
        if (auth=="fixture" and (ref!="none" or row["provider"]!="fixture")) or (auth=="api_key" and not ref.startswith("env:")) or (auth=="official_oauth" and not ref.startswith("oauth:")): raise Invalid("auth and credential reference mismatch")
        if row["id"] in result: raise Invalid("duplicate profile")
        servers=row["servers"]
        if not isinstance(servers,dict) or len(servers)>64: raise Invalid("invalid grants")
        for server,tools in servers.items():
            if not ident(server) or not isinstance(tools,list) or len(tools)>128 or not all(ident(t) for t in tools) or len(set(tools))!=len(tools): raise Invalid("invalid grants")
        result[row["id"]]=row
    return result

def view(row):
    ns=hashlib.sha256(json.dumps([row["id"],row["provider"],row["auth"],row["credential_ref"]],ensure_ascii=True,separators=(",",":")).encode()).hexdigest()[:32]
    return {"id":row["id"],"provider":row["provider"],"auth":row["auth"],"model":row["model"],"effort":row["effort"],"session_namespace":ns,"execution":"disabled","grant_servers":sorted(row["servers"])}

def _pin(row):
    return json.dumps([row["model"],row["effort"]],ensure_ascii=True,separators=(",",":"))

def _snapshot(grants):
    return json.dumps({s:sorted(ts) for s,ts in grants.items() if ts},sort_keys=True,separators=(",",":"))

def _identity(info):
    return info.st_dev, info.st_ino


def _regular(path):
    info = path.lstat()
    # Do not dereference links, reparse points, or aliases to another DB.
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    _state_require(stat.S_ISREG(info.st_mode) and not reparse and info.st_nlink == 1
                   and path.resolve(strict=True) == path)
    return info


def _no_sidecars(path):
    # This profile uses a rollback-journal DB. Never recover a stale/foreign
    # journal as part of deciding whether a file belongs to this application.
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise StateUnavailable("unavailable state")


def _schema(conn):
    _state_require(conn.execute("PRAGMA application_id").fetchone()[0] == STATE_APP
                   and conn.execute("PRAGMA user_version").fetchone()[0] == STATE_VERSION)
    _state_require(conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                                "ORDER BY type,name").fetchall() == STATE_OBJECTS)


def _header(path, info):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        _state_require(_identity(os.fstat(stream.fileno())) == _identity(info))
        header = stream.read(100)
    _state_require(len(header) == 100 and header[:16] == b"SQLite format 3\x00"
                   and header[18:20] == b"\x01\x01"  # not WAL format
                   and int.from_bytes(header[60:64], "big") == STATE_VERSION
                   and int.from_bytes(header[68:72], "big") == STATE_APP)


def _prepare_state(path, create):
    """Return canonical path and inode of new or verified local state.

    None means read of nonexistent state. Host must exclude concurrent path
    replacement and untrusted same-user processes; this is not an OS sandbox.
    """
    try:
        path = Path(path).absolute()
        _state_require(path.parent.resolve(strict=True) == path.parent
                       and path.parent.is_dir())
        _no_sidecars(path)
        try:
            info = _regular(path)
        except FileNotFoundError:
            if not create:
                return None
            # Reserve exactly a nonexistent regular file. Never initialize an
            # empty file from another application, and never truncate.
            flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
            fd = os.open(path, flags, 0o600)
            try:
                identity = _identity(os.fstat(fd))
            finally:
                os.close(fd)
            created = _regular(path)
            _state_require(_identity(created) == identity and created.st_size == 0)
            return path, identity, True
        _header(path, info)  # deny unmarked/legacy and non-SQLite before SQLite
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            _schema(conn)
        _state_require(_identity(_regular(path)) == _identity(info))
        _no_sidecars(path)
        return path, _identity(info), False
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        raise StateUnavailable("unavailable state") from exc


def selected(state, profiles, profile_id=None):
    if profile_id is not None and profile_id not in profiles: raise Invalid("unknown profile")
    prepared = _prepare_state(state, create=profile_id is not None)
    if prepared is None:
        return None
    state, identity, new = prepared
    try:
        _state_require(_identity(_regular(state)) == identity)
        _no_sidecars(state)
        # mode=rw is mandatory; a disappearing path must not create another DB.
        conn = sqlite3.connect(state.as_uri() + "?mode=rw", uri=True, timeout=3)
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        raise StateUnavailable("unavailable state") from exc
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            _state_require(_identity(_regular(state)) == identity)
            if new:
                _state_require(conn.execute("PRAGMA application_id").fetchone()[0] == 0
                               and conn.execute("PRAGMA user_version").fetchone()[0] == 0
                               and not conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone())
                conn.execute(STATE_SQL)
                conn.execute(f"PRAGMA application_id={STATE_APP}")
                conn.execute(f"PRAGMA user_version={STATE_VERSION}")
            _schema(conn)  # check again under the write lock; no ALTER or migration
            rows=conn.execute("SELECT slot,profile_id,namespace,mode_pin,grants_pin FROM selection LIMIT 2").fetchall()
            if len(rows)>1 or (rows and rows[0][0]!=1): raise Invalid("invalid selection state")
            if profile_id is not None:
                row=profiles[profile_id];v=view(row)
                conn.execute("INSERT INTO selection VALUES(1,?,?,?,?) ON CONFLICT(slot) DO UPDATE SET profile_id=excluded.profile_id,namespace=excluded.namespace,mode_pin=excluded.mode_pin,grants_pin=excluded.grants_pin",(profile_id,v["session_namespace"],_pin(row),_snapshot(row["servers"])))
                return row
            if not rows: return None
            _,key,ns,mode_pin,grants_pin=rows[0]
            if key not in profiles: raise Invalid("selected profile removed; reselect")
            row=profiles[key]
            if view(row)["session_namespace"]!=ns or _pin(row)!=mode_pin or not isinstance(grants_pin,str):
                raise Invalid("selected profile changed; reselect")
            old=json.loads(grants_pin,object_pairs_hook=distinct)
            if not isinstance(old,dict) or any(not ident(s) or not isinstance(ts,list) or not all(ident(t) for t in ts) for s,ts in old.items()): raise Invalid("invalid grant state")
            current={s:set(ts) for s,ts in row["servers"].items() if ts}
            if any(not ts.issubset(set(old.get(s,[]))) for s,ts in current.items()):
                raise Invalid("grant expansion requires reselect")
            conn.execute("UPDATE selection SET grants_pin=? WHERE slot=1",(_snapshot(row["servers"]),))
            return row
    finally:
        conn.close()

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--state",type=Path,required=True)
    sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("list")
    sub.add_parser("status")
    s=sub.add_parser("select"); s.add_argument("profile")
    c=sub.add_parser("check"); c.add_argument("server"); c.add_argument("tool")
    args=p.parse_args(argv)
    try:
        profiles=load_profiles(args.config)
        if args.action=="list": out=[view(profiles[k]) for k in sorted(profiles)]
        elif args.action=="select": out=view(selected(args.state,profiles,args.profile))
        else:
            row=selected(args.state,profiles)
            if args.action=="status": out=view(row) if row else None
            else:
                if not ident(args.server) or not ident(args.tool): raise Invalid("invalid capability")
                allowed=bool(row and args.tool in row["servers"].get(args.server,[]))
                out={"allowed":allowed,"executes":False,"execution":"disabled","reason":"offline plan only" if allowed else "not granted"}
        print(json.dumps(out,ensure_ascii=True,sort_keys=True))
        return 0
    except StateUnavailable:
        print("ERROR: state unowned, incompatible or unavailable; preserve it. For legacy/foreign state use a new separate --state filename, then select.",file=sys.stderr)
        return 2
    except (Invalid,OSError,UnicodeError,json.JSONDecodeError,sqlite3.Error,TypeError,RecursionError):
        print("ERROR: invalid configuration, selection or state",file=sys.stderr)
        return 2

if __name__=="__main__": raise SystemExit(main())

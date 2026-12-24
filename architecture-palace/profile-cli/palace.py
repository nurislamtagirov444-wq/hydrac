"""Architecture Palace offline profile and permission planning CLI.

This module never executes a tool, reads a secret or authenticates an account.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

IDENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z")
LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,127}\Z")
REF = re.compile(r"(none|env:[A-Z][A-Z0-9_]{0,79}|oauth:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63})\Z")
FIELDS = {"id","provider","auth","credential_ref","model","effort","servers"}

class Invalid(ValueError):
    pass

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

def selected(state, profiles, profile_id=None):
    if profile_id is not None and profile_id not in profiles: raise Invalid("unknown profile")
    conn=sqlite3.connect(state,timeout=3)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS selection (slot INTEGER PRIMARY KEY CHECK(slot=1), profile_id TEXT NOT NULL, namespace TEXT NOT NULL, mode_pin TEXT, grants_pin TEXT)")
            cols=conn.execute("PRAGMA table_info(selection)").fetchall()
            if [r[1] for r in cols] == ["slot","profile_id","namespace"] and cols[0][5]==1:
                conn.execute("ALTER TABLE selection ADD COLUMN mode_pin TEXT")
                conn.execute("ALTER TABLE selection ADD COLUMN grants_pin TEXT")
                cols=conn.execute("PRAGMA table_info(selection)").fetchall()
            if [r[1] for r in cols] != ["slot","profile_id","namespace","mode_pin","grants_pin"] or cols[0][5]!=1:
                raise Invalid("invalid state schema")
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
    except (Invalid,OSError,UnicodeError,json.JSONDecodeError,sqlite3.Error,TypeError,RecursionError):
        print("ERROR: invalid configuration, selection or state",file=sys.stderr)
        return 2

if __name__=="__main__": raise SystemExit(main())

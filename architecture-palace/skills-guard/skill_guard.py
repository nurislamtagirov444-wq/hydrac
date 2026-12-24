"""Offline data-only skill quarantine. No retrieval, tool grants or activation."""
import argparse
import base64
import binascii
import hashlib
import json
import os
import stat
import re
import sys
import unicodedata
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "skills" / "catalog.json"
CATALOG_BLOB = "7f5b16672a1ea30456ce306ed56e3fabfe04cc92"
REPO = r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*"
ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
H40, H64 = r"[0-9a-f]{40}", r"[0-9a-f]{64}"
LICENSES = {"MIT", "Apache-2.0", "BSD-3-Clause"}
MAX_INPUT = 2 * 1024 * 1024
MAX_BLOB = 256 * 1024
RISK = re.compile(
    r"\bignore\s+(?:all\s+)?(?:previous|prior|system|developer)\s+instructions\b|"
    r"\b(?:allowed[-_]tools|permissions?|capabilities|hooks)\s*:|"
    r"(?m:^\s*(?:#!|\x60{3}(?:sh|bash|powershell|python)\b))|"
    r"\b(?:subprocess|credential extraction)\b", re.I)


class Reject(ValueError):
    pass


def check(ok, code):
    if not ok:
        raise Reject(code)


def match(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value, re.ASCII) is not None


def fields(obj, names):
    check(type(obj) is dict and set(obj) == set(names.split()), "schema")


def objects(raw):
    check(type(raw) is bytes and len(raw) <= MAX_INPUT, "size")

    def unique(pairs):
        obj = {}
        for key, value in pairs:
            check(key not in obj, "duplicate-key")
            obj[key] = value
        return obj

    def constant(_):
        raise Reject("nonfinite")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)
    except (UnicodeError, RecursionError, ValueError) as err:
        if isinstance(err, Reject):
            raise
        raise Reject("invalid-json") from None


def blob(raw):
    # Existing immutable Git object identifier, not a substitute for review or SHA-256.
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def load_catalog(raw, pinned_blob=CATALOG_BLOB):
    check(blob(raw) == pinned_blob, "catalog-pin")
    obj = objects(raw)
    fields(obj, "schema scope installed sources candidates excluded gates")
    check(type(obj["schema"]) is int and obj["schema"] == 1
          and type(obj["installed"]) is int and obj["installed"] == 0
          and obj["scope"] == "static source discovery only", "catalog-policy")
    sources, candidates, locs = {}, {}, set()
    for row in obj["sources"]:
        fields(row, "repo commit license purpose disposition url")
        repo, pin = row["repo"], row["commit"]
        check(match(REPO, repo) and match(H40, pin) and repo.casefold() not in sources
              and row["url"] == f"https://github.com/{repo}/commit/{pin}"
              and row["disposition"] in ("REFERENCE", "REFERENCE_ONLY_REJECT_COPY"), "source")
        sources[repo.casefold()] = row
    for row in obj["candidates"]:
        fields(row, "repo commit path sha expected matched name hasDescription lines scriptReferences verified disposition url")
        name, repo, pin, path = (row[k] for k in ("name", "repo", "commit", "path"))
        check(match(ID, name) and match(REPO, repo) and match(H40, pin), "candidate-id")
        src = sources.get(repo.casefold())
        loc = (repo.casefold(), str(path).casefold())
        check(name not in candidates and loc not in locs, "duplicate-candidate")
        check(src and src["repo"] == repo and src["commit"] == pin and path == f"skills/{name}/SKILL.md"
              and row["url"] == f"https://github.com/{repo}/blob/{pin}/{path}", "candidate-source")
        check(match(H40, row["sha"]) and row["sha"] == row["expected"]
              and row["matched"] is True and row["hasDescription"] is True
              and type(row["scriptReferences"]) is int and row["scriptReferences"] >= 0
              and row["disposition"] == "QUARANTINE_REVIEW", "candidate-pin")
        candidates[name] = row
        locs.add(loc)
    for row in obj["excluded"]:
        fields(row, "id repo reason")
        check(match(ID, row["id"]) and row["id"] not in candidates
              and match(REPO, row["repo"]) and row["repo"].casefold() in sources, "excluded")
        candidates[row["id"]] = None
    return sources, candidates


def receipt(state, **details):
    return dict(state=state, installed=0, executed=0, granted_permissions=[], **details)


def inventory(cat):
    sources, ids = cat
    return receipt("CATALOG_ONLY", sources=len(sources),
                   quarantined=sum(row is not None for row in ids.values()),
                   excluded=sum(row is None for row in ids.values()))


def clean_path(value):
    return (match(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value)
            and all(part not in (".", "..") and not part.startswith(".") for part in value.split("/")))


def decode_data(value):
    check(type(value) is str and len(value) <= (MAX_BLOB + 2) // 3 * 4, "blob-size")
    try:
        raw = base64.b64decode(value, validate=True)
        text = raw.decode("utf-8")
    except (UnicodeError, ValueError, binascii.Error):
        raise Reject("invalid-text") from None
    check(0 < len(raw) <= MAX_BLOB and all(c in "\n\r\t" or unicodedata.category(c)[0] != "C"
                                            for c in text), "unsafe-text")
    check(not RISK.search(unicodedata.normalize("NFKC", text)), "unsafe-marker")
    return raw


def verify(cat, manifest_raw, payload_raw, reviewed_sha256):
    """Digest is supplied separately by the reviewer, never accepted from the packet."""
    check(match(H64, reviewed_sha256) and digest(manifest_raw) == reviewed_sha256, "review-pin")
    manifest = objects(manifest_raw)
    fields(manifest, "schema id repo commit permissions files")
    check(manifest["schema"] == "quarantine/1" and manifest["permissions"] == [], "permissions")
    name = manifest["id"]
    check(match(ID, name), "id")
    sources, ids = cat
    row = ids.get(name)
    check(row is not None and row["repo"] == manifest["repo"] and row["commit"] == manifest["commit"], "not-pinned")
    src = sources[row["repo"].casefold()]
    check(src["disposition"] == "REFERENCE", "copy-prohibited")
    check(row["scriptReferences"] == 0, "script-reference")
    payload = objects(payload_raw)
    check(type(payload) is dict and type(manifest["files"]) is list
          and 1 <= len(manifest["files"]) <= 64 and len(payload) == len(manifest["files"]), "inventory")
    # Keys describe inert bytes inside JSON; no paths from these records are ever opened.
    seen, material, licenses, docpaths = set(), {}, {}, set()
    folder = row["path"].rsplit("/", 1)[0] + "/"
    for entry in manifest["files"]:
        fields(entry, "path kind mode sha256 spdx license_path")
        path, kind = entry["path"], entry["kind"]
        check(clean_path(path) and len(path) <= 256 and path.casefold() not in seen and path in payload, "file-id")
        seen.add(path.casefold())
        check(entry["mode"] == "100644" and match(H64, entry["sha256"]), "file-mode-or-hash")
        check(type(entry["spdx"]) is str and entry["spdx"] in LICENSES, "file-license")
        if kind == "license":
            check(match(r"LICEN[SC]E(?:\.txt|\.md)?", path.split("/")[-1])
                  and entry["license_path"] == path, "license-evidence")
            licenses[path] = entry["spdx"]
        elif kind == "document":
            check(path.startswith(folder) and path.endswith(".md") and clean_path(entry["license_path"]), "not-document")
            docpaths.add(path)
        else:
            raise Reject("kind")
        raw = decode_data(payload[path])
        check(digest(raw) == entry["sha256"], "content-sha256")
        material[path] = raw
    check(set(material) == set(payload) and row["path"] in docpaths, "inventory-mismatch")
    for entry in manifest["files"]:
        if entry["kind"] == "document":
            check(licenses.get(entry["license_path"]) == entry["spdx"], "missing-file-license")
    check(blob(material[row["path"]]) == row["sha"], "catalog-blob")
    return receipt("INTEGRITY_CHECKED_QUARANTINED", candidate=name, files=len(material),
                   reviewed_manifest_sha256=reviewed_sha256)


def local_path(path, *, windows=None):
    """Narrow lexical policy before any filesystem call; not root confinement."""
    try:
        raw = os.fspath(path)
    except TypeError:
        raise Reject("unsafe-local-path") from None
    check(type(raw) is str and bool(raw) and all(32 <= ord(ch) != 127 for ch in raw),
          "unsafe-local-path")
    if windows is None:
        windows = os.name == "nt"
    if windows:
        normalized = raw.replace("/", "\\")
        check(not normalized.startswith("\\"), "unsafe-local-path")
        if re.match(r"[A-Za-z]:", normalized, re.ASCII):
            check(normalized[2:3] == "\\", "unsafe-local-path")
            normalized = normalized[3:]
        reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$"}
        for part in normalized.split("\\"):
            if part == ".":
                continue
            check(part not in ("", "..") and not part.endswith((".", " "))
                  and not any(ch in ':<>|?*"' for ch in part), "unsafe-local-path")
            stem = part.split(".", 1)[0].rstrip(" ").upper()
            check(stem not in reserved
                  and re.fullmatch(r"(?:COM|LPT)[0-9\u00b9\u00b2\u00b3]", stem) is None,
                  "unsafe-local-path")
    else:
        # POSIX local absolute paths are allowed, but network-style prefixes,
        # Windows path syntax, URI schemes and parent traversal are not.
        check(not raw.startswith("//") and "\\" not in raw and ":" not in raw
              and ".." not in raw.split("/"), "unsafe-local-path")
    return raw


def regular_local_metadata(st):
    # On Windows lstat exposes FILE_ATTRIBUTE_REPARSE_POINT for link-like
    # entries. Reject this bit even if the reported mode is regular.
    return (stat.S_ISREG(st.st_mode)
            and not (getattr(st, "st_file_attributes", 0)
                     & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
            and 0 <= st.st_size <= MAX_INPUT)


def same_file_observation(before, after):
    return (regular_local_metadata(after) and before.st_ino != 0
            and before.st_dev == after.st_dev and before.st_ino == after.st_ino
            and before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns)


def read_limited(path):
    path = local_path(path)
    try:
        before = os.lstat(path)
        check(regular_local_metadata(before), "not-regular-or-oversize")
        flags = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_CLOEXEC", 0))
        fd = os.open(path, flags)
        try:
            opened = os.fstat(fd)
            check(same_file_observation(before, opened), "file-changed")
            chunks, total = [], 0
            while True:
                # Request at most MAX_INPUT + 1 bytes in total, even if the
                # regular file grows after lstat/fstat.
                chunk = os.read(fd, min(65536, MAX_INPUT + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                check(total <= MAX_INPUT, "size")
                chunks.append(chunk)
            after = os.fstat(fd)
            check(same_file_observation(opened, after)
                  and total == after.st_size, "file-changed")
            return b"".join(chunks)
        finally:
            os.close(fd)
    except OSError:
        # Do not echo host paths or OS exception text.
        raise Reject("input-unavailable") from None


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("audit")
    p = sub.add_parser("verify")
    p.add_argument("manifest")
    p.add_argument("payload")
    p.add_argument("--reviewed-sha256", required=True)
    ns = parser.parse_args(args)
    try:
        cat = load_catalog(read_limited(CATALOG))
        out = inventory(cat) if ns.command == "audit" else verify(
            cat, read_limited(ns.manifest), read_limited(ns.payload), ns.reviewed_sha256)
    except Reject as err:
        out = receipt("REJECTED", reason=str(err))
    except OSError:
        out = receipt("REJECTED", reason="input-unavailable")
    print(json.dumps(out, sort_keys=True))
    return int(out["state"] == "REJECTED")


if __name__ == "__main__":
    sys.exit(main())

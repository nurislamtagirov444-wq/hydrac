"""Offline validation of dialogue and asset metadata under a stable root."""
import argparse
import ipaddress
import json
import math
import re
import stat
import sys
import unicodedata as ud
from pathlib import Path
from urllib.parse import urlsplit

BRANCHES = ("intro", "listen", "shelter", "win_listen", "win_shelter", "loss")
LIMIT = 1 << 20
DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]")
LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
BAD_INPUT = (OSError, ValueError, OverflowError, RuntimeError)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def unsafe(value):
    return any(ud.category(c) in ("Cc", "Cf", "Cs") for c in value)


def check_file(root, name, seen):
    if not text(name) or unsafe(name) or any(c in name for c in '<>:"\\|?*'):
        raise ValueError
    parts = name.split("/")
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        if not part or part.endswith((".", " ")) or DEVICE.fullmatch(stem):
            raise ValueError
    path = root
    for i, part in enumerate(parts):
        path = path / part
        info = path.lstat()
        kind = stat.S_ISREG if i == len(parts) - 1 else stat.S_ISDIR
        if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError
    path.resolve(strict=True).relative_to(root)
    keys = {ud.normalize("NFC", ud.normalize("NFC", name).casefold())}
    if info.st_ino:
        keys.add((info.st_dev, info.st_ino))
    if keys & seen:
        raise ValueError
    seen.update(keys)
    return path


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def finite(token):
    number = float(token)
    if not math.isfinite(number):
        raise ValueError
    return number


def read_object(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                     parse_constant=finite, parse_float=finite, parse_int=finite)
    if not isinstance(obj, dict):
        raise ValueError
    # Reject lone surrogates introduced by JSON escapes, including in extras.
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return obj


def valid_url(value):
    if not text(value) or unsafe(value) or re.search(r'[\s\\<>"{}|^]', value):
        return False
    if re.search(r"%(?![a-fA-F0-9]{2})", value):
        return False
    try:
        u = urlsplit(value)
        host = u.hostname
        if u.scheme not in ("http", "https") or not host or "@" in u.netloc:
            return False
        if u.netloc.endswith(":") or u.port == 0:
            return False
        if "[" in u.netloc:
            ipaddress.IPv6Address(host)
            return bool(re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", u.netloc))
        ascii_host = host.encode("idna").decode("ascii").removesuffix(".")
        if re.fullmatch(r"[0-9.]+", ascii_host):
            ipaddress.IPv4Address(ascii_host)
        return len(ascii_host) <= 253 and all(
            LABEL.fullmatch(label) for label in ascii_host.split("."))
    except BAD_INPUT:
        return False


def rows(obj, key, errors):
    items = obj.get(key)
    if not isinstance(items, list) or not items:
        errors.append(key + ": expected nonempty array")
        return
    for i, row in enumerate(items):
        tag = f"{key}[{i}]"
        if isinstance(row, dict):
            yield tag, row
        else:
            errors.append(tag + ": expected object")


def validate(root, dialogue, manifest):
    try:
        if not root:
            raise ValueError
        base = Path(root).resolve(strict=True)
        if not base.is_dir():
            raise ValueError
    except BAD_INPUT:
        return ["root: invalid directory"]

    errors, seen = [], set()
    for field, name in (("dialogue", dialogue), ("manifest", manifest)):
        try:
            path = check_file(base, name, seen)
        except BAD_INPUT:
            errors.append(field + ": invalid, missing or duplicate file")
            continue
        try:
            obj = read_object(path)
        except BAD_INPUT:
            errors.append(field + ": invalid or unreadable JSON object")
            continue
        if field == "dialogue":
            for key in BRANCHES:
                for tag, row in rows(obj, key, errors):
                    for prop in ("speaker", "text"):
                        if not text(row.get(prop)):
                            errors.append(f"{tag}.{prop}: expected nonblank string")
        else:
            for tag, row in rows(obj, "assets", errors):
                try:
                    check_file(base, row.get("path"), seen)
                except BAD_INPUT:
                    errors.append(tag + ".path: invalid, missing or duplicate file")
                if not text(row.get("license")):
                    errors.append(tag + ".license: expected nonblank string")
                if not valid_url(row.get("source_url")):
                    errors.append(tag + ".source_url: invalid HTTP(S) URL")
    return errors


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "validator.py: invalid arguments\n")


def main():
    parser = Parser(prog="validator.py", allow_abbrev=False)
    for key in ("root", "dialogue", "manifest"):
        parser.add_argument("--" + key, required=True, action="append")
    options = vars(parser.parse_args())
    if any(len(values) != 1 for values in options.values()):
        parser.error("duplicate option")
    errors = validate(**{key: values[0] for key, values in options.items()})
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())

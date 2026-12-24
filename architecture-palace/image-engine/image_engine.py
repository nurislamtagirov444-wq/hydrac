"""Fixture-only image dispatch gate; no network, credentials, bot signup, or paid fallback."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import sqlite3
import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Callable

MODEL = "@cf/black-forest-labs/flux-1-schnell"
BOT_OWNERS = MappingProxyType({
    "fixture-bot-1": "fixture-owner-a",
    "fixture-bot-2": "fixture-owner-a",
    "fixture-bot-3": "fixture-owner-b",
    "fixture-bot-4": "fixture-owner-b",
    "fixture-bot-5": "fixture-owner-c",
})
GLOBAL_CAP, OWNER_CAP = 3, 2
MAX_IMAGE = 2 * 1024 * 1024
MAX_B64 = 4 * ((MAX_IMAGE + 2) // 3)
MAX_SIDE = 2048
MAX_PIXELS = 2048 * 2048
PNG = b"\x89PNG\r\n\x1a\n"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)


class InvalidImage(ValueError):
    pass


def require(ok):
    if not ok:
        raise InvalidImage("invalid or unsupported image")


def dimensions(width, height):
    require(0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and width * height <= MAX_PIXELS)


def png_structure(data):
    pos, width, height, channels = 8, 0, 0, 0
    compressed = bytearray()
    ended_idat, seen_idat = False, False
    while pos < len(data):
        require(pos + 12 <= len(data))
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        end = pos + 8 + size
        require(end + 4 <= len(data))
        payload = data[pos + 8:end]
        require(zlib.crc32(kind + payload) == int.from_bytes(data[end:end + 4], "big"))
        if kind == b"IHDR":
            require(pos == 8 and size == 13)
            width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", payload)
            dimensions(width, height)
            # Deliberately support only non-interlaced RGB/RGBA 8-bit PNG.
            require(depth == 8 and color in (2, 6) and comp == filt == interlace == 0)
            channels = {2: 3, 6: 4}[color]
        elif kind == b"IDAT":
            require(channels and not ended_idat)
            seen_idat = True
            compressed.extend(payload)
        elif kind == b"IEND":
            require(seen_idat and size == 0 and end + 4 == len(data))
            stride = width * channels + 1
            expected = stride * height
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, expected + 1)
            except zlib.error:
                raise InvalidImage("invalid compression") from None
            require(len(pixels) == expected and decoder.eof and
                    not decoder.unused_data and not decoder.unconsumed_tail)
            require(all(pixels[i] <= 4 for i in range(0, expected, stride)))
            return
        else:
            # Unknown or ancillary chunks are rejected, including embedded text and profiles.
            raise InvalidImage("unsupported PNG chunk")
        if seen_idat and kind != b"IDAT":
            ended_idat = True
        pos = end + 4
    raise InvalidImage("missing IEND")


def jpeg_structure(data):
    pos, scanned, in_scan, scan_bytes, components = 2, False, False, 0, set()
    quant, huffman, quant_needed = set(), set(), set()
    while pos < len(data):
        if in_scan:
            mark_pos = data.find(b"\xff", pos)
            require(mark_pos >= 0)
            scan_bytes += mark_pos - pos
            pos = mark_pos
        require(data[pos] == 255)
        while pos < len(data) and data[pos] == 255:
            pos += 1
        require(pos < len(data))
        marker = data[pos]
        pos += 1
        if in_scan and marker == 0:
            scan_bytes += 1
            continue
        if in_scan and 0xD0 <= marker <= 0xD7:
            continue
        if in_scan:
            require(scan_bytes > 0)
            scanned = True
            in_scan = False
        if marker == 0xD9:
            require(components and scanned and quant_needed <= quant and huffman and pos == len(data))
            return
        # Supported frame/scan/table/application/comment markers only; no embedded nested SOI.
        require(marker in (0xC0, 0xC1, 0xC2, 0xC4, 0xDB, 0xDD, 0xDA, 0xFE)
                or 0xE0 <= marker <= 0xEF)
        require(pos + 2 <= len(data))
        size = int.from_bytes(data[pos:pos + 2], "big")
        require(size >= 2 and pos + size <= len(data))
        segment = data[pos + 2:pos + size]
        if marker in (0xC0, 0xC1, 0xC2):
            require(not components and len(segment) >= 6 and segment[0] == 8)
            height, width = struct.unpack(">HH", segment[1:5])
            dimensions(width, height)
            count = segment[5]
            require(count in (1, 3) and len(segment) == 6 + 3 * count)
            for i in range(count):
                cid, sample, table = segment[6 + 3*i:9 + 3*i]
                require(cid not in components and 1 <= sample >> 4 <= 4 and 1 <= sample & 15 <= 4 and table <= 3)
                components.add(cid)
                quant_needed.add(table)
        elif marker == 0xDB:
            require(bool(segment))
            i = 0
            while i < len(segment):
                precision, table_id = segment[i] >> 4, segment[i] & 15
                require(precision in (0, 1) and table_id <= 3)
                unit = 1 + precision
                end = i + 1 + 64 * unit
                require(end <= len(segment))
                require(all(int.from_bytes(segment[j:j+unit], "big") != 0
                            for j in range(i+1, end, unit)))
                quant.add(table_id)
                i = end
        elif marker == 0xC4:
            require(bool(segment))
            i = 0
            while i < len(segment):
                require(i + 17 <= len(segment))
                klass, table_id = segment[i] >> 4, segment[i] & 15
                require(klass in (0, 1) and table_id <= 3)
                counts = segment[i+1:i+17]
                total = sum(counts)
                end = i + 17 + total
                require(0 < total <= 256 and end <= len(segment))
                slots = 1
                for n in counts:
                    slots = slots * 2 - n
                    require(slots >= 0)
                require(len(set(segment[i+17:end])) == total)
                huffman.add((klass, table_id))
                i = end
        elif marker == 0xDD:
            require(len(segment) == 2)
        elif marker == 0xDA:
            require(components and segment and quant_needed <= quant and huffman)
            count = segment[0]
            require(1 <= count <= len(components) and len(segment) == 1 + 2 * count + 3)
            ids = segment[1:1 + 2 * count:2]
            require(len(set(ids)) == count and set(ids) <= components)
            # Progressive scans may use only one table class; require selected class plausibility.
            start, end, approximation = segment[-3:]
            require(0 <= start <= end <= 63 and approximation >> 4 <= 13 and approximation & 15 <= 13)
            for selector in segment[2:1 + 2 * count:2]:
                dc, ac = selector >> 4, selector & 15
                require(dc <= 3 and ac <= 3)
                if start == 0 and approximation >> 4 == 0:
                    require((0, dc) in huffman)
                if end > 0:
                    require((1, ac) in huffman)
            in_scan, scan_bytes = True, 0
        pos += size
    raise InvalidImage("missing JPEG EOI")


def validate_image(response):
    """Bounded structural checks, not a complete JPEG pixel decoder or content moderation."""
    require(type(response) is dict and set(response) == {"image"})
    value = response["image"]
    require(type(value) is str and 0 < len(value) <= MAX_B64 and value.isascii())
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise InvalidImage("invalid base64") from None
    require(0 < len(data) <= MAX_IMAGE and base64.b64encode(data).decode("ascii") == value)
    if data.startswith(PNG):
        png_structure(data)
        return "image/png", data
    if data.startswith(b"\xff\xd8"):
        jpeg_structure(data)
        return "image/jpeg", data
    raise InvalidImage("unexpected format")


@dataclass(frozen=True)
class Outcome:
    status: str
    mime: str | None = None
    image: bytes | None = None


SCHEMA = """
CREATE TABLE checkpoint(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    last_epoch INTEGER NOT NULL CHECK(last_epoch>=0)
);
INSERT INTO checkpoint VALUES(1,0);
CREATE TABLE attempts(
    request_id TEXT PRIMARY KEY NOT NULL,
    bot TEXT NOT NULL,
    owner TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    day INTEGER NOT NULL CHECK(day>=0),
    state TEXT NOT NULL CHECK(state IN ('UNKNOWN','VALIDATED')),
    UNIQUE(owner,fingerprint)
);
CREATE INDEX daily_attempts ON attempts(day,owner);
PRAGMA user_version=1;
"""


def _connect(path):
    # mode=rw is deliberate: missing or deleted ledgers cannot reset the daily allowance.
    db = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=rw", uri=True,
                         timeout=2, isolation_level=None)
    try:
        db.execute("PRAGMA synchronous=FULL")
    except sqlite3.Error:
        db.close()
        raise
    return db


def initialize(path):
    """Explicit one-time setup on a trusted local path. Existing paths are never reset."""
    with open(path, "xb"):
        pass
    db = _connect(path)
    try:
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
    finally:
        db.close()


class ImageGate:
    def __init__(self, path, transport: Callable, clock: Callable = lambda: int(time.time())):
        # Passing the callable is an internal fixture/test boundary, not a public request option.
        self._path, self._transport, self._clock = path, transport, clock

    def request(self, *, bot, authenticated_owner, request_id, prompt, steps=4):
        # The owner value must originate from a trusted identity adapter, not Telegram chat text.
        if (type(bot) is not str or type(authenticated_owner) is not str or
            bot not in BOT_OWNERS or BOT_OWNERS[bot] != authenticated_owner):
            return Outcome("IDENTITY_REJECTED")
        if (type(request_id) is not str or ID.fullmatch(request_id) is None or
            type(prompt) is not str or not 1 <= len(prompt) <= 1000 or
            not prompt.strip() or type(steps) is not int or not 1 <= steps <= 8):
            return Outcome("INPUT_REJECTED")
        try:
            if len(prompt.encode("utf-8")) > 1000:
                return Outcome("INPUT_REJECTED")
        except UnicodeError:
            return Outcome("INPUT_REJECTED")
        body = {"prompt": prompt, "steps": steps}
        fp = hashlib.sha256(json.dumps([MODEL, body], sort_keys=True, ensure_ascii=True,
                                       separators=(",", ":")).encode("ascii")).hexdigest()
        try:
            epoch = self._clock()
            if type(epoch) is not int or not 0 <= epoch < 2**63:
                return Outcome("CLOCK_REJECTED")
            day = epoch // 86400
        except Exception:
            return Outcome("CLOCK_REJECTED")
        db = None
        try:
            db = _connect(self._path)
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone() != (1,):
                return Outcome("LEDGER_REJECTED")
            checkpoint = db.execute("SELECT singleton,last_epoch FROM checkpoint").fetchall()
            if len(checkpoint) != 1 or checkpoint[0][0] != 1 or type(checkpoint[0][1]) is not int:
                return Outcome("LEDGER_REJECTED")
            if epoch < checkpoint[0][1]:
                return Outcome("CLOCK_REJECTED")
            db.execute("UPDATE checkpoint SET last_epoch=? WHERE singleton=1", (epoch,))
            old = db.execute("SELECT owner,bot,fingerprint,state FROM attempts WHERE request_id=?",
                             (request_id,)).fetchone()
            intent = db.execute("SELECT state FROM attempts WHERE owner=? AND fingerprint=?",
                                (authenticated_owner, fp)).fetchone()
            status = None
            if old:
                if old[:3] != (authenticated_owner, bot, fp):
                    status = "ID_CONFLICT"
                else:
                    status = "UNKNOWN_HOLD" if old[3] == "UNKNOWN" else "DUPLICATE"
            elif intent:
                status = "UNKNOWN_HOLD" if intent[0] == "UNKNOWN" else "DUPLICATE_INTENT"
            elif db.execute("SELECT 1 FROM attempts WHERE state='UNKNOWN' LIMIT 1").fetchone():
                status = "UNKNOWN_HOLD"
            elif db.execute("SELECT count(*) FROM attempts WHERE day=?", (day,)).fetchone()[0] >= GLOBAL_CAP:
                status = "SHARED_CAP"
            elif db.execute("SELECT count(*) FROM attempts WHERE day=? AND owner=?",
                            (day, authenticated_owner)).fetchone()[0] >= OWNER_CAP:
                status = "OWNER_CAP"
            if status:
                db.commit()
                return Outcome(status)
            # Consumes quota before transport, including failures and crashes. No automatic replay.
            db.execute("INSERT INTO attempts VALUES(?,?,?,?,?, 'UNKNOWN')",
                       (request_id, bot, authenticated_owner, fp, day))
            db.commit()
        except (sqlite3.Error, OSError):
            return Outcome("LEDGER_REJECTED")
        finally:
            if db is not None:
                db.close()
        try:
            # The only transport in shipped tests is an injected deterministic fake.
            mime, image = validate_image(self._transport(MODEL, body))
        except Exception:
            return Outcome("UNKNOWN_HOLD")
        db = None
        try:
            db = _connect(self._path)
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone() != (1,):
                return Outcome("UNKNOWN_HOLD")
            cursor = db.execute(
                "UPDATE attempts SET state='VALIDATED' WHERE request_id=? AND bot=? AND owner=? "
                "AND fingerprint=? AND day=? AND state='UNKNOWN'",
                (request_id, bot, authenticated_owner, fp, day))
            if cursor.rowcount != 1:
                return Outcome("UNKNOWN_HOLD")
            db.commit()
        except (sqlite3.Error, OSError):
            return Outcome("UNKNOWN_HOLD")
        finally:
            if db is not None:
                db.close()
        return Outcome("VALIDATED", mime, image)

"""Deterministic local fixtures only. No account IDs, real bots, network or credentials."""
import base64
import os
import sqlite3
from contextlib import closing
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path

import image_engine as e


def chunk(kind, raw):
    return struct.pack(">I", len(raw)) + kind + raw + struct.pack(">I", zlib.crc32(kind + raw))


def png(width=1, height=1, pixels=b"\0\x01\x02\x03"):
    return (e.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def segment(marker, data):
    return bytes([255, marker]) + struct.pack(">H", len(data) + 2) + data


def jpeg(width=1, height=1):
    # Minimal grayscale baseline fixture: one quantizer, one symbol per Huffman table.
    quant = segment(0xDB, b"\0" + b"\x01" * 64)
    dc = segment(0xC4, b"\0\x01" + b"\0" * 15 + b"\0")
    ac = segment(0xC4, b"\x10\x01" + b"\0" * 15 + b"\0")
    frame = segment(0xC0, b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\0")
    scan = segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
    return b"\xff\xd8" + quant + dc + ac + frame + scan + b"\x3f\xff\xd9"


def response(raw):
    return {"image": base64.b64encode(raw).decode("ascii")}


class ImageValidation(unittest.TestCase):
    def assert_invalid(self, raw):
        with self.assertRaises(e.InvalidImage):
            e.validate_image(response(raw))

    def test_jpeg_and_png(self):
        for mime, data in [("image/jpeg", jpeg()), ("image/png", png())]:
            with self.subTest(mime=mime):
                self.assertEqual(e.validate_image(response(data)), (mime, data))

    def test_base64_and_response_shape(self):
        bad = [{}, [], None, {"image": 42}, {"image": "   "},
               {"image": "Zg"}, {"image": "Zh=="}, {"image": "Zg==\n"},
               {"image": "Zg==", "other": 1}, {"image": "é"}]
        for x in bad:
            with self.subTest(x=x):
                with self.assertRaises(e.InvalidImage):
                    e.validate_image(x)

    def test_base64_size_limit(self):
        with self.assertRaises(e.InvalidImage):
            e.validate_image({"image": "A" * (e.MAX_B64 + 1)})

    def test_decoded_size_limit(self):
        self.assert_invalid(b"a" * (e.MAX_IMAGE + 1))

    def test_other_formats_and_polyglot_suffix(self):
        for data in [b"GIF89a", b"<svg></svg>", png() + b"x", jpeg() + b"x"]:
            with self.subTest(data=data[:8]):
                self.assert_invalid(data)

    def test_truncation(self):
        for data in [png(), jpeg()]:
            for n in (1, 2, 7, len(data)//2, len(data)-1):
                with self.subTest(n=n):
                    self.assert_invalid(data[:n])

    def test_png_bad_crc(self):
        broken = bytearray(png())
        broken[29] ^= 1
        self.assert_invalid(bytes(broken))

    def test_png_dimensions_and_oversized_decompression(self):
        self.assert_invalid(png(width=0))
        self.assert_invalid(png(width=e.MAX_SIDE + 1))
        self.assert_invalid(png(pixels=b"\0" * 100000))
        self.assert_invalid(png(pixels=b"\0"))
        self.assert_invalid(png(pixels=b"\x05\0\0\0"))

    def test_png_embedded_metadata(self):
        original = png()
        self.assert_invalid(original[:33] + chunk(b"tEXt", b"note\0fixture") + original[33:])

    def test_png_trailing_zlib_stream(self):
        sample = png()
        extra = chunk(b"IDAT", zlib.compress(b"\0\x01\x02\x03") + zlib.compress(b""))
        self.assert_invalid(sample[:33] + extra + chunk(b"IEND", b""))

    def test_jpeg_bad_dimension_or_frame(self):
        self.assert_invalid(jpeg(width=0))
        self.assert_invalid(jpeg(height=e.MAX_SIDE + 1))
        self.assert_invalid(b"\xff\xd8\xff\xd9")
        self.assert_invalid(jpeg().replace(b"\xff\xc0", b"\xff\xd8", 1))

    def test_jpeg_bad_tables_or_no_scan(self):
        orig = jpeg()
        self.assert_invalid(orig.replace(segment(0xDB, b"\0" + b"\x01"*64), segment(0xDB,b"\0"), 1))
        self.assert_invalid(orig.replace(b"\xff\xc4", b"\xff\x01", 1))
        self.assert_invalid(orig[:-3] + b"\xff\xd9")


class GateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "ledger.sqlite"
        e.initialize(self.path)
        self.epoch = 100 * 86400
        self.calls = []
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)

    def fake(self, model, body):
        self.calls.append((model, dict(body)))
        return response(jpeg())

    def request(self, number=1, bot=1, *, owner=None, prompt=None, **kw):
        alias = f"fixture-bot-{bot}"
        return self.gate.request(bot=alias,
            authenticated_owner=owner if owner is not None else e.BOT_OWNERS.get(alias, "fixture-owner-a"),
            request_id=f"request-{number:03}",
            prompt=prompt if prompt is not None else f"Original synthetic shape {number}", **kw)

    def test_fixture_roster_and_fixed_model(self):
        self.assertEqual(len(e.BOT_OWNERS), 5)
        out = self.request()
        self.assertEqual((out.status, out.mime, out.image), ("VALIDATED", "image/jpeg", jpeg()))
        self.assertEqual(self.calls, [(e.MODEL, {"prompt": "Original synthetic shape 1", "steps": 4})])
        with self.assertRaises(TypeError):
            self.request(model="paid-fallback")

    def test_identity_conflicts(self):
        self.assertEqual(self.request(owner="fixture-owner-z").status, "IDENTITY_REJECTED")
        self.assertEqual(self.request(bot=6).status, "IDENTITY_REJECTED")
        self.assertEqual(self.request(owner="fixture-owner-b").status, "IDENTITY_REJECTED")
        self.assertEqual(self.request(owner="FIXTURE-OWNER-A").status, "IDENTITY_REJECTED")
        self.assertEqual(self.calls, [])

    def test_bad_requests(self):
        for prompt in ("", " ", "x"*1001, "é"*501, "\ud800", 3):
            with self.subTest(prompt=repr(prompt)):
                self.assertEqual(self.request(prompt=prompt).status, "INPUT_REJECTED")
        for steps in (True, 0, 9, 2.5):
            self.assertEqual(self.request(steps=steps).status, "INPUT_REJECTED")
        self.assertEqual(self.gate.request(bot="fixture-bot-1", authenticated_owner="fixture-owner-a",
                                         request_id="x", prompt="X").status, "INPUT_REJECTED")
        self.assertEqual(self.calls, [])

    def test_steps_and_png(self):
        self.gate = e.ImageGate(self.path, lambda m,b: response(png()), lambda: self.epoch)
        out = self.request(steps=8)
        self.assertEqual((out.status, out.mime), ("VALIDATED", "image/png"))

    def test_duplicate_request(self):
        self.assertEqual(self.request().status, "VALIDATED")
        second = self.request()
        self.assertEqual((second.status, second.image, second.mime), ("DUPLICATE", None, None))
        self.assertEqual(len(self.calls), 1)

    def test_request_id_never_rebound(self):
        self.request()
        for bot in (2, 3):
            self.assertEqual(self.request(bot=bot).status, "ID_CONFLICT")
        self.assertEqual(self.request(prompt="Different").status, "ID_CONFLICT")
        self.assertEqual(self.request(steps=8).status, "ID_CONFLICT")
        self.assertEqual(len(self.calls), 1)

    def test_duplicate_intent_across_same_owner_bots(self):
        self.request(prompt="Shape")
        self.assertEqual(self.request(2, 2, prompt="Shape").status, "DUPLICATE_INTENT")
        self.assertEqual(len(self.calls), 1)

    def test_duplicate_intent_survives_day_boundary(self):
        self.request(prompt="Shape")
        self.epoch += 86400
        self.assertEqual(self.request(2, 1, prompt="Shape").status, "DUPLICATE_INTENT")
        self.assertEqual(len(self.calls), 1)

    def test_per_owner_cap_across_aliases(self):
        self.assertEqual(self.request(1,1).status, "VALIDATED")
        self.assertEqual(self.request(2,2).status, "VALIDATED")
        self.assertEqual(self.request(3,1).status, "OWNER_CAP")
        self.assertEqual(self.request(4,3).status, "VALIDATED")
        self.assertEqual(len(self.calls),3)

    def test_shared_daily_cap_across_owners(self):
        for number, bot in [(1,1),(2,3),(3,5)]:
            self.assertEqual(self.request(number,bot).status, "VALIDATED")
        for number, bot in [(4,2),(5,4)]:
            self.assertEqual(self.request(number,bot).status, "SHARED_CAP")
        self.assertEqual(len(self.calls),3)

    def test_new_day_is_utc_and_no_rollover_replay(self):
        for number, bot in [(1,1),(2,3),(3,5)]:
            self.request(number,bot)
        self.epoch += 86399
        self.assertEqual(self.request(4,2).status, "SHARED_CAP")
        self.epoch += 1
        self.assertEqual(self.request(4,2).status, "VALIDATED")
        self.assertEqual(self.request(1,1).status, "DUPLICATE")
        self.assertEqual(len(self.calls),4)

    def test_clock_rollback_persists(self):
        self.request()
        self.epoch += 86400
        self.request(2)
        self.epoch -= 1
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)
        self.assertEqual(self.request(3,3).status, "CLOCK_REJECTED")
        self.assertEqual(len(self.calls),2)

    def test_clock_invalid(self):
        self.epoch = True
        self.assertEqual(self.request().status, "CLOCK_REJECTED")
        self.epoch = -1
        self.assertEqual(self.request().status, "CLOCK_REJECTED")
        self.assertEqual(len(self.calls),0)

    def test_quota_visible_across_gate_instances(self):
        self.request()
        self.request(2,3)
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)
        self.assertEqual(self.request(3,5).status, "VALIDATED")
        self.assertEqual(self.request(4,2).status, "SHARED_CAP")
        self.assertEqual(len(self.calls),3)

    def test_unknown_timeout_freezes_all(self):
        def fail(m,b):
            self.calls.append((m,b))
            raise TimeoutError("fixture")
        self.gate = e.ImageGate(self.path, fail, lambda: self.epoch)
        self.assertEqual(self.request().status, "UNKNOWN_HOLD")
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)
        self.assertEqual(self.request().status, "UNKNOWN_HOLD")
        self.assertEqual(self.request(2,2,prompt="Original synthetic shape 1").status, "UNKNOWN_HOLD")
        self.epoch += 86400
        self.assertEqual(self.request(3,5).status, "UNKNOWN_HOLD")
        self.assertEqual(len(self.calls),1)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT state FROM attempts").fetchall(), [("UNKNOWN",)])

    def test_malformed_provider_response_stays_unknown(self):
        self.gate = e.ImageGate(self.path, lambda m,b: {"image": "garbage"}, lambda: self.epoch)
        self.assertEqual(self.request().status, "UNKNOWN_HOLD")
        self.assertEqual(self.request(2,5).status, "UNKNOWN_HOLD")

    def test_crash_after_arm_restart_holds(self):
        def crash(m,b):
            raise KeyboardInterrupt
        self.gate = e.ImageGate(self.path, crash, lambda: self.epoch)
        with self.assertRaises(KeyboardInterrupt):
            self.request()
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)
        self.assertEqual(self.request(2,5).status, "UNKNOWN_HOLD")
        self.assertEqual(self.calls, [])

    def test_pending_blocks_concurrent_dispatch(self):
        started, release = threading.Event(), threading.Event()
        results = []
        def block(m,b):
            self.calls.append((m,b))
            started.set()
            if not release.wait(5):
                raise TimeoutError
            return response(jpeg())
        first = e.ImageGate(self.path, block, lambda: self.epoch)
        thread = threading.Thread(target=lambda: results.append(first.request(
            bot="fixture-bot-1", authenticated_owner="fixture-owner-a",
            request_id="request-first", prompt="fixture")))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertEqual(self.request(2,5).status, "UNKNOWN_HOLD")
        finally:
            release.set()
            thread.join(5)
        self.assertEqual([x.status for x in results], ["VALIDATED"])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.request(2,5).status, "VALIDATED")

    def test_missing_ledger_does_not_create_new(self):
        missing = Path(self.dir.name) / "missing.sqlite"
        self.gate = e.ImageGate(missing, self.fake, lambda: self.epoch)
        self.assertEqual(self.request().status, "LEDGER_REJECTED")
        self.assertFalse(missing.exists())
        self.assertEqual(self.calls, [])

    def test_initialization_refuses_existing_ledger(self):
        self.request()
        with self.assertRaises(FileExistsError):
            e.initialize(self.path)
        self.assertEqual(self.request().status, "DUPLICATE")
        self.assertEqual(len(self.calls),1)

    def test_wrong_schema_fails_closed(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA user_version=2")
        self.assertEqual(self.request().status, "LEDGER_REJECTED")
        self.assertEqual(self.calls, [])

    def test_no_prompt_or_image_storage(self):
        secret_fixture = "fixture words not retained as plaintext"
        self.request(prompt=secret_fixture)
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute("SELECT * FROM attempts").fetchall()
        self.assertNotIn(secret_fixture, repr(rows))
        self.assertNotIn(jpeg(), self.path.read_bytes())

    def test_final_receipt_failure_is_not_replayed(self):
        def broken_receipt(m,b):
            self.calls.append((m,b))
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA user_version=2")
            return response(jpeg())
        self.gate = e.ImageGate(self.path, broken_receipt, lambda: self.epoch)
        out = self.request()
        self.assertEqual((out.status,out.image), ("UNKNOWN_HOLD",None))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA user_version=1")
        self.gate = e.ImageGate(self.path, self.fake, lambda: self.epoch)
        self.assertEqual(self.request(2,5).status, "UNKNOWN_HOLD")
        self.assertEqual(len(self.calls),1)


if __name__ == "__main__":
    unittest.main()

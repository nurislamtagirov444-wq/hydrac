import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pixel_stats import inspect_png

SIG = b'\x89PNG\r\n\x1a\n'
W, H = 16, 8


def chunk(tag, part):
    return struct.pack('>I', len(part)) + tag + part + struct.pack('>I', zlib.crc32(tag + part))


def header(w=W, h=H, kind=2):
    return SIG + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, kind, 0, 0, 0))


END = chunk(b'IEND', b'')
RAW = bytes(H * (1 + 3*W))
IDAT = chunk(b'IDAT', zlib.compress(RAW))


def image(pixel, mode=0):
    bpp = len(pixel(0, 0))
    prev = bytes(W*bpp)
    data = bytearray()
    for y in range(H):
        row = b''.join(bytes(pixel(x, y)) for x in range(W))
        data.append(mode)
        for i, value in enumerate(row):
            a = row[i-bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i-bpp] if i >= bpp else 0
            p = min((a, b, c), key=lambda v: abs(a+b-c-v))
            pred = (0, a, b, (a+b)//2, p)[mode]
            data.append((value-pred) & 255)
        prev = row
    return header(kind=2 if bpp == 3 else 6) + chunk(b'IDAT', zlib.compress(data)) + END


class PixelTests(unittest.TestCase):
    def read(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pixels.png'
            path.write_bytes(data)
            return inspect_png(path)

    def test_solid(self):
        data = image(lambda x, y: (12, 45, 90))
        stats = self.read(data)
        self.assertEqual(stats['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(stats['unique_colors'], 1)
        self.assertFalse(stats['nonblank'])

    def test_two_regions(self):
        data = image(lambda x, y: (240, 20, 0) if x < W//2 else (0, 20, 240))
        stats = self.read(data)
        self.assertEqual(stats['non_background_fraction'], 0.5)
        self.assertTrue(stats['nonblank'])

    def test_one_pixel(self):
        data = image(lambda x, y: (255, 0, 0) if x == y == 0 else (0, 0, 0))
        self.assertFalse(self.read(data)['nonblank'])

    def test_invisible(self):
        data = image(lambda x, y: (x*16, y*20, 90, 0))
        self.assertFalse(self.read(data)['nonblank'])

    def test_filters(self):
        def pixel(x, y):
            return (x*13, y*17, (x ^ y)*11, 255)
        base = self.read(image(pixel))
        self.assertTrue(base['nonblank'])
        for mode in range(1, 5):
            stats = self.read(image(pixel, mode))
            for key in base.keys() - {'bytes', 'sha256'}:
                self.assertEqual(stats[key], base[key])

    def test_overflow_short_truncated_and_extra_stream(self):
        stream = zlib.compress(RAW)
        for part in (zlib.compress(RAW*100), zlib.compress(RAW[:-1]),
                     stream[:-1], stream + stream, b'bad'):
            with self.assertRaises(ValueError):
                self.read(header() + chunk(b'IDAT', part) + END)

    def test_invalid_chunks(self):
        bad_crc = IDAT[:-1] + bytes([IDAT[-1] ^ 1])
        for chunks in (bad_crc, IDAT + chunk(b'ABCD', b''), IDAT + chunk(b'aBad', b''),
                       IDAT + chunk(b'tEXt', b'a\0b') + IDAT, IDAT + chunk(b'acTL', b''),
                       header()[8:] + IDAT, chunk(b'IDAT', zlib.compress(b'\5' + RAW[1:]))):
            with self.assertRaises(ValueError):
                self.read(header() + chunks + END)

    def test_size_and_end(self):
        for data in (header(999999, H) + IDAT + END, header() + IDAT + END[:-1],
                     header() + IDAT + END + b'x', header() + IDAT):
            with self.assertRaises(ValueError):
                self.read(data)

"""Bounded pixel check for noninterlaced RGB8 and RGBA8 PNGs."""
import hashlib
import struct
import zlib
from collections import Counter

MAX_BYTES = 20 * 1024 * 1024


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def decode(data):
    require(data.startswith(b'\x89PNG\r\n\x1a\n'), 'invalid PNG')
    pos = 8
    compressed = bytearray()
    seen = closed = palette = False
    for index in range(8192):
        require(pos + 12 <= len(data), 'missing or truncated chunk')
        size, tag = struct.unpack_from('>I4s', data, pos)
        end = pos + 8 + size
        require(end + 4 <= len(data), 'truncated chunk')
        require(tag.isalpha() and tag[2:3].isupper(), 'invalid chunk name')
        part = memoryview(data)[pos+8:end]
        crc, = struct.unpack_from('>I', data, end)
        require(zlib.crc32(part, zlib.crc32(tag)) == crc, 'CRC mismatch')
        pos = end + 4
        if index == 0:
            require(tag == b'IHDR' and size == 13, 'bad header')
            w, h, depth, kind, comp, mode, inter = struct.unpack('>IIBBBBB', part)
            require(0 < w <= 4096 and 0 < h <= 4096 and w*h <= 2073600, 'bad size')
            require(depth == 8 and kind in (2, 6) and not (comp or mode or inter),
                    'unsupported PNG format')
            bpp = 3 if kind == 2 else 4
        elif tag == b'IDAT':
            require(not closed, 'split IDAT')
            seen = True
            compressed.extend(part)
        elif tag == b'IEND':
            require(seen and not size and pos == len(data), 'bad IEND')
            break
        elif tag == b'PLTE':
            require(not (seen or palette) and 0 < size <= 768 and size % 3 == 0, 'bad palette')
            palette = True
        else:
            require(tag[:1].islower() and tag not in (b'tRNS', b'acTL', b'fcTL', b'fdAT'),
                    'unsupported chunk')
            closed = seen
    else:
        raise ValueError('too many chunks')
    expected = h * (1 + w*bpp)
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(compressed, expected + 1)
    except zlib.error as exc:
        raise ValueError('bad deflate stream') from exc
    require(len(raw) == expected and stream.eof and not stream.unused_data
            and not stream.unconsumed_tail, 'bad inflated length or stream')
    return w, h, bpp, raw


def paeth(a, b, c):
    p = a + b - c
    x, y, z = abs(p-a), abs(p-b), abs(p-c)
    return a if x <= y and x <= z else b if y <= z else c


def inspect_png(path):
    with open(path, 'rb') as f:
        data = f.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, 'PNG too large')
    w, h, bpp, raw = decode(data)
    stride = w*bpp
    prev = bytearray(stride)
    colors = bytearray(1 << 21)
    bins = Counter()
    visible = unique = 0
    low, high = 255, 0
    lo, hi = [255]*3, [0]*3
    for q in range(0, len(raw), stride+1):
        mode = raw[q]
        require(mode <= 4, 'invalid filter')
        row = bytearray(raw[q+1:q+1+stride])
        if mode:
            for i in range(stride):
                a = row[i-bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i-bpp] if i >= bpp else 0
                pred = a if mode == 1 else b if mode == 2 else (a+b)//2 if mode == 3 else paeth(a, b, c)
                row[i] = (row[i] + pred) & 255
        prev = row
        for i in range(0, stride, bpp):
            if bpp == 4 and row[i+3] < 128:
                continue
            r, g, b = row[i:i+3]
            visible += 1
            key = (r << 16) | (g << 8) | b
            idx, bit = key >> 3, 1 << (key & 7)
            if not colors[idx] & bit:
                colors[idx] |= bit
                unique += 1
            bins[r >> 3, g >> 3, b >> 3] += 1
            lum = (54*r + 183*g + 19*b + 128) >> 8
            low, high = min(low, lum), max(high, lum)
            for ch, v in enumerate((r, g, b)):
                lo[ch], hi[ch] = min(lo[ch], v), max(hi[ch], v)
    total = w*h
    other = visible - max(bins.values(), default=0)
    spread = max(b-a for a, b in zip(lo, hi)) if visible else 0
    return dict(width=w, height=h, bytes=len(data), visible_pixels=visible,
                unique_colors=unique, non_background_fraction=other/total,
                min_luma=low if visible else None, max_luma=high if visible else None,
                channel_spread=spread, sha256=hashlib.sha256(data).hexdigest(),
                nonblank=visible*10 >= total and other >= max(16, (total+99)//100) and spread >= 12)

"""LIVE01: three offline UX flows on a newly provisioned API 35 emulator.

Only synthetic input is used. No account, endpoint, token or model is configured.
These checks cover this viewport; they do not prove every label/font fits everywhere.
"""
import hashlib
import os
import re
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

PKG = "io.agentdesk.fx"
SERIAL = os.environ["ANDROID_SERIAL"]
ADB = os.environ["ADB"]
OUT = Path("screenshots")
TABS = ("Профили", "Запрос", "Журнал")
SAMPLE = "SSFX offline 2048"
DETAIL = f"Текст занимает {len(SAMPLE.encode('utf-8'))} байт UTF-8. Сетевых вызовов: 0. Это не ответ модели."
SIZE = (1080, 2100)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def adb(*args, raw=False):
    data = subprocess.check_output([ADB, "-s", SERIAL, *args], timeout=20)
    return data if raw else data.decode("utf-8", "strict")


def shell(*args):
    return adb("shell", *args).strip()


def snapshot():
    path = "/data/local/tmp/ssfx-live01.xml"
    shell("rm", "-f", path)
    shell("uiautomator", "dump", path)
    xml = ET.fromstring(adb("exec-out", "cat", path, raw=True))
    return [n.attrib for n in xml.iter("node") if n.get("package") == PKG]


def bounds(node):
    m = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
    return tuple(map(int, m.groups())) if m else (0, 0, 0, 0)


def find(*, rid=None, label=None, clickable=None, scroll=False):
    for attempt in range(5):
        for n in snapshot():
            x, y, X, Y = bounds(n)
            if (x < X and y < Y and (rid is None or n.get("resource-id") == rid)
                    and (label is None or n.get("text") == label)
                    and (clickable is None or n.get("clickable") == clickable)):
                return n
        if scroll and attempt >= 1:
            shell("input", "swipe", "540", "1470", "540", "770", "280")
        time.sleep(0.25)
    raise RuntimeError(f"Expected visible element: {rid or label}")


def tap(n):
    x, y, X, Y = bounds(n)
    shell("input", "tap", str((x + X) // 2), str((y + Y) // 2))
    time.sleep(0.4)


def tab(label):
    tap(find(label=label, clickable="true"))


def home():
    find(label="АВТОНОМНО")
    find(label="Шлюз не подключён")
    find(label="ПРОФИЛИ ШЛЮЗА   /   0", scroll=True)


def png_points(data, points):
    """Read actual RGB samples from Android's noninterlaced RGB(A) PNG; validate CRCs."""
    require(data[:8] == b"\x89PNG\r\n\x1a\n", "Not PNG")
    pos, compressed, bpp, end = 8, bytearray(), None, False
    while pos < len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        pos += 8
        block = data[pos:pos+length]
        pos += length
        crc, = struct.unpack_from(">I", data, pos)
        require(zlib.crc32(block, zlib.crc32(kind)) & 0xffffffff == crc, "PNG CRC")
        pos += 4
        if kind == b"IHDR":
            w, h, depth, typ, c, f, interlace = struct.unpack(">IIBBBBB", block)
            require((w, h) == SIZE and depth == 8 and typ in (2, 6)
                    and (c, f, interlace) == (0, 0, 0), "Unexpected emulator PNG layout")
            bpp = 3 if typ == 2 else 4
        elif kind == b"IDAT":
            compressed.extend(block)
        elif kind == b"IEND":
            end = True
            break
    require(end and pos == len(data) and bpp is not None, "Incomplete screencap")
    raw = zlib.decompress(compressed)
    stride = SIZE[0] * bpp
    require(len(raw) == (stride + 1) * SIZE[1], "Wrong raster length")
    # Reconstruct only as far as the rightmost requested x and lowest requested y.
    n = (max(x for x, _ in points) + 1) * bpp
    previous = bytearray(n)
    found = {}
    for y in range(max(y for _, y in points) + 1):
        offset = y * (stride + 1)
        mode = raw[offset]
        row = bytearray(raw[offset + 1:offset + 1 + n])
        if mode == 1:
            for i in range(bpp, n):
                row[i] = (row[i] + row[i-bpp]) & 255
        elif mode == 2:
            for i in range(n):
                row[i] = (row[i] + previous[i]) & 255
        elif mode in (3, 4):
            for i in range(n):
                a, b = row[i-bpp] if i >= bpp else 0, previous[i]
                if mode == 3:
                    predict = (a + b) // 2
                else:
                    c = previous[i-bpp] if i >= bpp else 0
                    p = a + b - c
                    pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
                    predict = a if pa <= pb and pa <= pc else b if pb <= pc else c
                row[i] = (row[i] + predict) & 255
        else:
            require(mode == 0, "Invalid PNG filter")
        for x, yy in points:
            if yy == y:
                found[(x, y)] = tuple(row[x*bpp:x*bpp+3])
        previous = row
    return found


def capture(filename, selected):
    nodes = snapshot()
    rects = []
    for label in TABS:
        matches = [n for n in nodes if n.get("text") == label and n.get("clickable") == "true"]
        require(len(matches) == 1, "Missing or duplicate tab: " + label)
        n = matches[0]
        require((n.get("selected") == "true") == (label == selected), "Wrong selected tab")
        x, y, X, Y = bounds(n)
        require(0 <= x < X <= SIZE[0] and 0 <= y < Y <= SIZE[1]
                and X-x >= 160 and Y-y >= 75, "Tab too small or outside viewport")
        rects.append((x, y, X, Y))
    require(all(a[2] <= b[0] and abs(a[1]-b[1]) <= 2 and abs(a[3]-b[3]) <= 2
                for a, b in zip(rects, rects[1:])), "Overlapping or misaligned tabs")
    points = [(x+(X-x)//8, (y+Y)//2) for x, y, X, Y in rects]
    data = adb("exec-out", "screencap", "-p", raw=True)
    (OUT/filename).write_bytes(data)  # Keep the actual graphic even if a visual check fails.
    colors = png_points(data, points)
    for label, p in zip(TABS, points):
        expected = (154, 240, 203) if label == selected else (26, 43, 49)
        require(max(abs(a-b) for a, b in zip(colors[p], expected)) <= 25,
                f"Tab fill mismatch: {label}: {colors[p]} (expected near {expected})")
    print(f"SCREEN {filename} {SIZE[0]}x{SIZE[1]} sha256={hashlib.sha256(data).hexdigest()} "
          f"tabs=inside/disjoint expected-rendered-fills selected={selected}", flush=True)


def main():
    require(Path(ADB).is_absolute() and SERIAL == "emulator-5554", "Explicit emulator/ADB required")
    require(shell("settings", "get", "global", "airplane_mode_on") == "1", "Airplane mode required")
    OUT.mkdir(exist_ok=True)
    home()
    capture("01-launch.png", TABS[0])
    print("PASS 1/3: installed app shows disconnected profiles, count=0", flush=True)

    tab("Запрос")
    prompt = find(rid=PKG+":id/fx_prompt", scroll=True)
    tap(prompt)
    shell("input", "text", SAMPLE.replace(" ", "%s"))
    require(find(rid=PKG+":id/fx_prompt").get("text") == SAMPLE, "Synthetic input mismatch")
    ime = shell("dumpsys", "input_method")
    if re.search(r"(?:mInputShown|mIsInputViewShown)=true", ime):
        shell("input", "keyevent", "KEYCODE_BACK")
    tap(find(rid=PKG+":id/fx_demo", scroll=True))
    result = find(rid=PKG+":id/fx_result", scroll=True)
    require(result.get("text") == DETAIL, "Exact offline journal entry mismatch")
    find(label="Черновик проверен")
    capture("02-demo.png", TABS[2])
    print(f"PASS 2/3: exact journal entry; UTF-8 bytes={len(SAMPLE.encode('utf-8'))}; "
          "UI reports zero network calls and explicitly not a model response", flush=True)

    shell("am", "force-stop", PKG)
    stopped = subprocess.run([ADB, "-s", SERIAL, "shell", "pidof", PKG],
                             capture_output=True, timeout=10)
    require(stopped.returncode == 1 and not stopped.stdout.strip(), "Process did not stop")
    shell("am", "start", "-W", "-n", PKG+"/.MainActivity")
    home()
    tap(find(label="Подключить шлюз", clickable="true"))
    cancel = find(rid="android:id/button2")
    require(cancel.get("text", "").casefold() == "отмена", "Cancel control label mismatch")
    tap(cancel)
    home()
    tab("Журнал")
    find(label="Здесь появятся результаты")
    require(all(n.get("resource-id") != PKG+":id/fx_result" for n in snapshot()),
            "Unexpected journal entry after force-stop/cancel")
    capture("03-restart-cancel.png", TABS[2])
    print("PASS 3/3: restarted disconnected, cancelled empty pairing; session journal empty", flush=True)


if __name__ == "__main__":
    main()

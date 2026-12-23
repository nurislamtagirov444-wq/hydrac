"""Android 15 offline end-to-end smoke: drive only our app, capture its rendered UI."""
import re
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PKG = "io.agentdesk.fx"
OUT = Path("screenshots")

def adb(*args, raw=False):
    data = subprocess.check_output(["adb", *args], timeout=18)
    return data if raw else data.decode("utf-8", "replace")

def nodes():
    # Give each accessibility snapshot a unique path, so a failed dump cannot return a stale tree.
    remote = "/sdcard/agentdesk-smoke.xml"
    adb("shell", "rm", "-f", remote)
    adb("shell", "uiautomator", "dump", remote)
    root = ET.fromstring(adb("exec-out", "cat", remote, raw=True))
    return [n.attrib for n in root.iter("node") if n.get("package") == PKG]

def visible(node):
    p = tuple(map(int, re.findall(r"-?\d+", node.get("bounds",""))))
    return len(p) == 4 and p[0] < p[2] and p[1] < p[3]

def find_id(key, scroll=False):
    for attempt in range(7):
        found = [n for n in nodes() if n.get("resource-id") == PKG + ":id/" + key and visible(n)]
        if found:
            return found[0]
        if scroll and attempt >= 1:
            adb("shell", "input", "swipe", "590", "1530", "590", "780", "350")
        time.sleep(0.35)
    raise RuntimeError("Not visible: " + key)

def tap(node):
    a,b,c,d = map(int,re.findall(r"-?\d+",node["bounds"]))
    adb("shell","input","tap",str((a+c)//2),str((b+d)//2))
    time.sleep(0.32)

def capture(name):
    data = adb("exec-out", "screencap", "-p", raw=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data)<3000:
        raise RuntimeError("Invalid screencap")
    width, height = struct.unpack(">II", data[16:24])
    if width<720 or height<1000:
        raise RuntimeError("Wrong screen resolution")
    (OUT/name).write_bytes(data)

OUT.mkdir(exist_ok=True)
tab = find_id("fx_tab_prompt")
capture("01-launch.png")
tap(tab)
prompt = find_id("fx_prompt", scroll=True)
tap(prompt)
adb("shell","input","text","Offline%ssmoke")
# Hiding a visible IME by back is fine; do not press back if the software IME is already hidden.
ime = adb("shell","dumpsys","input_method")
if re.search(r"(?:mInputShown|mIsInputViewShown)=true", ime):
    adb("shell","input","keyevent","KEYCODE_BACK")
    time.sleep(0.4)
tap(find_id("fx_demo", scroll=True))
# The output screen is reached only by completing the actual offline demo.
result = find_id("fx_result", scroll=True)
if "Сетевых вызовов: 0." not in result.get("text", ""):
    raise RuntimeError("Expected offline result with zero calls; got: " + result.get("text","")[:250])
capture("02-demo.png")
print("Installed APK launched; offline draft succeeded on Android 15. Two device screenshots saved.")

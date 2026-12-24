# Godot viewport smoke check

Use Linux, Python 3.10+ and a trusted Godot 4 executable. The script targets
Godot 4.7 APIs. Check the reported version for the actual runtime.

```sh
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 smoke.py --godot godot --renderer gl_compatibility --output-dir run1 --timeout 18
```

Use a new output directory with an existing parent each time. The default run
copies only the bundled 640x360 fixture and capture script into temporary storage.
Use a working X11 or Wayland display. Add `--xvfb` to request an installed
xvfb-run and Xvfb with X11. Software GL is acceptable. No headless fallback.
Use `--renderer mobile` to require Mobile with Vulkan on Linux.

To test your own scene, supply both `--project /path/to/disposable-copy` and
`--scene res://main.tscn`. Prepare imports first. The scene must have an active
root viewport Camera3D. Use only an authorized, trusted disposable copy.
Godot may execute project scripts, create caches and modify files. There is
no sandbox. Keep outputs outside the project. Logs can contain local paths.

Inspect result.json, version.log, capture.log and capture.png when available.
Exit 0 requires a successful engine exit, one matching capture marker after
three post-draw signals and a fresh nonblank PNG of matching dimensions.
Exit 1 indicates failure. Exit 2 indicates invalid arguments or output setup.
Version timeout is 8 seconds. Capture timeout is 1 to 120 seconds, default 30.
Each log is capped at 2 MiB.

The pixel check accepts noninterlaced RGB8/RGBA8 up to 20 MiB, 4096 per side
and 2073600 pixels. It requires 10% visible pixels (alpha >= 128), at least
1% of all pixels and at least 16 pixels visible outside the dominant 5-bit RGB
bin, and a channel range of at least 12. This heuristic can reject dark or
uniform scenes and accept noise. PASS establishes no visual quality, speed,
hardware acceleration, Android export or physical device result.

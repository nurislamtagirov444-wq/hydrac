# Original architectural prop kit

Generic, original source for a dark-fantasy 3D stair landing. No external
assets, textures, fonts, audio, downloads or add-on installation. No generated
GLBs are included or published. Blender 4.x with its bundled glTF exporter
is required for generation; the verifier uses Python 3 standard library.

| Output | Shape and principal materials | Nominal dimensions (metres) |
| --- | --- | --- |
| lantern.glb | Layered hex brass/iron housing, amber opaque core, six decorated ribs and a true hanging eye | 0.368 × ~0.32 × 0.601 |
| window.glb | Open arched insert, eleven wedge voussoirs, stepped sill, recessed slate reveal and iron tracery | 1.40 × 0.262 × 1.977 |
| railing.glb | Carved open balusters, profiled grip, octagonal posts and metal fasteners | 1.96 × 0.24 × 1.05 |

The Blender source is metric Z-up, width X, depth Y, face toward -Y, intended
ground at Z=0. The exporter evaluates bevels and bakes world transforms,
grounds the model, and places mesh objects under a named origin empty.
glTF usual Y-up conversion is performed by Blender; check orientation after
import into the target engine. Original flat PBR swatches are not texture
atlases; each mesh has its own UV islands, intended for later authored
materials if required. The amber core is opaque emissive, not a light source.

## Generate and inspect locally

Open a terminal in this directory, using an already installed Blender and
Python. Replace the executable path with the installed Blender path on
Windows if needed. The output directory must **not already exist** and its
parent must exist. Existing files are never overwritten; symlink/reparse
directories are refused. This is a trusted local-user tool, not a security
sandbox for concurrent hostile directory replacement.

```sh
blender -b --factory-startup --python-exit-code 1 --python generate_props.py -- --out-dir props-output
python3 verify_glb.py props-output/lantern.glb props-output/window.glb props-output/railing.glb
python3 -B -m unittest -v test_verify_glb.py
```

On Windows use the installed Python launcher (e.g. `py -3`) if appropriate;
no installation is implied. Blender exports each object set individually,
reports evaluated object/triangle/material counts and exact output SHA-256
and size. The verifier independently checks the generated triangle GLB
profile and prints JSON per file (mesh definitions, not scene-instance
counts). If generation fails, preserve the diagnostics, do not treat an
empty/partially written output directory as accepted; use a new directory
only after reviewing the failure. No file removal outside temporary staging.

## Integration and limits

Keep the kit outside the private game project until the integrator chooses
the needed files. Inspect them under the actual scene lighting and camera;
test import scale, origin, shadows, geometry, material separation, UVs and
the real silhouette. Separate mesh parts are retained for customization;
merge/instance and set mobile budgets only after measuring the target.
No collision shapes, LODs, animation, baked texture art, or physical Android
acceptance are included. Structural GLB PASS is not a render or visual
quality verdict; no test counts or visual claims without separate evidence.

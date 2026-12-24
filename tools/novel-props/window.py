"""Threaded arch: an original open stone-and-iron window insert.

Blender coordinates are metres; Z up, the principal face looks toward -Y.
The window has no opaque backing or glazing.  build() only adds geometry.
"""
from math import atan2, cos, hypot, pi, sin

from props_common import box, cylinder, mesh


_SPRING = 1.28


def _sector(name, a0, a1, ri, ro, front, back, segments, material, bevel):
    """Closed annular sector, subdivided along the curve; no filled arch fan."""
    verts = []
    for k in range(segments + 1):
        a = a0 + (a1 - a0) * k / segments
        for radius, y in ((ri, front), (ro, front), (ro, back), (ri, back)):
            verts.append((radius * cos(a), y, _SPRING + radius * sin(a)))
    faces = [(0, 3, 2, 1)]
    for k in range(segments):
        i, j = 4 * k, 4 * k + 4
        faces.extend(((i, i+1, j+1, j),             # front (-Y)
                      (i+3, j+3, j+2, i+2),         # back
                      (i+1, i+2, j+2, j+1),         # outer arc
                      (i, j, j+3, i+3)))             # reveal
    e = 4 * segments
    faces.append((e, e+1, e+2, e+3))
    return mesh(name, verts, faces, material, bevel=bevel)


def _reed(name, a, b, material):
    """Rectangular ironwork between two (x,z) endpoints in the opening."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    return box(name, ((a[0]+b[0])/2, .056, (a[1]+b[1])/2),
               (.023, .034, hypot(dx, dz) + .002), material,
               bevel=.0025, rotation=(0, atan2(dx, dz), 0))


def build(m):
    """Add one sill, segmented jambs, vaulted reveal and forked iron lattice."""
    stone, slate, iron, brass = (m[k] for k in ("stone", "slate", "iron", "brass"))

    # Two distinct drip edges; stepped depth and a readable underside.
    box("Window.SillFoot", (0, 0, .043), (1.34, .238, .086), slate, bevel=.009)
    box("Window.SillLip", (0, -.002, .108), (1.40, .262, .044), stone, bevel=.007)

    ri, ro, clear = .52, .67, .478
    h = (_SPRING - .130) / 4
    for side, sign in (("L", -1), ("R", 1)):
        for n in range(4):
            box(f"Window.Jamb.{side}.{n+1}", (sign*(ri+ro)/2, .008, .130+(n+.5)*h),
                (ro-ri, .180, h-.003), stone, bevel=.004)
        box(f"Window.Reveal.{side}", (sign*(ri+clear)/2, .0555, (.130+_SPRING)/2),
            (ri-clear, .099, _SPRING-.130), slate, bevel=.003)

    # Offset slate throat behind the projecting stone face. Actual open void.
    _sector("Window.Reveal.Arch", 0, pi, clear, ri, .006, .105, 36, slate, .002)
    blocks = 11
    for n in range(blocks):
        crown = n == blocks // 2
        a0 = pi*n/blocks + (.004 if n else 0)
        a1 = pi*(n+1)/blocks - (.004 if n+1 < blocks else 0)
        _sector(f"Window.Voussoir.{n+1:02d}", a0, a1, ri,
                .697 if crown else ro, -.105 if crown else -.082, .098,
                4, stone, .0045)

    # An eight-sided, inset-colour maker's boss on the keystone face.
    cylinder("Window.CrownBoss", (0, -.108, _SPRING+.611),
             .032, .014, brass, vertices=8, rotation=(pi/2, 0, 0))

    # Reed-like symmetric tracery; the negative space remains the main feature.
    _reed("Window.Stem", (0, .130), (0, 1.10), iron)
    _reed("Window.CrownStem", (0, 1.51), (0, _SPRING+clear), iron)
    for side, sign in (("L", -1), ("R", 1)):
        _reed(f"Window.LozengeLower.{side}", (0, 1.10), (sign*.098, 1.31), iron)
        _reed(f"Window.LozengeUpper.{side}", (sign*.098, 1.31), (0, 1.51), iron)
        _reed(f"Window.ForkFoot.{side}", (sign*.255, .130), (sign*.255, .898), iron)
        _reed(f"Window.ForkShoulder.{side}", (sign*.255, .898), (sign*.098, 1.31), iron)
    # A horizontal tie reaches both masonry anchors; offset to avoid z-fighting.
    box("Window.Tie", (0, .033, .678), (2*clear+.012, .015, .023), iron, bevel=.002)
    for i, x in enumerate((-.255, 0, .255), 1):
        cylinder(f"Window.TieStud.{i}", (x, .024, .678), .018, .008,
                 brass, vertices=8, rotation=(pi/2, 0, 0))

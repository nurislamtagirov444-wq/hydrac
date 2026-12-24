"""Original wall-stair guardrail. Metric, Z up; decorated face looks toward -Y.

build() only creates geometry; caller owns materials, scene, naming scope and export.
"""
from math import pi

from props_common import box, cylinder, mesh


def _octagon(wx, wy):
    # Square post with hand-cut arrises, not an eight-sided round column.
    a = min(wx, wy) * 0.32
    return [(-wx + a, -wy), (wx - a, -wy), (wx, -wy + a),
            (wx, wy - a), (wx - a, wy), (-wx + a, wy),
            (-wx, wy - a), (-wx, -wy + a)]


def _newel(name, x, material):
    # Successive octagonal shoulders cut into the timber at the collar and neck.
    rings = [(0.088, .069, .074), (.161, .074, .080), (.188, .064, .071),
             (.230, .066, .073), (.262, .054, .061), (.290, .060, .066),
             (.733, .065, .071), (.767, .055, .061), (.801, .055, .061),
             (.838, .071, .078), (.872, .073, .080), (.896, .066, .072),
             (.984, .075, .082)]
    verts = [(x + dx, dy, z) for z, wx, wy in rings for dx, dy in _octagon(wx, wy)]
    faces = [tuple(reversed(range(8)))]
    for j in range(len(rings) - 1):
        for i in range(8):
            k = j * 8 + i
            n = j * 8 + (i + 1) % 8
            faces.append((k, n, n + 8, k + 8))
    faces.append(tuple(range(len(verts) - 8, len(verts))))
    mesh(name, verts, faces, material, bevel=.0015)


def _handrail(material):
    # Cross section runs in Y/Z; thumb rail has a broad crown and two undercuts.
    profile = [(-.050, .912), (.050, .912), (.050, .926),
               (.065, .934), (.067, .961), (.051, .978),
               (.035, .983), (-.035, .983), (-.051, .978),
               (-.067, .961), (-.065, .934), (-.050, .926)]
    n = len(profile)
    v = [(x, y, z) for x in (-.870, .870) for y, z in profile]
    f = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    f += [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
    mesh("Rail_CrownedGrip", v, f, material, bevel=.0025)


def _carved_blade(name, x, width, mid, material):
    # A fully open pierced lozenge. Separate outer, inner and return faces
    # keep the aperture real in side views; neither a texture nor a solid slab.
    outline = [(-.52, .194), (.52, .194), (.48, .307), (1.0, mid),
               (.56, .775), (.43, .909), (-.43, .909),
               (-.56, .775), (-1.0, mid), (-.48, .307)]
    aperture = [(-.070, .329), (.070, .329), (.125, .349), (.59, mid),
                (.145, .733), (.064, .755), (-.064, .755),
                (-.145, .733), (-.59, mid), (-.125, .349)]
    n = len(outline)
    v = [(x + dx * width, y, z) for y in (-.023, .023)
         for loop in (outline, aperture) for dx, z in loop]
    f = []
    for i in range(n):
        k = (i + 1) % n
        f.extend([(i, k, n + k, n + i),
                  (2*n+i, 3*n+i, 3*n+k, 2*n+k),
                  (i, 2*n+i, 2*n+k, k),
                  (n+i, n+k, 3*n+k, 3*n+i)])
    mesh(name, v, f, material, bevel=.0015)


def build(m):
    """Build one 1.96 m bay, 0.24 m deep; highest point 1.05 m."""
    for side, x in (("L", -.870), ("R", .870)):
        prefix = "Rail_" + side
        box(prefix + "_Foot", (x, 0, .036), (.220, .240, .072), m["slate"], bevel=.008)
        box(prefix + "_Socket", (x, 0, .092), (.178, .194, .065), m["iron"], bevel=.005)
        _newel(prefix + "_CarvedNewel", x, m["wood"])
        box(prefix + "_BrassFerrule", (x, 0, .785), (.125, .138, .023), m["brass"], bevel=.003)
        box(prefix + "_CapSeat", (x, 0, .987), (.187, .199, .036), m["iron"], bevel=.006)
        box(prefix + "_Crown", (x, 0, 1.020), (.158, .170, .060), m["wood"], bevel=.012)
        for j, dx in enumerate((-.051, .051)):
            cylinder(prefix + "_SocketPin_" + str(j), (x + dx, -.098, .093),
                     .009, .008, m["brass"], vertices=10, rotation=(pi/2, 0, 0))

    box("Rail_Sill", (0, 0, .177), (1.742, .105, .062), m["wood"], bevel=.007)
    box("Rail_SillLip", (0, 0, .148), (1.742, .107, .014), m["iron"], bevel=.003)
    box("Rail_Header", (0, 0, .903), (1.742, .100, .040), m["iron"], bevel=.004)
    _handrail(m["wood"])
    # The alternating rise echoes a worn cadence of steps; both ends meet solids.
    for i, x in enumerate((-.64, -.32, 0., .32, .64)):
        width = (.097, .082, .110, .082, .097)[i]
        mid = (.501, .541, .570, .541, .501)[i]
        label = "Rail_Blade_" + str(i + 1)
        _carved_blade(label, x, width, mid, m["wood"])
        for j, z in enumerate((.256, .832)):
            cylinder(label + "_FaceStud_" + str(j), (x, -.024, z),
                     .010 if j == 0 else .008, .006, m["brass"],
                     vertices=8, rotation=(pi/2, 0, 0))

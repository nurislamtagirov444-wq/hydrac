"""The Folded Measure: original hexagonal brass lantern, in metres (Z up)."""
from math import cos, pi, sin

from props_common import cylinder, mesh


def _skin(name, rings, material, bevel):
    """Cap and connect CCW, equally sized horizontal rings, ordered bottom-up."""
    n = len(rings[0])
    verts = [pt for ring in rings for pt in ring]
    faces = [tuple(reversed(range(n)))]
    for level in range(len(rings) - 1):
        a = n * level
        for i in range(n):
            j = (i + 1) % n
            faces.append((a+i, a+j, a+n+j, a+n+i))
    a = len(verts) - n
    faces.append(tuple(range(a, a+n)))
    return mesh(name, verts, faces, material, bevel=bevel)


def _hex(name, profile, material, bevel):
    angles = [i*pi/3 for i in range(6)]
    rings = [[(r*cos(t), r*sin(t), z) for t in angles] for z, r in profile]
    return _skin(name, rings, material, bevel)


def _rib(index, material):
    angle = index*pi/3
    nx, ny = cos(angle), sin(angle)
    rings = []
    # Each structural corner follows the shoulders of the amber centre.
    for z, r in ((.100, .138), (.146, .161), (.361, .161), (.390, .146)):
        ring = []
        for radial, tangent in ((-.010, -.006), (.010, -.006),
                                (.010, .006), (-.010, .006)):
            ring.append(((r+radial)*nx-tangent*ny,
                         (r+radial)*ny+tangent*nx, z))
        rings.append(ring)
    _skin("Lamp_CornerReed_%02d" % index, rings, material, .0014)


def _measure(index, material):
    # A shallow folded brass reading-mark spans the two cage corners.
    # Tangent x height is CCW in the outward-facing panel coordinate frame.
    angle = (index+.5)*pi/3
    nx, ny = cos(angle), sin(angle)
    outline = [(-.079, .268), (-.040, .210), (0, .234), (.040, .210),
               (.079, .268), (.079, .279), (.038, .222), (0, .247),
               (-.038, .222), (-.079, .279)]
    n = len(outline)
    verts = [(d*nx-u*ny, d*ny+u*nx, z)
             for d in (.135, .140) for u, z in outline]
    faces = [tuple(reversed(range(n))), tuple(range(n, 2*n))]
    for i in range(n):
        j = (i+1) % n
        faces.append((i, j, n+j, n+i))
    mesh("Lamp_FoldedMeasure_%02d" % index, verts, faces, material, bevel=.0008)


def _handle(material):
    # Through-hole, not an alpha card. Front faces point towards -Y.
    n = 20
    verts = [(r*cos(2*pi*i/n), y, .528+r*sin(2*pi*i/n))
             for y, r in ((-.008, .073), (-.008, .055),
                          (.008, .073), (.008, .055))
             for i in range(n)]
    faces = []
    for i in range(n):
        j = (i+1) % n
        faces += [(i, j, n+j, n+i), (2*n+i, 3*n+i, 3*n+j, 2*n+j),
                  (i, 2*n+i, 2*n+j, j), (n+i, n+j, 3*n+j, 3*n+i)]
    mesh("Lamp_SuspensionEye", verts, faces, material, bevel=.0015)


def build(m):
    """Create one grounded 0.368 m wide by 0.601 m tall decorative prop."""
    brass, iron, amber = m["brass"], m["iron"], m["amber"]
    _hex("Lamp_IronFoot", ((0, .145), (.009, .160), (.022, .160),
                          (.034, .148)), iron, .0015)
    _hex("Lamp_BrassPlinth", ((.031, .147), (.043, .172), (.051, .172),
                             (.063, .139), (.088, .134), (.105, .156),
                             (.114, .156)), brass, .0016)
    _hex("Lamp_PlatformBinding", ((.067, .140), (.071, .143), (.078, .143),
                                 (.082, .138)), iron, .0008)
    _hex("Lamp_HoneyCore", ((.109, .121), (.149, .151), (.355, .151),
                           (.388, .132)), amber, .0015)
    for i in range(6):
        _rib(i, brass)
        _measure(i, brass)
    _hex("Lamp_OverhangingHood", ((.383, .145), (.394, .184), (.401, .184),
                                 (.407, .167), (.441, .087), (.446, .083)),
         brass, .0018)
    _hex("Lamp_DarkCrown", ((.441, .082), (.450, .086), (.458, .055),
                            (.466, .040)), iron, .001)
    _hex("Lamp_EyeMount", ((.463, .040), (.470, .046), (.479, .035)),
         brass, .001)
    _handle(brass)
    cylinder("Lamp_EyePin", (0, 0, .470), .011, .082, iron, vertices=12,
             rotation=(pi/2, 0, 0))

"""Original Z-up mesh primitives for a background Blender 4.x session.

Builders link new objects directly to the active scene's root collection. They do
not invoke operators, change selection, modify existing objects, or apply a
non-uniform object scale. Angles are radians; dimensions are in scene units.
"""
import math

import bmesh
import bpy
from mathutils import Vector


def _triple(value):
    out = tuple(float(v) for v in value)
    if len(out) != 3 or not all(math.isfinite(v) for v in out):
        raise ValueError("expected three finite coordinates")
    return out


def _atlas(data):
    """Separate planar islands for hard-surface faces, with a small gutter.

    Project in each face plane (not world XY). Use a common scale within this
    mesh so neighbouring faces retain matching texel density. Bevel evaluation
    transports these loop UVs to the generated edge ribbons.
    """
    charts = []
    longest = 0.0
    axes = (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
    for face in data.polygons:
        n = face.normal.normalized()
        if n.length_squared < 0.5:
            raise ValueError("zero-area face")
        axis = min(axes, key=lambda a: abs(a.dot(n)))
        u = (axis - n * axis.dot(n)).normalized()
        v = n.cross(u)
        loops = list(face.loop_indices)
        coords = [data.vertices[data.loops[i].vertex_index].co for i in loops]
        pairs = [(point.dot(u), point.dot(v)) for point in coords]
        xs, ys = zip(*pairs)
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        longest = max(longest, max(xs) - min(xs), max(ys) - min(ys))
        charts.append((loops, pairs, cx, cy))
    if not charts or longest <= 0.0:
        raise ValueError("mesh requires nonempty faces")
    grid = math.ceil(math.sqrt(len(charts)))
    k = 0.94 / (grid * longest)
    layer = data.uv_layers.new(name="UVMap")
    for i, (loops, pairs, cx, cy) in enumerate(charts):
        ox = (i % grid + 0.5) / grid
        oy = (i // grid + 0.5) / grid
        for loop, (x, y) in zip(loops, pairs):
            layer.data[loop].uv = (ox + k * (x - cx), oy + k * (y - cy))


def _build(name, verts, faces, material, bevel, unwrap):
    bevel = float(bevel)
    if not math.isfinite(bevel) or bevel < 0:
        raise ValueError("bevel must be finite and nonnegative")
    data = bpy.data.meshes.new(name + "_Mesh")
    obj = None
    try:
        data.from_pydata([_triple(v) for v in verts], [], faces)
        data.update()
        if data.validate():
            raise ValueError(name + ": invalid input geometry")
        bm = bmesh.new()
        try:
            bm.from_mesh(data)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            bm.normal_update()
            bm.to_mesh(data)
        finally:
            bm.free()
        data.update()
        unwrap(data)
        data.materials.append(material)
        obj = bpy.data.objects.new(name, data)
        bpy.context.scene.collection.objects.link(obj)
        if bevel:
            edge = obj.modifiers.new("Edge highlights", "BEVEL")
            edge.limit_method = "ANGLE"
            edge.angle_limit = math.radians(30)
            edge.width = bevel
            edge.segments = 2
            edge.use_clamp_overlap = True
        return obj
    except Exception:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if data.users == 0:
            bpy.data.meshes.remove(data)
        raise


def mesh(name, verts, faces, material, bevel=0.0):
    """Closed hard-surface volume from local XYZ vertices and polygon loops."""
    return _build(name, verts, faces, material, bevel, _atlas)


def box(name, center, size, material, bevel=0.0, rotation=(0, 0, 0)):
    center, size, rotation = map(_triple, (center, size, rotation))
    if min(size) <= 0:
        raise ValueError("box dimensions must be positive")
    x, y, z = (s / 2.0 for s in size)
    verts = [(-x,-y,-z), (x,-y,-z), (x,y,-z), (-x,y,-z),
             (-x,-y,z), (x,-y,z), (x,y,z), (-x,y,z)]
    faces = [(3,2,1,0), (4,5,6,7), (0,1,5,4), (1,2,6,5),
             (2,3,7,6), (3,0,4,7)]
    obj = mesh(name, verts, faces, material, bevel)
    obj.location, obj.rotation_euler = center, rotation
    return obj


def cylinder(name, center, radius, depth, material, vertices=24, rotation=(0, 0, 0)):
    center, rotation = map(_triple, (center, rotation))
    radius, depth = float(radius), float(depth)
    if not all(math.isfinite(v) and v > 0 for v in (radius, depth)):
        raise ValueError("cylinder radius and depth must be positive")
    if type(vertices) is not int or not 3 <= vertices <= 512:
        raise ValueError("expected 3..512 cylinder sides")
    ring = [(radius * math.cos(math.tau * i / vertices),
             radius * math.sin(math.tau * i / vertices)) for i in range(vertices)]
    verts = [(x,y,z) for z in (-depth / 2, depth / 2) for x,y in ring]
    faces = [tuple(reversed(range(vertices))), tuple(range(vertices, 2 * vertices))]
    for i in range(vertices):
        j = (i + 1) % vertices
        faces.append((i, j, j + vertices, i + vertices))

    def unwrap(data):
        # A continuous side strip with one seam, plus two separate cap disks.
        span = math.tau * radius
        gap = 0.02 * radius
        width = max(span, 4 * radius + gap)
        height = depth + 2 * radius + gap
        k = 0.96 / max(width, height)
        ox, oy = (1 - k * width) / 2, (1 - k * height) / 2
        layer = data.uv_layers.new(name="UVMap")
        for face in data.polygons:
            loops = list(face.loop_indices)
            points = [data.vertices[data.loops[i].vertex_index].co for i in loops]
            if abs(face.normal.z) > 0.9:
                top = face.normal.z > 0.0
                cx = radius if top else 3 * radius + gap
                coords = [(cx + (p.x if top else -p.x), depth + gap + radius + p.y)
                          for p in points]
            else:
                us = [(math.atan2(p.y, p.x) / math.tau) % 1.0 for p in points]
                if max(us) - min(us) > 0.5:
                    us = [u + 1.0 if u < 0.5 else u for u in us]
                coords = [(u * span, p.z + depth / 2) for u, p in zip(us, points)]
            for i, (x, y) in zip(loops, coords):
                layer.data[i].uv = (ox + k * x, oy + k * y)

    edge = min(0.035 * radius, 0.12 * depth)
    obj = _build(name, verts, faces, material, edge, unwrap)
    obj.location, obj.rotation_euler = center, rotation
    return obj

"""Offline Blender 4.x prop exporter for Blender 4.x (Linux and Windows)."""
import argparse
import hashlib
import importlib
import json
import stat
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

PROPS = ("lantern", "window", "railing")
PALETTE = {
    "brass": ((0.43, 0.225, 0.065), 0.82, 0.34),
    "iron":  ((0.048, 0.057, 0.072), 0.78, 0.47),
    "amber": ((0.95, 0.32, 0.044), 0.00, 0.37),
    "slate": ((0.092, 0.127, 0.182), 0.00, 0.74),
    "stone": ((0.31, 0.285, 0.237), 0.00, 0.81),
    "wood":  ((0.19, 0.078, 0.033), 0.00, 0.64),
}


def checked_dir(path):
    """Refuse symlinks/reparse points in the existing directory chain."""
    for entry in (path, *path.parents):
        info = entry.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & 0x400):
            raise ValueError(f"Unsafe output directory component: {entry.name}")


def open_output(raw):
    path = Path(raw)
    if not path.name or ".." in path.parts:
        raise ValueError("Expected an explicit new output directory")
    path = path.absolute()
    checked_dir(path.parent)
    # New directory only: never replace an existing output or user directory.
    path.mkdir(mode=0o755, exist_ok=False)
    checked_dir(path)
    return path


def materials():
    result = {}
    for name, (rgb, metal, rough) in PALETTE.items():
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        mat.diffuse_color = (*rgb, 1.0)
        inputs = mat.node_tree.nodes.get("Principled BSDF").inputs
        inputs["Base Color"].default_value = (*rgb, 1.0)
        inputs["Metallic"].default_value = metal
        inputs["Roughness"].default_value = rough
        inputs["Alpha"].default_value = 1.0
        if name == "amber":
            inputs["Emission Color"].default_value = (1.0, 0.29, 0.035, 1.0)
            inputs["Emission Strength"].default_value = 0.65
        result[name] = mat
    return result


def ensure_uv(mesh):
    if mesh.uv_layers:
        return
    uv = mesh.uv_layers.new(name="UVMap")
    for face in mesh.polygons:
        axis = max(range(3), key=lambda i: abs(face.normal[i]))
        a, b = ((1, 2), (0, 2), (0, 1))[axis]
        for index in face.loop_indices:
            co = mesh.vertices[mesh.loops[index].vertex_index].co
            uv.data[index].uv = (co[a], co[b])


def bake(name):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    originals = list(bpy.context.scene.objects)
    meshes = []
    for obj in originals:
        if obj.type == "EMPTY":
            continue
        if obj.type not in {"MESH", "CURVE"}:
            raise ValueError(f"Unexpected object type: {obj.type}")
        if any(m.type == "BEVEL" and not m.show_viewport for m in obj.modifiers):
            raise ValueError("Disabled bevel modifier")
        evaluated = obj.evaluated_get(graph)
        mesh = bpy.data.meshes.new_from_object(
            evaluated, preserve_all_data_layers=True, depsgraph=graph)
        world = evaluated.matrix_world.copy()
        mesh.transform(world)
        if world.to_3x3().determinant() < 0:
            mesh.flip_normals()
        mesh.update()
        if not mesh.polygons or not mesh.materials:
            raise ValueError(f"Empty or unassigned mesh: {obj.name}")
        ensure_uv(mesh)
        meshes.append((obj.name, mesh))
    if not meshes:
        raise ValueError("No prop geometry")
    low = min(v.co.z for _, mesh in meshes for v in mesh.vertices)
    for obj in originals:
        bpy.data.objects.remove(obj, do_unlink=True)
    root = bpy.data.objects.new(name, None)
    link = bpy.context.scene.collection.objects.link
    link(root)
    triangles, used = 0, set()
    for label, mesh in meshes:
        mesh.transform(Matrix.Translation(Vector((0, 0, -low))))
        mesh.update()
        mesh.calc_loop_triangles()
        triangles += len(mesh.loop_triangles)
        used.update(mesh.materials[p.material_index].name for p in mesh.polygons)
        obj = bpy.data.objects.new(label, mesh)
        link(obj)
        obj.parent = root
    return {"evaluated_meshes": len(meshes), "triangles": triangles,
            "materials": sorted(used)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    output = open_output(args.out_dir)
    with tempfile.TemporaryDirectory(prefix="prop-export-") as stage:
        reports = []
        for name in PROPS:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            importlib.import_module(name).build(materials())
            stats = bake(name)
            path = Path(stage) / (name + ".glb")
            status = bpy.ops.export_scene.gltf(
                filepath=str(path), export_format="GLB",
                use_selection=False, export_apply=True,
                export_normals=True, export_texcoords=True,
                export_materials="EXPORT", export_lights=False,
                export_cameras=False, export_animations=False)
            if status != {"FINISHED"} or path.is_symlink():
                raise RuntimeError(f"Export failed: {name}")
            data = path.read_bytes()
            if (not 12 <= len(data) <= 32 * 1024 * 1024
                    or data[:4] != b"glTF" or int.from_bytes(data[4:8], "little") != 2
                    or int.from_bytes(data[8:12], "little") != len(data)):
                raise ValueError("Invalid GLB header, version or length")
            reports.append((path, {"file": path.name, **stats, "bytes": len(data),
                                  "sha256": hashlib.sha256(data).hexdigest()}))
        # Publish only after all three exports succeeded to a temporary location.
        # This is a trusted local-user tool, not a hostile concurrency boundary.
        for path, report in reports:
            checked_dir(output)
            with (output / path.name).open("xb") as stream:
                stream.write(path.read_bytes())
            print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

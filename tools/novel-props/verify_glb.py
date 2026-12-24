#!/usr/bin/env python3
"""Check the self-contained triangle GLB profile exported by this generator.

This is a structural check of mesh definitions, not a render, scene-instance
count, full glTF conformance test or visual/Android acceptance test.
"""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import struct
import sys

MAX_BYTES = 32 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "duplicate JSON key")
        out[key] = value
    return out


def reject_constant(_value):
    raise ValueError("nonfinite JSON constant")


def uint(value, label):
    require(type(value) is int and value >= 0, "invalid " + label)
    return value


def entry(array, index, label):
    index = uint(index, label)
    require(index < len(array), label + " out of range")
    return array[index]


def objects(value, label, nonempty=True):
    require(type(value) is list and (not nonempty or value) and
            all(type(item) is dict for item in value), "invalid " + label)
    return value


def inspect(path):
    require(stat.S_ISREG(path.stat().st_mode), "not a regular file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    require(12 <= len(raw) <= MAX_BYTES, "invalid file size (maximum 32 MiB)")
    require(struct.unpack_from("<4sII", raw) == (b"glTF", 2, len(raw)),
            "bad GLB header, version or declared file size")

    # The generator writes exactly a JSON chunk followed by a BIN chunk.
    offset = 12
    chunks = []
    for expected in (b"JSON", b"BIN\x00"):
        require(offset + 8 <= len(raw), "missing chunk header")
        size, kind = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        require(kind == expected and size % 4 == 0 and
                0 < size <= len(raw) - offset, "invalid chunk size, type or order")
        chunks.append(memoryview(raw)[offset:offset + size])
        offset += size
    require(offset == len(raw), "unexpected trailing chunk or bytes")
    root = json.loads(bytes(chunks[0]).decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=reject_constant)
    binary = chunks[1]
    require(type(root) is dict and type(root.get("asset")) is dict and
            root["asset"].get("version") == "2.0", "not a glTF 2.0 asset")
    buffers = objects(root.get("buffers"), "buffers")
    require(len(buffers) == 1 and "uri" not in buffers[0],
            "expected one embedded buffer")
    nbytes = uint(buffers[0].get("byteLength"), "buffer length")
    require(0 < nbytes <= len(binary) <= nbytes + 3 and
            not any(binary[nbytes:]), "BIN length or padding mismatch")
    views = objects(root.get("bufferViews"), "bufferViews")
    for v in views:
        require(uint(v.get("buffer"), "buffer index") == 0, "external buffer")
        base = uint(v.get("byteOffset", 0), "bufferView offset")
        length = uint(v.get("byteLength"), "bufferView length")
        require(length and base + length <= nbytes, "bufferView exceeds BIN")
        if "byteStride" in v:
            stride = uint(v["byteStride"], "byteStride")
            require(4 <= stride <= 252 and stride % 4 == 0, "invalid byteStride")
    for image in objects(root.get("images", []), "images", nonempty=False):
        require("uri" not in image and type(image.get("mimeType")) is str,
                "image must be embedded and declare its MIME type")
        entry(views, image.get("bufferView"), "image bufferView")
    accessors = objects(root.get("accessors"), "accessors")
    materials = objects(root.get("materials"), "materials")
    meshes = objects(root.get("meshes"), "meshes")
    unit = {5121: 1, 5123: 2, 5125: 4, 5126: 4}
    maxima = {}

    def layout(idx, kind, arity, allowed, label):
        a = entry(accessors, idx, label + " accessor")
        component = uint(a.get("componentType"), label + " component type")
        require(a.get("type") == kind and component in allowed and
                "sparse" not in a, "unsupported layout: " + label)
        count = uint(a.get("count"), label + " count")
        require(count > 0, "empty accessor: " + label)
        v = entry(views, a.get("bufferView"), label + " bufferView")
        rel = uint(a.get("byteOffset", 0), label + " offset")
        start = v.get("byteOffset", 0) + rel
        width = arity * unit[component]
        stride = v.get("byteStride", width)
        require(rel % unit[component] == 0 and start % unit[component] == 0 and
                stride >= width and stride % unit[component] == 0 and
                rel + (count - 1) * stride + width <= v["byteLength"],
                "misaligned or truncated accessor: " + label)
        return a, v, component, count, start, width

    triangles = 0
    primitives = 0
    for m in meshes:
        for prim in objects(m.get("primitives"), "mesh primitives"):
            require(uint(prim.get("mode", 4), "primitive mode") == 4,
                    "expected triangle list")
            entry(materials, prim.get("material"), "material index")
            attr = prim.get("attributes")
            require(type(attr) is dict, "missing attributes")
            vertex_count = None
            for key, kind, arity, allowed in (
                ("POSITION", "VEC3", 3, (5126,)),
                ("NORMAL", "VEC3", 3, (5126,)),
                ("TEXCOORD_0", "VEC2", 2, (5126, 5121, 5123)),
            ):
                a, _, comp, count, _, _ = layout(attr.get(key), kind, arity, allowed, key)
                require(a.get("normalized", False) is (comp in (5121, 5123)),
                        "invalid normalization: " + key)
                require(vertex_count is None or vertex_count == count,
                        "vertex attribute counts differ")
                vertex_count = count
            draw_count = vertex_count
            if "indices" in prim:
                idx = prim["indices"]
                a, v, comp, draw_count, start, width = layout(
                    idx, "SCALAR", 1, (5121, 5123, 5125), "indices")
                require(a.get("normalized", False) is False and "byteStride" not in v,
                        "invalid index layout")
                if idx not in maxima:
                    fmt = {5121: "<B", 5123: "<H", 5125: "<I"}[comp]
                    buf = binary[start:start + width * draw_count]
                    maxima[idx] = max(x[0] for x in struct.iter_unpack(fmt, buf))
                require(maxima[idx] < vertex_count, "index exceeds vertex count")
            require(draw_count >= 3 and draw_count % 3 == 0, "incomplete triangle list")
            triangles += draw_count // 3
            primitives += 1
    return {"file": path.name, "bytes": len(raw), "meshes": len(meshes),
            "materials": len(materials), "primitives": primitives,
            "triangles": triangles, "sha256": hashlib.sha256(raw).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", metavar="FILE.glb", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.files:
        try:
            row = inspect(path)
        except (OSError, ValueError, RecursionError, struct.error) as exc:
            print(f"{path.name}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(row, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Synthetic, local-only regression fixtures for verify_glb.inspect."""

import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from verify_glb import inspect


def triangle_fixture(indices=(0, 1, 2)):
    positions = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    normals = struct.pack("<9f", *(0, 0, 1) * 3)
    uv = struct.pack("<6f", 0, 0, 1, 0, 0, 1)
    index_bytes = struct.pack("<3H", *indices)
    binary = positions + normals + uv + index_bytes
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 36},
            {"buffer": 0, "byteOffset": 72, "byteLength": 24},
            {"buffer": 0, "byteOffset": 96, "byteLength": 6},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3,
             "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
            {"bufferView": 1, "componentType": 5126, "count": 3,
             "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": 3,
             "type": "VEC2"},
            {"bufferView": 3, "componentType": 5123, "count": 3,
             "type": "SCALAR"},
        ],
        "materials": [{}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3,
            "material": 0,
            "mode": 4,
        }]}],
    }
    return document, binary


def encode_document(document):
    return json.dumps(document, separators=(",", ":")).encode("utf-8")


def glb(json_bytes, binary):
    json_bytes += b" " * (-len(json_bytes) % 4)
    binary += b"\x00" * (-len(binary) % 4)
    chunks = (struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
              + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)
    return struct.pack("<4sII", b"glTF", 2, len(chunks) + 12) + chunks


class TestInspectGLB(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "triangle.glb"

    def inspect_bytes(self, data):
        self.path.write_bytes(data)
        return inspect(self.path)

    def test_valid_indexed_triangle_with_material(self):
        doc, binary = triangle_fixture()
        data = glb(encode_document(doc), binary)
        self.assertEqual(self.inspect_bytes(data), {
            "file": "triangle.glb",
            "bytes": len(data),
            "meshes": 1,
            "materials": 1,
            "primitives": 1,
            "triangles": 1,
            "sha256": hashlib.sha256(data).hexdigest(),
        })

    def test_duplicate_json_field_rejected(self):
        doc, binary = triangle_fixture()
        encoded = encode_document(doc).replace(
            b'"version":"2.0"', b'"version":"2.0","version":"2.0"', 1)
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.inspect_bytes(glb(encoded, binary))

    def test_bad_total_size_rejected(self):
        doc, binary = triangle_fixture()
        data = bytearray(glb(encode_document(doc), binary))
        struct.pack_into("<I", data, 8, len(data) + 4)
        with self.assertRaisesRegex(ValueError, "bad GLB header"):
            self.inspect_bytes(bytes(data))

    def test_out_of_range_index_rejected(self):
        doc, binary = triangle_fixture(indices=(0, 1, 3))
        with self.assertRaisesRegex(ValueError, "index exceeds vertex count"):
            self.inspect_bytes(glb(encode_document(doc), binary))

    def test_missing_uv_rejected(self):
        doc, binary = triangle_fixture()
        del doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]
        with self.assertRaisesRegex(ValueError, "TEXCOORD_0 accessor"):
            self.inspect_bytes(glb(encode_document(doc), binary))

    def test_external_buffer_rejected(self):
        doc, binary = triangle_fixture()
        doc["buffers"][0]["uri"] = "external.bin"
        with self.assertRaisesRegex(ValueError, "expected one embedded buffer"):
            self.inspect_bytes(glb(encode_document(doc), binary))


if __name__ == "__main__":
    unittest.main()

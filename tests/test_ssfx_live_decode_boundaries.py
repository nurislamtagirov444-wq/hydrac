"""LIVE regression for raw JSON boundaries, distinct from downstream schemas.

Both CLI schemas already reject unsupported numeric fields. This tests that
their actual decoder methods also reject nonfinite float conversion results
before returning a JSON object, including in otherwise unused nested fields.
No provider, network, credentials or external data.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ssfx import final_report, hq_cli


class LiveDecodeBoundariesTests(unittest.TestCase):
    def assert_strict_reader(self, read):
        # Finite fractions remain valid decoded JSON. A later schema may
        # reject a fraction for a specific field; that is a different boundary.
        expected = {"unused": {"list": [1.25, -2.5e10]}}
        self.assertEqual(read(json.dumps(expected)), expected)
        for malformed in (
            '{"unused":{"list":[1e999]}}',
            '{"unused":{"list":[-1e999]}}',
            '{"unused":{"list":[NaN]}}',
            '{"unused":{"list":[Infinity]}}',
            '{"unused":{"list":[-Infinity]}}',
            '{"unused":{"x":1,"x":1}}',
            r'{"unused":{"x":1,"\u0078":1}}',
        ):
            with self.subTest(raw=malformed), self.assertRaises(ValueError):
                read(malformed)

    def test_hq_actual_json_file_reader_rejects_nonfinite_nested_numbers(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"

            def read(raw):
                data = raw.encode("utf-8")
                path.write_bytes(data)
                try:
                    return hq_cli.read_json(path)
                finally:
                    self.assertEqual(path.read_bytes(), data)

            self.assert_strict_reader(read)

    def test_final_report_actual_json_parser_rejects_nonfinite_nested_numbers(self):
        # This is the parser directly invoked by final_report.main before
        # schema validation; isolate it so later type rejection cannot hide
        # acceptance of a nonfinite value at the JSON decoding boundary.
        self.assert_strict_reader(final_report._json)


if __name__ == "__main__":
    unittest.main()

"""Queue/CLI boundary regressions. Temporary stores only; no external provider."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from agentdesk.cli import main
from agentdesk.fixtures import seed_fixture_repo


class QueueBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.repo = seed_fixture_repo(base/'source')
        self.db = base/'queue.db'
        self.invoke('init', '--repo', self.repo)

    def invoke(self, op, *args, ok=True):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                rc = main([op, '--db', str(self.db), *map(str, args)])
            except OverflowError:
                self.fail('out-of-range ID escaped the JSON command boundary')
        result = json.loads(out.getvalue())
        self.assertEqual(rc == 0, ok, (op, result))
        if not ok:
            self.assertTrue(result['error'])
        return result

    def test_explicit_empty_key_does_not_create_jobs(self):
        self.invoke('add', '--key', '', ok=False)
        self.assertEqual(self.invoke('list')['tasks'], [])

    def test_unknown_explicit_id_is_not_idle(self):
        self.assertTrue(self.invoke('run')['idle'])
        self.invoke('run', '--id', 12345, ok=False)
        self.assertEqual(self.invoke('list')['tasks'], [])

    def test_out_of_range_id_returns_json_error(self):
        self.invoke('show', '--id', 2**70, ok=False)
        self.invoke('add', '--depends', 2**70, '--key', 'too-large', ok=False)
        self.assertEqual(self.invoke('list')['tasks'], [])

    def test_bounded_key_counts_untrimmed_input(self):
        self.invoke('add', '--key', 'k'+' '*181, ok=False)
        self.assertEqual(self.invoke('list')['tasks'], [])

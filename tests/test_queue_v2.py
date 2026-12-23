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

    def test_summary_separates_ready_blocked_and_terminal_without_claiming(self):
        parent = self.invoke('add', '--key', 'a')['id']
        child = self.invoke('add', '--key', 'b', '--depends', parent)['id']
        third = self.invoke('add', '--key', 'c')['id']
        self.invoke('cancel', '--id', third)
        history = self.invoke('show', '--id', parent)['events']
        summary = self.invoke('summary')
        self.assertEqual(summary['counts']['queued'], 2)
        self.assertEqual(summary['counts']['cancelled'], 1)
        self.assertEqual(summary['counts']['tested'], 0)
        self.assertEqual(sum(summary['counts'].values()), 3)
        self.assertEqual(summary['eligible_ids'], [parent])
        self.assertEqual(summary['blocked_ids'], [child])
        self.assertEqual(summary['reserved_live_calls'], 0)
        self.assertEqual(self.invoke('show', '--id', parent)['events'], history)
        self.invoke('run', '--id', parent)
        self.assertEqual(self.invoke('summary')['blocked_ids'], [child])
        self.invoke('commit', '--id', parent)
        self.assertEqual(self.invoke('summary')['eligible_ids'], [child])

    def test_summary_reports_attempts_without_contacting_provider(self):
        from agentdesk.queue import Store
        job = self.invoke('add', '--key', 'reservation')['id']
        st = Store(self.db)
        try:
            st.claim(job)
            st.dispatch(job, True, 1)  # reserve in SQLite only
        finally:
            st.close()
        self.invoke('recover')
        self.repo.rename(self.repo.with_name('offline-source'))
        summary = self.invoke('summary')
        self.assertEqual((summary['counts']['unknown'], summary['reserved_live_calls']), (1, 1))
        self.assertEqual(summary['eligible_ids'] + summary['blocked_ids'], [])

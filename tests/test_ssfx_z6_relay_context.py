"""Regression: the authorization snapshot must not drift after initialization."""
import pathlib
import tempfile
import unittest
from ssfx.relay_protocol import RelayStore
from ssfx.coordination import InvalidEvent


class ImmutableRelayContext(unittest.TestCase):
    def test_owner_supplied_object_and_public_view_are_frozen(self):
        role = ['l', 'a', 'lead']
        roster = {'root': ('c','ops','coordinator'), 'lead': role}
        with tempfile.TemporaryDirectory() as folder:
            store = RelayStore(pathlib.Path(folder)/'r.db', roster, 'sample/repo')
            role[0] = 'changed'
            roster.clear()
            self.assertEqual(store.roster['lead'], ('l', 'a', 'lead'))
            with self.assertRaises(TypeError):
                store.roster['lead'] = ('new','a','lead')
            with self.assertRaises(AttributeError):
                store.roster = {}
            with self.assertRaises(AttributeError):
                store.repository = 'other/repo'
            self.assertEqual(store.snapshot()['accepted_events'], 0)

    def test_invalid_principal_shape_rejected_before_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder)/'r.db'
            for roster in ({'s': None}, {'s': 'abc'}, {'s': [None, 't', 'worker']}):
                with self.subTest(roster=roster), self.assertRaises(InvalidEvent):
                    RelayStore(path, roster, 'sample/repo')
                self.assertFalse(path.exists())

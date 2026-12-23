import os, stat, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from agentdesk import patches as pm
from agentdesk.queue import Error

class PatchRecoveryV2(unittest.TestCase):
 def test_metadata_change_is_not_silently_undone(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); f=root/'a.py'; f.write_text('old\n'); f.chmod(0o600)
   fsync=os.fsync; changed=[]
   def sync(fd):
    fsync(fd)
    if not changed: f.chmod(0o700); changed.append(True)
   with patch.object(pm.os,'fsync',side_effect=sync):
    with self.assertRaisesRegex(Error,'changed'): pm.validate_apply(root,[dict(path='a.py',before='old',after='new')],['a.py'])
   self.assertEqual(f.read_text(),'old\n'); self.assertEqual(stat.S_IMODE(f.stat().st_mode),0o700)
 def test_failed_undo_keeps_backup_and_undoes_other_files(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); names=['a.py','b.py','c.py']; edits=[]
   for n in names:
    (root/n).write_text('old-'+n); edits.append(dict(path=n,before='old',after='new'))
   real=os.replace; counts={}
   def replace(src,dst,*a,**kw):
    n=Path(dst).name; counts[n]=counts.get(n,0)+1
    if (n,counts[n]) in {('c.py',1),('b.py',2)}: raise OSError('injected filesystem refusal')
    return real(src,dst,*a,**kw)
   with patch.object(pm.os,'replace',side_effect=replace):
    with self.assertRaisesRegex(Error,'rollback incomplete'): pm.validate_apply(root,edits,names)
   self.assertEqual((root/'a.py').read_text(),'old-a.py'); self.assertEqual((root/'c.py').read_text(),'old-c.py')
   self.assertEqual((root/'b.py').read_text(),'new-b.py')
   self.assertEqual([p.read_text() for p in root.glob('.agentdesk-*')],['old-b.py'])
 def test_ambiguous_second_edit_leaves_first_unchanged(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); a=root/'a.py'; b=root/'b.py'
   a.write_text('old'); b.write_text('ambiguous ambiguous')
   with self.assertRaisesRegex(Error,'match exactly once'):
    pm.validate_apply(root,[dict(path='a.py',before='old',after='new'),dict(path='b.py',before='ambiguous',after='new')],['a.py','b.py'])
   self.assertEqual(a.read_text(),'old')
   self.assertEqual(b.read_text(),'ambiguous ambiguous')
   self.assertEqual(list(root.glob('.agentdesk-*')),[])

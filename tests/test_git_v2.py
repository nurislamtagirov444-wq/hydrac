import subprocess, tempfile, unittest
from pathlib import Path
from agentdesk.gitrepo import Repo, digest
from agentdesk.queue import Error
class StagedDraft(unittest.TestCase):
 def test_commit_refuses_and_preserves_a_staged_draft(self):
  with tempfile.TemporaryDirectory() as d:
   main=Path(d)/'repo'; main.mkdir(); subprocess.run(['git','init','-q',str(main)],check=True)
   r=Repo(main)
   for n in ('a.py','b.py'): (main/n).write_text('base\n')
   r.gitcmd(main,'add','--','a.py','b.py'); r.gitcmd(main,'commit','-qm','base'); w=r.prepare('draft')
   (w/'a.py').write_text('reviewed\n'); expected=digest(r.diff(w)); head=r.gitcmd(w,'rev-parse','HEAD')
   (w/'b.py').write_text('operator draft\n'); r.gitcmd(w,'add','--','b.py'); (w/'b.py').write_text('base\n')
   saved_index=r.gitcmd(w,'write-tree'); self.assertEqual(digest(r.diff(w)),expected)
   with self.assertRaisesRegex(Error,'staged'):r.commit(w,'draft',expected)
   self.assertEqual(r.gitcmd(w,'rev-parse','HEAD'),head); self.assertEqual(r.gitcmd(w,'write-tree'),saved_index)
   self.assertEqual(r.gitcmd(w,'show',':b.py'),b'operator draft\n')

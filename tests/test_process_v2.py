import pathlib, socket, subprocess, sys, tempfile, unittest
from agentdesk.process import command

class ProcessContract(unittest.TestCase):
    def test_completed_foreground_job_releases_its_worker(self):
        helper = ('import socket,sys; s=socket.socket(fileno=int(sys.argv[1])); '
                  's.settimeout(8); s.recv(1)')
        leader = '''import socket,subprocess,sys
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
s.connect('marker')
child=subprocess.Popen([sys.executable,'-I','-c',sys.argv[1],str(s.fileno())],
    pass_fds=(s.fileno(),), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL)
s.sendall(b'R'); s.close(); print('complete',flush=True)
'''
        with tempfile.TemporaryDirectory() as d, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(pathlib.Path(d)/'marker')); listener.listen(1); listener.settimeout(3)
            self.assertEqual(command([sys.executable,'-I','-c',leader,helper],d,timeout=4), (0,b'complete\n',b''))
            peer,_ = listener.accept()
            with peer:
                peer.settimeout(2)
                self.assertEqual(peer.recv(1), b'R')
                try: state = peer.recv(1)
                except socket.timeout: self.fail('foreground job returned while its controlled worker remained active')
                self.assertEqual(state, b'')

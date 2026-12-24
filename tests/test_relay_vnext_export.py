"""Test the actual portable fixture export, not the old test-only ZIP."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tools import relay_fixture_export as export
from test_relay_vnext_launcher_package import (
    PINNED as PREVIOUS_PINS, _launch, _fixture_rows, _frame, _tool, PROFILE, SCOPE,
)

ROOT=Path(__file__).resolve().parents[1]
SCRIPT=ROOT/"tools/relay_fixture_export.py"


class RelayFixtureExportTests(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.temp=Path(td.name).resolve()
        self.archive=self.temp/"first"/"relay-fixture.zip"

    def run_cli(self,*args,ok=True):
        proc=subprocess.run([sys.executable,"-I","-B",str(SCRIPT),*map(str,args)],
                 cwd=ROOT,env={k:os.environ[k] for k in ("SYSTEMROOT","SystemRoot","WINDIR","TEMP","TMP","TMPDIR") if k in os.environ},
                 capture_output=True,timeout=30)
        self.assertEqual(proc.returncode==0,ok,(proc.stdout,proc.stderr))
        return proc

    def build(self,path=None,root=ROOT):
        path=path or self.archive
        self.run_cli("export","--source-root",root,"--output",path)
        return path

    def copy_sources(self):
        dest=self.temp/"checkout"
        dest.mkdir()
        for name,_,_,_ in PREVIOUS_PINS:
            p=dest/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes((ROOT/name).read_bytes())
        return dest

    def test_exact_pins_new_base_manifest_determinism_and_receipt(self):
        self.assertEqual(export.PINNED,PREVIOUS_PINS)
        self.build()
        other=self.build(self.temp/"second"/"relay-fixture.zip")
        self.assertEqual(self.archive.read_bytes(),other.read_bytes())
        sha=hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.assertEqual((self.archive.parent/"SHA256SUMS").read_text(),
                         sha+"  relay-fixture.zip\n")
        receipt=self.run_cli("verify","--archive",self.archive)
        self.assertEqual(json.loads(receipt.stdout)["sha256"],sha)
        with zipfile.ZipFile(self.archive) as z:
            self.assertEqual(z.namelist(),sorted([p[0] for p in PREVIOUS_PINS]+["MANIFEST.json"]))
            m=z.read("MANIFEST.json")
            self.assertEqual(m,(self.archive.parent/"MANIFEST.json").read_bytes())
            self.assertEqual(json.loads(m)["source_revision"],"30e2242f02a83e0276183b2475912ede4e43acc0")
            for name,size,blob,digest in PREVIOUS_PINS:
                data=z.read(name)
                self.assertEqual(len(data),size)
                self.assertEqual(hashlib.sha256(data).hexdigest(),digest)
                self.assertEqual(hashlib.sha1(("blob "+str(size)).encode()+b"\0"+data,
                                              usedforsecurity=False).hexdigest(),blob)
        self.assertEqual(set(x.name for x in self.archive.parent.iterdir()),
                         {"relay-fixture.zip","MANIFEST.json","SHA256SUMS"})

    def test_no_overwrite_and_invalid_destination(self):
        self.build()
        before=self.archive.read_bytes()
        for path in (self.archive,self.archive.parent/"other.zip",
                     self.temp/"absent"/"nested"/"relay-fixture.zip",
                     "relative/relay-fixture.zip",self.temp/"bad"/"other.zip",
                     str(self.temp)+"/../relay-fixture.zip"):
            self.run_cli("export","--source-root",ROOT,"--output",path,ok=False)
        self.assertEqual(self.archive.read_bytes(),before)
        self.assertFalse((self.temp/"absent").exists())
        self.assertFalse((self.temp/"bad").exists())

    def test_changed_source_and_unlisted_files(self):
        copy=self.copy_sources()
        (copy/".private").write_bytes(b"synthetic excluded")
        (copy/"fixture.sqlite").write_bytes(b"synthetic excluded")
        self.build(root=copy)
        self.assertEqual(self.archive.read_bytes(),
                         self.build(self.temp/"second"/"relay-fixture.zip").read_bytes())
        p=copy/"ssfx/__init__.py"
        p.write_bytes(b"changed")
        dest=self.temp/"rejected"/"relay-fixture.zip"
        self.run_cli("export","--source-root",copy,"--output",dest,ok=False)
        self.assertFalse(dest.parent.exists())

    @unittest.skipUnless(os.name=="posix","POSIX links")
    def test_source_links_and_output_ancestor_links_rejected(self):
        copy=self.copy_sources()
        p=copy/"ssfx/__init__.py"
        target=self.temp/"same.py"
        target.write_bytes(p.read_bytes())
        p.unlink()
        p.symlink_to(target)
        self.run_cli("export","--source-root",copy,"--output",self.archive,ok=False)
        self.assertFalse(self.archive.parent.exists())
        p.unlink()
        os.link(target,p)
        self.run_cli("export","--source-root",copy,"--output",self.archive,ok=False)
        p.unlink()
        p.write_bytes(target.read_bytes())
        linked=self.temp/"source-link"
        linked.symlink_to(copy,target_is_directory=True)
        self.run_cli("export","--source-root",linked,"--output",self.archive,ok=False)
        outlink=self.temp/"output-link"
        outlink.symlink_to(copy,target_is_directory=True)
        self.run_cli("export","--source-root",ROOT,"--output",outlink/"new"/"relay-fixture.zip",ok=False)
        self.assertFalse((copy/"new").exists())

    def test_corrupt_archive_and_receipt_fail_closed(self):
        self.build()
        original=self.archive.read_bytes()
        for changed in (original+b"trailing", original[:100],
                        original[:80]+bytes([original[80]^1])+original[81:]):
            self.archive.write_bytes(changed)
            self.run_cli("verify","--archive",self.archive,ok=False)
        self.archive.write_bytes(original)
        (self.archive.parent/"SHA256SUMS").write_text("wrong")
        self.run_cli("verify","--archive",self.archive,ok=False)

    def test_actual_export_extracted_readonly_ab(self):
        # In CI this is the exact final artifact (or downloaded readback).
        # For ordinary tests produce the same real CLI export first.
        supplied=os.environ.get("RELAY_EXPORT_ARTIFACT")
        archive=Path(supplied) if supplied else self.build()
        self.run_cli("verify","--archive",archive)
        sources=export.verify(archive)
        extracted=self.temp/"extracted"
        extracted.mkdir()
        for name,data in sources.items():
            dest=extracted/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open("xb") as f:
                f.write(data)
        fixture=self.temp/"relay-fixture-export-demo"
        result=_launch(extracted,"init",PROFILE,fixture)
        self.assertEqual((result.returncode,result.stdout,result.stderr),(0,b"",b""))
        initial=_fixture_rows(fixture)
        request=(_frame("server/discover",rid=1)+_frame("tools/list",rid=2)+
                 _tool("relay_whoami",SCOPE,3)+
                 _tool("relay_status",dict(SCOPE,task="fixture-task"),4)+
                 _tool("relay_claim",{},5))
        for member in ("worker-a","worker-b"):
            result=_launch(extracted,"serve",PROFILE,fixture,member,input=request)
            self.assertEqual((result.returncode,result.stderr),(0,b""))
            replies=[json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([x["id"] for x in replies],[1,2,3,4,5])
            self.assertEqual(replies[0]["result"]["supportedVersions"],["2026-07-28"])
            self.assertEqual({x["name"] for x in replies[1]["result"]["tools"]},
                             {"relay_whoami","relay_status"})
            self.assertEqual(replies[2]["result"]["structuredContent"]["subject"],member)
            status=replies[3]["result"]
            if member=="worker-a":
                self.assertFalse(status["isError"])
                data=status["structuredContent"]
                self.assertEqual((data["state"],data["revision"],data["held"],data["spent"]),
                                 ("QUEUED",1,False,False))
            else:
                self.assertTrue(status["isError"])
                self.assertNotIn("structuredContent",status)
                self.assertEqual(status["content"],[{"type":"text","text":"Access denied or object unavailable."}])
            self.assertEqual(replies[4]["error"]["code"],-32602)
            self.assertEqual(_fixture_rows(fixture),initial)
        self.assertEqual({p.relative_to(extracted).as_posix() for p in extracted.rglob("*") if p.is_file()},
                         set(sources))
        self.assertEqual(export.verify(archive),sources)


if __name__=="__main__":
    unittest.main()

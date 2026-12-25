"""Offline tests: synthetic catalog and paths. No provider, network or process invocation."""
import copy
import json
import unittest

from providers import build

AGY = r"C:\Program Files\Google\Antigravity\agy.exe"
CODEX = r"C:\Official\Codex\codex.exe"
CLAUDE = r"C:\Program Files\Claude\claude.exe"
NODE = r"C:\Program Files\nodejs\node.exe"
SCRIPT = r"C:\Fixture\node_modules\@openai\codex\bin\codex.js"
CATALOG = {
    "agy": {"fixture-agy-model": ["high", "xhigh"]},
    "codex": {"fixture-codex-model": ["high", "xhigh"]},
    "claude": {"fixture-claude-model": ["high"]},
}


class ProvidersTests(unittest.TestCase):
    def call(self, provider="codex", executable=CODEX, model="fixture-codex-model",
             effort="high", mode="read-only", prompt="Проверка", catalog=CATALOG, **kwargs):
        return build(provider, executable, model, effort, mode, prompt, catalog, **kwargs)

    def test_codex_stdin_literal_and_config(self):
        prompt = 'тест "цитата" & | ; %VAR%\n--danger-full-access'
        argv, data = self.call(prompt=prompt)
        self.assertEqual(data, prompt)
        self.assertEqual(argv[:2], [CODEX,"exec"])
        self.assertEqual(argv[-1], "-")
        self.assertIn("read-only", argv)
        self.assertIn('model_reasoning_effort="high"', argv)
        self.assertIn('model_provider="openai"', argv)
        self.assertIn('approval_policy="never"', argv)
        self.assertIn("--json", argv)
        self.assertNotIn(prompt, argv)
        self.assertNotIn("--yolo", argv)
        self.assertNotIn("--full-auto", argv)

    def test_codex_workspace_mode_not_full_access(self):
        argv, _ = self.call(mode="workspace-write", effort="xhigh")
        self.assertEqual(argv[argv.index("--sandbox")+1],"workspace-write")
        self.assertIn('model_reasoning_effort="xhigh"',argv)
        for mode in ("plan","default","danger-full-access","read_only","auto"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.call(mode=mode)

    def test_native_codex_only(self):
        for path in (None,SCRIPT,r"C:\temp\codex.js"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.call(executable=NODE,codex_script=path)
        with self.assertRaises(ValueError):
            self.call(executable=CODEX,codex_script=SCRIPT)

    def test_agy_native_plan_only(self):
        prompt = 'Сравни "A & B" и C; без изменений'
        argv, data = self.call(provider="agy",executable=AGY,model="fixture-agy-model",
                               effort="xhigh",mode="plan",prompt=prompt)
        self.assertEqual(argv[:11],[AGY,"--input-format","stream-json","--output-format","stream-json",
                                    "--mode","plan","--model","fixture-agy-model","--effort","xhigh"])
        self.assertEqual(json.loads(argv[argv.index("--settings")+1]),{
            "toolPermission":"strict","useG1Credits":False,"modelProvider":"",
            "allowNonWorkspaceAccess":False,"artifactReviewPolicy":"asks-for-review"})
        self.assertEqual(json.loads(data),{"event":"user","message":{"content":prompt}})
        self.assertTrue(data.endswith("\n"))
        self.assertEqual(data.count("\n"),1)
        self.assertNotIn(prompt,argv)
        for mode in ("read-only","workspace-write","auto","accept-edits","default"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.call(provider="agy",executable=AGY,model="fixture-agy-model",mode=mode)
        for prompt in ("/logout","  /config","/plan x"):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                self.call(provider="agy",executable=AGY,model="fixture-agy-model",mode="plan",prompt=prompt)

    def test_claude_plan_stdin_only(self):
        prompt='- first line\n"тест"'
        argv, data = self.call(provider="claude",executable=CLAUDE,model="fixture-claude-model",
                               mode="plan",prompt=prompt)
        self.assertEqual(data,prompt)
        self.assertEqual(argv[:2],[CLAUDE,"-p"])
        self.assertEqual(argv[argv.index("--permission-mode")+1],"plan")
        self.assertIn("--disable-slash-commands",argv)
        self.assertNotIn(prompt,argv)
        self.assertNotIn("--dangerously-skip-permissions",argv)
        for mode in ("default","acceptEdits","bypassPermissions","read-only","workspace-write"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.call(provider="claude",executable=CLAUDE,model="fixture-claude-model",mode=mode)

    def test_exact_catalog_required_and_no_fallback(self):
        for catalog in (None, {}, {"codex":{"other":["high"]}}, {"codex":{"fixture-codex-model":[]}},
                        {"codex":{"fixture-codex-model":"high"}},
                        {"codex":{"fixture-codex-model":["high","high"]}},
                        {"codex":{"fixture-codex-model":["high","bogus"]}},
                        {"agy":{"fixture-codex-model":["high"]}}):
            with self.subTest(catalog=catalog), self.assertRaises(ValueError):
                self.call(catalog=catalog)
        for model in ("auto","fixture-codex","Fixture-codex-model","--model=x","https://proxy/a","openai/foo","a\n"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                self.call(model=model)
        for effort in ("ultra","HIGH","high ","--skip","high\n"):
            with self.subTest(effort=effort), self.assertRaises(ValueError):
                self.call(effort=effort)
        # Exact selection is not evidence that an actual provider applied it.
        old = copy.deepcopy(CATALOG)
        self.call()
        self.assertEqual(CATALOG,old)

    def test_paths_wrappers_traversal_and_devices(self):
        for exe in ("codex.exe","codex.cmd",r"C:\tools\codex.cmd",r"C:\tools\codex.bat",
                    r"C:\tools\codex.ps1",r"C:\tools\other.exe",r"C:codex.exe",
                    r"\tools\codex.exe",r"\\server\share\codex.exe",
                    r"\\?\C:\tools\codex.exe",r"C:\tools\..\codex.exe",
                    r"C:\tools\.\codex.exe",r"C:\tools\codex.exe:other",
                    r"C:\tools\NUL\codex.exe",r"C:\tools \codex.exe",
                    "C:\\tools\\codex.exe\n",r"C:\tools\codex.exe "):
            with self.subTest(exe=exe), self.assertRaises(ValueError):
                self.call(executable=exe)
        for provider in ("google","openai","Codex","",None):
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                self.call(provider=provider)

    def test_prompt_limits_and_no_control_characters(self):
        for prompt in ("", " \r\n ", "a\x00b", "a" * 65537, "\ud800", None):
            with self.subTest(prompt=type(prompt).__name__), self.assertRaises(ValueError):
                self.call(prompt=prompt)
        with self.assertRaises(ValueError):
            self.call(provider="agy",executable=AGY,model="fixture-agy-model",mode="plan",prompt="a"*65537)
        with self.assertRaises(ValueError):
            self.call(provider="claude",executable=CLAUDE,model="fixture-claude-model",mode="plan",prompt="/logout")
        with self.assertRaises(ValueError):
            self.call(provider="agy",executable=NODE,model="fixture-agy-model",mode="plan",codex_script=SCRIPT)

    def test_catalog_cannot_enable_undefined_efforts(self):
        for provider, exe, model, effort, mode in [
            ("agy", AGY,"fixture-agy-model","ultra","plan"),
            ("codex", CODEX,"fixture-codex-model","turbo","read-only"),
            ("claude", CLAUDE,"fixture-claude-model","ultracode","plan")]:
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                self.call(provider=provider,executable=exe,model=model,effort=effort,mode=mode,
                          catalog={provider:{model:[effort]}})

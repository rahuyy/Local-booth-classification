"""Tests never change associations or open real applications."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import open_file as op


@unittest.skipUnless(os.name == "nt", "Windows file opening")
class OpenTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.work = self.root / ".booth-local"
        self.work.mkdir()
        self.folder = self.root / "02. 의상" / "달빛" / "Airi"
        self.folder.mkdir(parents=True)
        self.path = self.folder / "의상 (2) 💫.zip"
        self.path.write_bytes(b"sample")
        self.entry = dict(name=self.path.name, sub="Airi", bytes=6, members=["tree/readme.txt", "moon.unitypackage"])
        self.product = dict(id="n999", folder="02. 의상\\달빛", files=[self.entry])
        spec = dict(scheme="boothcloset-" + "a" * 16, ticket="d" * 32, inside=True)
        self.catalog = dict(products=[self.product], openFiles=spec)
        self.app = self.root / "BOOTH 옷장.html"
        src = '<script type="application/json" id="data">' + json.dumps(self.catalog) + '</script>'
        self.app.write_bytes(src.encode())
        (self.work / "state.json").write_text(json.dumps({"meta": {
            self.app.name: hashlib.sha256(src.encode()).hexdigest()}}), encoding="utf8")
        self.config = dict(root=str(self.root), volume=op.serial(self.root),
                           app=self.app.name, stateDir=str(self.work), openFiles=spec)
        self.prefix = spec["scheme"] + "://open/" + spec["ticket"] + "/n999/0/"
        self.url = self.prefix + "file"

    def test_open(self):
        self.assertEqual(op.resolve(self.url, self.config), self.path)
        with patch.object(os, "startfile") as start:
            op.launch(self.path, self.config)
            start.assert_called_once_with(str(self.path), "open")
        native = self.folder / "star.unitypackage"
        native.write_bytes(b"sample")
        self.entry["name"] = native.name
        self.assertEqual(op.resolve_entry(self.root, self.catalog, ("n999", 0, None)), (native, None))
        with patch.object(op, "extract_package", return_value=native) as cached:
            self.assertEqual(op.resolve(self.prefix+"1", self.config), native)
            cached.assert_called_once_with(self.path, "moon.unitypackage", self.root / ".booth-open-cache")

    def test_no_free_form_inputs(self):
        for url in (self.url + "?path=other", self.url + "\n", self.url + '" --arg',
                    self.url.replace("d"*32, "e"*32), self.url.replace("n999", "../folder"),
                    self.url.replace("/0/", "/-1/"), self.url.replace("n999", "unknown"),
                    self.prefix+"0", self.prefix+"5", self.prefix+"%32", self.prefix+"C:/file.zip"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                op.resolve(url, self.config)
        self.config["openFiles"]["inside"] = False
        with self.assertRaises(ValueError):
            op.resolve(self.prefix+"1", self.config)

    def test_catalog_paths(self):
        for bad in ["../other.zip", r"..\other.zip", r"C:\temp\other.zip", r"\\host\data.zip",
                    "tool.exe", "NUL.zip", "other.zip:stream", "name.zip."]:
            self.entry["name"] = bad
            with self.subTest(name=bad), self.assertRaises(ValueError):
                op.resolve_entry(self.root, self.catalog, ("n999", 0, None))
        self.entry["name"] = self.path.name
        for key, bad in [("folder", r"02. 의상\..\x"), ("folder", r"C:\other"), ("user", True)]:
            product = dict(self.product, **{key: bad})
            with self.assertRaises(ValueError):
                op.resolve_entry(self.root, {"products":[product]}, ("n999", 0, None))

    def test_recorded_hash(self):
        state = self.work / "state.json"
        saved = json.loads(state.read_bytes())
        saved["lookup"] = {hashlib.sha256(b"sample").hexdigest(): str(self.path.relative_to(self.root))}
        state.write_bytes(json.dumps(saved).encode())
        self.assertEqual(op.resolve(self.url, self.config), self.path)
        self.path.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            op.resolve(self.url, self.config)

    def test_stale_state(self):
        self.path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            op.resolve(self.url, self.config)
        self.path.write_bytes(b"sample")
        self.app.write_text("changed", encoding="utf8")
        with self.assertRaises(ValueError):
            op.resolve(self.url, self.config)

    def test_volume_and_pending(self):
        with self.assertRaises(ValueError):
            op.resolve(self.url, dict(self.config, volume=-1))
        (self.work / "pending.json").write_text("{}", encoding="ascii")
        with self.assertRaises(ValueError):
            op.resolve(self.url, self.config)


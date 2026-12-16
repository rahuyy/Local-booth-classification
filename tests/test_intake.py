"""Integration tests use temporary directories and invented product names only."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import intake as app


@unittest.skipUnless(os.name == "nt", "Windows file handling")
class PortableTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "빈 옷장 #1"
        self.root.mkdir()
        self.inbox = self.root / app.INBOX
        app.prepare(self.root, lambda s: None)

    def add(self, name, member="example.unitypackage"):
        target = self.inbox / name
        with ZipFile(target, "w") as z:
            z.writestr(member, name)
        return target

    def organize(self):
        return app.organize(self.root, False, lambda s: None)

    def products(self):
        return app.library(self.root / app.APP)[0]["products"]

    def test_blank_import_and_move(self):
        self.assertEqual(self.products(), [])
        dress = self.add("Sky_Bunny__Milltina.zip")
        common = self.add("Sky_Bunny__Common.zip")
        effect = self.add("기믹__별빛__Salt.zip")
        before = {p.name: app.digest(p) for p in [dress, common, effect]}
        title, _ = self.organize()
        self.assertIn("정리 3개", title)
        self.assertEqual(len(self.products()), 2)
        self.assertEqual({p["cat"] for p in self.products()}, {"2", "8"})
        for p in self.products():
            for f in p["files"]:
                path = self.root / p["folder"] / f["sub"] / f["name"]
                self.assertEqual(app.digest(path), before[f["name"]])
        self.assertNotIn(str(self.root), (self.root / app.CSV).read_text("utf-8-sig"))
        # Whole libraries can change locations without rebuilding the file paths.
        self.root = self.root.rename(self.root.with_name("다른 경로"))
        app.prepare(self.root, lambda s: None)
        self.assertEqual(len(self.products()), 2)

    def test_hold_duplicates_unsafe_archives_and_uncertain_files(self):
        a = self.add("Sky_Bunny__Airi.zip")
        b = self.inbox / "Sky_Bunny__Manuka.zip"
        shutil.copyfile(a, b)
        vague = self.add("data.zip", "readme.txt")
        bad = self.add("Rose_Dress_Airi.zip", "../file.exe")
        self.assertIn("보류 3개", self.organize()[0])
        self.assertTrue(b.exists() and vague.exists() and bad.exists())
        self.assertIn("정리 0개", self.organize()[0])
        self.assertTrue(b.exists())

    def test_previous_catalog_import_and_no_network(self):
        self.add("BOOTH-9999991_Sky_Bunny_Milltina.zip")
        with patch.object(app, "public_cover", side_effect=AssertionError):
            self.organize()
        prev = self.root.parent / "기존 옷장"
        prev.mkdir()
        legacy = prev / app.LEGACY
        shutil.copyfile(self.root / app.APP, legacy)
        original = app.digest(legacy)
        app.prepare(prev, lambda s: None)
        self.assertEqual(app.digest(legacy), original)
        self.assertEqual(app.library(prev / app.APP)[0]["products"], self.products())
        app.prepare(prev, lambda s: None)

    def test_interrupted_import_recovers(self):
        self.add("기믹__별빛__Salt.zip")
        orig = app.replace_document

        def fail_once(target, content, expected):
            if target.name == app.APP:
                raise OSError("Interrupted")
            orig(target, content, expected)

        with patch.object(app, "replace_document", side_effect=fail_once), self.assertRaises(OSError):
            self.organize()
        self.assertTrue((self.root / app.LOCAL / app.PENDING).exists())
        self.organize()
        self.assertFalse((self.root / app.LOCAL / app.PENDING).exists())
        self.assertEqual(len(self.products()), 1)

    def test_manual_change_stops_move(self):
        path = self.add("Sky_Bunny__Airi.zip")
        (self.root / app.CSV).write_text("manual", encoding="utf-8")
        with self.assertRaises(app.Halt):
            self.organize()
        self.assertTrue(path.exists())

    def test_reject_unrelated_folder(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "example.txt").write_text("unrelated")
        with self.assertRaises(app.Halt):
            app.prepare(other, lambda s: None)
        self.assertEqual(len(list(other.iterdir())), 1)


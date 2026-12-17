"""Synthetic archives only. Never launch an importer."""
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

import package_cache as pc


def payload(asset="Assets/Shop/달빛.prefab"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in [("asset", b"sample"), ("pathname", asset.encode())]:
            info = tarfile.TarInfo("a" * 32 + "/" + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class PackageCacheTest(unittest.TestCase):
    member = "옷 폴더/星の花 🌟.unitypackage"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.archive = self.root / "test.zip"
        self.data = payload()

    def build(self, body=None, extra=None):
        with zipfile.ZipFile(self.archive, "w", zipfile.ZIP_STORED) as z:
            z.writestr(self.member, self.data if body is None else body)
            if extra:
                z.writestr(extra, b"not selected")

    def fetch(self, member=None):
        return pc.extract_package(self.archive, member or self.member, self.cache)

    def test_single_and_cache(self):
        self.build(extra="Another.unitypackage")
        before = self.archive.read_bytes()
        result = self.fetch()
        self.assertEqual(result.parent, self.cache)
        self.assertEqual(result.read_bytes(), self.data)
        with patch.object(pc.tempfile, "NamedTemporaryFile", side_effect=AssertionError):
            self.assertEqual(self.fetch(), result)
        self.assertEqual(list(self.cache.iterdir()), [result])
        self.assertEqual(self.archive.read_bytes(), before)
        result.write_bytes(bytes(len(self.data)))
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertEqual(result.read_bytes(), bytes(len(self.data)))

    def test_names(self):
        self.build()
        for name in ("../X.unitypackage", "X.exe", "C:/X.unitypackage", "missing.unitypackage"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.fetch(name)
        for name in ("file.exe", "../escape.txt", self.member.upper()):
            self.build(extra=name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.fetch()
        self.assertFalse(list(self.cache.iterdir()))

    def test_invalid_payload(self):
        for data in (b"fake" * 50, payload("Assets/../bad"), self.data[:-10]):
            self.build(data)
            with self.assertRaises(ValueError):
                self.fetch()
        self.build()
        raw = self.archive.read_bytes()
        self.archive.write_bytes(raw.replace(self.data, bytes(len(self.data)), 1))
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertFalse(list(self.cache.iterdir()))

    def test_limits(self):
        self.build()
        for limit in ("_LIMIT", "_SAMPLE"):
            with patch.object(pc, limit, 10), self.assertRaises(ValueError):
                self.fetch()
        with patch.object(pc.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(ValueError, "여유"):
                self.fetch()
        self.assertFalse(list(self.cache.iterdir()))

    def test_nested(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as package:
            package.writestr(self.member, self.data)
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("models.zip", inner.getvalue())
        result = pc.extract_package(self.archive, "models.zip", self.cache)
        self.assertEqual(result.read_bytes(), self.data)
        self.assertEqual(list(self.cache.iterdir()), [result])

    def test_hardlink(self):
        self.build()
        result = self.fetch()
        original = Path.lstat
        for links, attrs in ((2, 0), (1, 1024)):
            def linked(path):
                info = original(path)
                if path != result:
                    return info
                return SimpleNamespace(st_mode=info.st_mode, st_nlink=links,
                                       st_file_attributes=attrs, st_size=info.st_size)
            with patch.object(Path, "lstat", linked), self.assertRaises(ValueError):
                self.fetch()


if __name__ == "__main__":
    unittest.main()

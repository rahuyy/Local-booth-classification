"""In-memory tests for names and archive bounds. Nothing is unpacked."""
import gzip
import io
from pathlib import Path
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import zlib

import members


def inspect(data, name="Sample.zip"):
    f = io.BytesIO(data)
    f.fileno = lambda: 7
    info = SimpleNamespace(st_size=len(data), st_mtime_ns=1, st_dev=1, st_ino=2, st_mode=stat.S_IFREG)
    with patch.object(Path, "lstat", return_value=info), patch.object(Path, "open", return_value=f) as opened, \
            patch.object(members.os, "fstat", return_value=info):
        hints = members.inspect_file(Path(name))
        opened.assert_called_once_with("rb")
        return hints


def make_zip(*names):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = b"ok"
        for name in names:
            z.writestr(name, b"abc")
    return f.getvalue()


class MemberTests(unittest.TestCase):
    def test_priority(self):
        data = make_zip("a.png", "__MACOSX/._A.fbx", "readme.txt", "모델/옷.fbx",
                        "衣装/Orbit.unitypackage", "Assets/Petal.zip")
        with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError):
            self.assertEqual(inspect(data), ["衣装/Orbit.unitypackage", "모델/옷.fbx",
                                             "Assets/Petal.zip", "a.png"])

    def test_bad_paths(self):
        for name in ("../a.fbx", "foo/../x.png", "CON.png", "bad:ads", "F/abc.exe",
                     "test/x.CmD", "part.part1.rar", "sample.001", "a.ｅｘｅ"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                inspect(make_zip("ok.fbx", name))
        with self.assertRaises(ValueError):
            inspect(make_zip("ok.fbx", "OK.FBX"))

    def test_corruption(self):
        data = make_zip("a.fbx")
        for bad in (b"", b"PK", data[:-1], data + b"x", data[2:],
                    data.replace(b"PK\x01\x02", b"xxxx"), make_zip(), make_zip("Readme.txt")):
            with self.assertRaises(ValueError):
                inspect(bad)
        central = data.index(b"PK\x01\x02")
        with self.assertRaisesRegex(ValueError, "암호"):
            inspect(data[:central+8] + b"\x01" + data[central+9:])

    def test_mismatched_local_name(self):
        data = make_zip("a.fbx")
        with self.assertRaisesRegex(ValueError, "이름"):
            inspect(data.replace(b"a.fbx", b"b.fbx", 1))

    def test_entry_link_is_rejected(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            item = zipfile.ZipInfo("shortcut.fbx")
            item.create_system = 3
            item.external_attr = stat.S_IFLNK << 16
            z.writestr(item, b"target")
        with self.assertRaisesRegex(ValueError, "링크"):
            inspect(data.getvalue())

    def test_limits(self):
        data = make_zip("a.png", "b.unitypackage", "c.zip")
        with patch.object(members, "_MAX_ENTRIES", 2), self.assertRaises(ValueError):
            inspect(data)
        with patch.object(members, "_MAX_DIR", 24), self.assertRaises(ValueError):
            inspect(data)
        with patch.object(members, "_MAX_HINTS", 1):
            self.assertEqual(inspect(data), ["b.unitypackage"])
            with self.assertRaises(ValueError):
                inspect(make_zip("ok.fbx", "x.ps1"))

    def test_non_zip(self):
        psd = b"8BPS\x00\x01" + bytes(6) + struct.pack(">HIIHH", 3, 4, 5, 8, 3) + bytes(74)
        tail = struct.pack("<QQI", 0, 1, zlib.crc32(b"x"))
        seven = b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(tail)) + tail + b"x"
        rar = b"Rar!\x1a\x07\x00\x00\x00\x73\x00\x00\x0d\x00" + bytes(24)
        for name, sample in [("a.psd", psd), ("a.7z", seven), ("a.rar", rar),
                             ("a.unitypackage", gzip.compress(bytes(1024)))]:
            with self.subTest(name=name):
                self.assertEqual(inspect(sample, name), [])
                with self.assertRaises(ValueError):
                    inspect(b"x" * 99, name)
        with self.assertRaises(ValueError):
            inspect(seven[:-1], "a.7z")
        with self.assertRaises(ValueError):
            inspect(rar, "a.part02.rar")


if __name__ == "__main__":
    unittest.main()

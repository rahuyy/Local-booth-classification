"""In-memory fixtures. Run with python -I -S -B test_zipprobe.py."""
from io import BytesIO
from pathlib import Path
import sys
import tarfile
import unittest
from unittest.mock import patch
import zipfile

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent if _HERE.name == "tests" else _HERE))
import zipprobe as zp


def package(entries):
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for i, (kind, payload) in enumerate(entries):
            if isinstance(payload, str):
                payload = payload.encode("utf-8")
            info = tarfile.TarInfo(f"{i:032x}/{kind}")
            info.size = len(payload)
            tar.addfile(info, BytesIO(payload))
    return buf.getvalue()


def archive(**entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def inspect(data, name="Pack.zip", members=None):
    with patch.object(Path, "open", return_value=BytesIO(data)) as mocked:
        result = zp.probe(Path(name), members or [])
        mocked.assert_called_once_with("rb")
        return result


class TestProbe(unittest.TestCase):
    def test_unity(self):
        png = b"\x89PNG\r\n\x1a\nm_Name: Ignore\n\x00Fake\x00\x01Model"
        data = package([("pathname", "Assets/Shop/衣装/Avatar/Jacket.mat"),
                        ("asset", "%YAML 1.1\n  m_Name: BodySuit\n  path: A/B\n"),
                        ("asset", png), ("pathname", "Assets/../bad.fbx")])
        self.assertCountEqual(inspect(data, "Pack.unitypackage"), [
            "Assets/Shop/衣装/Avatar/Jacket.mat", "Object/BodySuit", "Object/A/B"])

    def test_nested_fbx(self):
        labels = ["Leotard", "outer", "pants.001", "glove", "SOCKS", "shoes"]
        fbx = b"Kaydara FBX Binary  \x00" + bytes(300000)
        for label in labels:
            fbx += b"\x00" + label.encode() + b"\x00\x01Model"
        name = "Assets/Example/001Rose/Avatar/Rose_X.prefab"
        data = package([("pathname", name), ("asset", fbx)])
        inner = archive(**{"A.unitypackage": data})
        outer = archive(**{"A.zip": inner, "A.png": data})
        self.assertCountEqual(inspect(outer, members=["A.zip"]),
                              ["Nested/A.unitypackage", name] + ["Object/"+s for s in labels])
        # A second inner ZIP name is visible, but we do not open that archive.
        self.assertCountEqual(inspect(archive(**{"More.zip": outer})), ["Nested/A.zip", "Nested/A.png"])

    def test_inner_names_without_unity(self):
        paths = ["衣装/上着/Salt_Dress.fbx", "Shop/MyDress.prefab", "BodySuit.mat"]
        inner = archive(**{s: b"not opened" for s in paths + ["README.txt"]})
        data = archive(**{"外側.zip": inner, "Cover.png": b"dummy"})
        self.assertCountEqual(inspect(data, members=["外側.zip", "Cover.png"]),
                              ["Nested/" + s for s in paths])
        notes = archive(**{"docs.zip": archive(**{"README.txt": b"notes"})})
        self.assertEqual(inspect(notes), [])

    def test_inner_rejected_even_if_outer_looks_safe(self):
        safe = package([("pathname", "Assets/A/Dress.fbx")])
        def check(inner):
            outer = archive(**{"Dress.unitypackage": safe, "Materials.zip": inner})
            with self.assertRaisesRegex(ValueError, "내부 ZIP"):
                inspect(outer, members=["Dress.unitypackage", "Materials.zip"])
        for bad in ("../Dress.fbx", "setup.EXE", "script.ps1", "part.part1.rar"):
            check(archive(**{"Dress.prefab": b"ok", bad: b"not opened"}))
        encrypted = archive(**{"Dress.fbx": b"test"})
        off = encrypted.index(b"PK\x01\x02") + 8
        check(encrypted[:off] + b"\x01" + encrypted[off+1:])
        check(b"broken")
        check(encrypted[:-1])

    def test_several(self):
        z = archive(**{"A.unitypackage": package([("pathname", "Assets/A/Dress.fbx")]),
                       "B.unitypackage": package([("pathname", "Assets/B/Pants.fbx")]),
                       "C.unitypackage": b"broken"})
        self.assertCountEqual(inspect(z), ["Assets/A/Dress.fbx", "Assets/B/Pants.fbx"])
        for constant in ("_SECONDS", "_SOURCE", "_EXPANDED", "_PER_PACKAGE"):
            with patch.object(zp, constant, 0):
                self.assertEqual(inspect(z), [])

    def test_ranking(self):
        entries = [("pathname", f"Assets/Shop/Texture/{i}.png") for i in range(350)]
        entries += [("pathname", "Assets/Shop/Avatar/BodySuit.mat"),
                    ("pathname", "Assets/Shop/Avatar/Set.prefab")]
        data = package(entries)
        result = inspect(data, "Sample.unitypackage")
        self.assertEqual(len(result), 250)
        self.assertIn("Assets/Shop/Avatar/BodySuit.mat", result[:2])
        self.assertIn("Assets/Shop/Avatar/Set.prefab", result[:2])

    def test_invalid(self):
        for raw in (b"", b"PK", b"PK\x05\x06" + bytes(123), bytes(10000)):
            for name in ("A.zip", "A.unitypackage"):
                self.assertEqual(inspect(raw, name), [])
        inner = archive(**{"test.unitypackage": package([("pathname", "Assets/Set/X.prefab")])})
        with patch.object(zp, "_INNER", 10):
            with self.assertRaisesRegex(ValueError, "내부 ZIP"):
                inspect(archive(**{"A.zip": inner}))
        with self.assertRaisesRegex(ValueError, "내부 ZIP"):
            inspect(archive(**{f"{i}.zip": inner for i in range(5)}))

    def test_package_balance(self):
        many = [("pathname", f"Assets/Shop/A/Jacket_{i}.prefab") for i in range(440)]
        second = [("asset", '%YAML 1.1\n  m_Name: "\\u8863\\u88c5"\n  m_Name: Leotard\n'),
                  ("pathname", "Assets/Shop/B/Jacket.prefab")]
        z = archive(**{"a.unitypackage": package(many), "b.unitypackage": package(second)})
        labels = inspect(z)
        self.assertIn("Assets/Shop/B/Jacket.prefab", labels)
        self.assertIn("Object/Leotard", labels)
        self.assertIn("Object/衣装", labels)


if __name__ == "__main__":
    unittest.main()

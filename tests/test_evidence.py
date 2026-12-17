"""Synthetic fixtures only. No external catalog or network needed."""
from hashlib import sha256
from pathlib import Path
import os
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent if HERE.name == "tests" else HERE))
sys.path.insert(0, str(HERE))
from evidence import analyze, material_last
from members import inspect_file
from test_zipprobe import archive, package


KOR = {"Milltina": "밀티나", "Airi": "아이리", "Orbit": "오빗"}


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def check(self, name, data, products=None):
        path = self.root / name
        path.write_bytes(data)
        result = analyze(path, inspect_file(path), products or [], KOR, sha256(data).hexdigest())
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(self.root.iterdir()), [path])
        path.unlink()
        return result

    def test_nested_numbered_series_and_many_avatars(self):
        pkg = package([("pathname", f"Assets/Example/082Maid/{av}/Set.prefab")
                       for av in ["Airi", "Orbit"]] +
                      [("asset", "%YAML 1.1\n  m_Name: Skirt\n")])
        data = archive(**{"Maid_Full.zip": archive(**{"Maid.unitypackage": pkg})})
        r = self.check("Maid (1).zip", data)
        self.assertEqual((r["name"], r["sub"], r["avs"]), ("082 Maid", "Fullpack", ["Airi", "Orbit"]))
        self.assertIn("메이드", r["tags"])
        self.assertIn("스커트", r["tags"])

    def test_variant_and_tags_from_package(self):
        pkg = package([("pathname", "Assets/Example/ミルティナ/Mats/Blazer_Optimized.mat"),
                       ("asset", "%YAML 1.1\n  m_Name: BodySuit\n")])
        r = self.check("aurora_milv2.04.zip", archive(**{"set.unitypackage": pkg}))
        self.assertEqual((r["name"], r["sub"]), ("Aurora", "Milltina"))
        self.assertTrue({"재킷", "바디슈트"}.issubset(r["tags"]))

    def test_nested_model_without_unitypackage(self):
        data = archive(**{"file.zip": archive(**{"Violet_Dress_Airi.fbx": b"test"})})
        r = self.check("download.zip", data)
        self.assertEqual((r["name"], r["sub"]), ("Violet Dress", "Airi"))

    def test_model_objects_and_companion(self):
        pkg = package([("pathname", "Assets/Example/SkyMoon/Orbit/Orbit.fbx"),
                       ("asset", b"Kaydara FBX Binary  \0pants.002\0\1Model\0outer\0\1Geometry")])
        item = self.check("SKY_MOON_ORBIT.unitypackage", pkg)
        self.assertTrue({"아우터", "바지"}.issubset(item["tags"]))
        self.assertEqual(item["sub"], "Orbit")
        names = [(Path("SKY_MOON_MAT_TEX.zip"), 0), (Path("SKY_MOON_ORBIT.zip"), 0)]
        self.assertEqual(sorted(names, key=material_last), names[::-1])
        data = archive(**{"SKY_MOON_MAT&TEX.unitypackage": package([("pathname", "Assets/X/Tex/UV.png")])})
        self.assertIn("reason", self.check(names[0][0], data))
        catalog = [dict(id="sky", cat="2", name=item["name"], tags=item["tags"])]
        r = self.check(names[0][0], data, catalog)
        self.assertEqual((r["name"], r["sub"], r["existing"]), ("SKY MOON", "Common", "sky"))

    def test_no_product_title(self):
        data = archive(**{"model.unitypackage": package([("pathname", "Assets/Shop/Model/衣装/Jacket.prefab")])})
        r = self.check("다운로드.zip", data)
        self.assertEqual(r["name"], "재킷 " + sha256(data).hexdigest()[:10])
        self.assertEqual(r["sub"], "Fullpack")

    def test_insufficient_conflicting_and_other_assets(self):
        for member in ["Soft_Hair.prefab", "Skin.fbx", "Tool.prefab", "GLOVES.mat", "halo.mat"]:
            data = archive(**{"item.unitypackage": package([("pathname", "Assets/Example/" + member)])})
            self.assertIn("reason", self.check("Amber.zip", data))
        data = archive(**{"item.unitypackage": package([("pathname", "Assets/Example/Orbit/Skirt.prefab")])})
        self.assertIn("reason", self.check("Amber_Airi.zip", data))
        self.assertIn("reason", self.check("Amber.zip", data, [dict(id="1", cat="5", name="Amber")]))
        self.assertIn("reason", self.check("Amber.zip", data, [dict(id=str(i), cat="2", name="Amber")
                                                                for i in [1, 2]]))
        mixed = archive(**{f"{name}.unitypackage": package([("pathname", "Assets/Shop/Coat.prefab")])
                           for name in ["Hazel", "Violet"]})
        self.assertIn("reason", self.check("data.zip", mixed))

    def test_plain_zip_files_and_nested_validation(self):
        r = self.check("Sky_Dress.zip", archive(**{"Orbit_Skirt.png": b"sample", "Blouse.mat": b"test"}))
        self.assertEqual(r["sub"], "Orbit")
        self.assertTrue({"블라우스", "드레스", "스커트"}.issubset(r["tags"]))
        with self.assertRaisesRegex(ValueError, "내부 ZIP"):
            self.check("기믹__별빛__Common.zip", archive(**{"A.zip": archive(**{"x.exe": b"test"})}))

    def test_manual_and_gimmick(self):
        data = archive(**{"package.unitypackage": package([("pathname", "Assets/Example/Orbit/Skirt.prefab")])})
        self.assertEqual(self.check("Amber__Airi.zip", data)["sub"], "Airi")
        self.assertEqual(self.check("기믹__별빛__Common.zip", data)["cat"], "8")


@unittest.skipUnless(os.name == "nt" and HERE.name == "tests", "Windows portable app")
class PortableArchiveTest(unittest.TestCase):
    def test_inbox(self):
        import intake as app
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app.prepare(root, lambda _: None)
            source = root / app.INBOX
            files = {
                "Lyric_Mat_Tex.zip": archive(**{"tex/uv.png": b"texture"}),
                "Lyric_Shinano.zip": archive(**{"pack.unitypackage": package([
                    ("pathname", "Assets/Example/Lyric/Shinano/VarsityJacket.prefab")])}),
                "Lyric_Milltina.zip": archive(**{"model.zip": archive(**{"Jacket_Milltina.fbx": b"sample"})}),
            }
            for name, data in files.items():
                (source / name).write_bytes(data)
            held = source / "Other.zip"
            held.write_bytes(archive(**{"Hair.prefab": b"other"}))
            app.organize(root, False, lambda _: None)
            products = app.library(root / app.APP)[0]["products"]
            self.assertEqual(len(products), 1)
            product = products[0]
            self.assertEqual(product["name"], "Lyric")
            self.assertIn("재킷", product["tags"])
            self.assertEqual({f["sub"] for f in product["files"]}, {"Common", "Shinano", "Milltina"})
            for f in product["files"]:
                dst = root / product["folder"] / f["sub"] / f["name"]
                self.assertEqual(dst.read_bytes(), files[f["name"]])
            self.assertTrue(held.exists())


if __name__ == "__main__":
    unittest.main()

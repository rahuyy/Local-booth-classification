"""Exercise the portable catalog with a fake handler and temporary folders only."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import intake as app


def quiet(_):
    pass


@unittest.skipUnless(os.name == "nt", "Windows wardrobe locking")
class LinkTest(unittest.TestCase):
    def setUp(self):
        mock = patch.object(app, "file_links", autospec=True)
        self.links = mock.start()
        self.addCleanup(mock.stop)
        self.spec = dict(scheme="boothcloset-" + "a" * 16, ticket="b" * 32, inside=True)
        self.links.install.return_value = self.spec
        self.links.active.return_value = None
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve() / "옷장 #1"
        self.root.mkdir()
        self.local = self.root / app.LOCAL
        app.prepare(self.root, quiet)

    def catalog(self, root=None):
        root = root or self.root
        state = json.loads((root / app.LOCAL / app.STATE).read_bytes())
        for name in (app.APP, app.CSV):
            self.assertEqual(state["meta"][name], app.digest(root / name))
        return app.read_json((root / app.APP).read_text("utf-8"), "data")

    def test_explicit_install_organize_and_disconnect(self):
        self.links.install.assert_not_called()
        self.assertNotIn("openFiles", self.catalog())
        editor = str(self.root.parent / "Test Editor" / "Unity.exe")
        app.configure_links(self.root, quiet, connect=True, editor=editor)
        self.links.install.assert_called_once_with(self.root, app.APP, self.local,
                                                  inside=True, editor=editor)
        self.assertEqual(self.catalog()["openFiles"], self.spec)
        self.links.active.return_value = self.spec
        with ZipFile(self.root / app.INBOX / "Mock_Dress__Airi.zip", "w") as archive:
            archive.writestr("outfit.unitypackage", b"test")
        app.organize(self.root, False, quiet)
        data = self.catalog()
        self.assertEqual(data.pop("openFiles"), self.spec)
        self.assertEqual(len(data["products"]), 1)
        app.configure_links(self.root, quiet, connect=False)
        self.links.disconnect.assert_called_once_with(self.root, app.APP)
        self.assertEqual(self.catalog(), data)
        self.links.install.assert_called_once()

    def test_copy_does_not_inherit_ticket(self):
        app.configure_links(self.root, quiet, connect=True)
        other = self.root.with_name("다른 옷장")
        shutil.copytree(self.root, other)
        self.links.active.side_effect = lambda root, _: self.spec if root == self.root else None
        app.prepare(other, quiet)
        self.assertNotIn("openFiles", self.catalog(other))
        self.assertEqual(self.catalog()["openFiles"], self.spec)
        self.links.install.assert_called_once()
        self.links.disconnect.assert_not_called()

    def test_no_new_files_and_binding_unavailable(self):
        app.configure_links(self.root, quiet, connect=True)
        self.links.active.side_effect = OSError("unavailable")
        app.organize(self.root, False, quiet)
        self.assertNotIn("openFiles", self.catalog())
        self.links.install.assert_called_once()
        self.links.disconnect.assert_not_called()

    def test_refresh_without_new_files(self):
        original = app.render
        with patch.object(app, "render", side_effect=lambda *args: original(*args) + b"\n"):
            app.prepare(self.root, quiet)
        old = app.digest(self.root / app.APP)
        app.prepare(self.root, quiet)
        self.assertNotEqual(old, app.digest(self.root / app.APP))
        self.assertNotIn("openFiles", self.catalog())
        with patch.object(app, "commit") as commit:
            app.prepare(self.root, quiet)
            commit.assert_not_called()
        self.links.install.assert_not_called()
        self.links.disconnect.assert_not_called()

    def test_changed_documents_block_registration(self):
        for name in (app.APP, app.CSV):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            for connect in (True, False):
                with self.assertRaises(app.Halt):
                    app.configure_links(self.root, quiet, connect=connect)
            self.assertEqual(path.read_bytes(), original + b" ")
            path.write_bytes(original)
        self.links.install.assert_not_called()
        self.links.disconnect.assert_not_called()

    def test_interrupted_refresh_then_recover_without_stale_ticket(self):
        original = app.replace_document

        def interrupted(target, content, expected):
            if target.name == app.STATE:
                raise OSError("interrupted")
            return original(target, content, expected)

        with patch.object(app, "replace_document", interrupted), self.assertRaises(OSError):
            app.configure_links(self.root, quiet, connect=True)
        with self.assertRaises(app.Halt):
            app.configure_links(self.root, quiet, connect=False)
        self.links.disconnect.assert_not_called()
        app.organize(self.root, False, quiet)
        self.assertNotIn("openFiles", self.catalog())
        self.assertFalse((self.local / app.PENDING).exists())


if __name__ == "__main__":
    unittest.main()

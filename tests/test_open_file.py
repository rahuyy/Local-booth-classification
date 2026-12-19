"""Tests never change associations or open real applications."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import open_file as op


class DispatchTest(unittest.TestCase):
    """Exercise the real URL parser and worker without a drive, GUI, or event loop."""

    def setUp(self):
        spec = dict(scheme="boothcloset-" + "a" * 16, ticket="d" * 32, inside=True)
        self.binding = {"openFiles": spec}
        self.url = spec["scheme"] + "://open/" + spec["ticket"] + "/demo/0/file"
        self.root = Path("library")
        self.package = self.root / "sample.unitypackage"
        self.send = Mock()
        self.catalog = self.mock_handler("read_catalog", return_value=(self.root, {}, {}))
        self.entry = self.mock_handler("resolve_entry", return_value=(self.package, None))
        self.record = self.mock_handler("record")
        self.windows = self.mock_handler("windows", return_value=[])
        self.launch = self.mock_handler("launch", return_value=None)
        self.clock = self.mock_handler("time")
        self.clock.monotonic.side_effect = [0, 0.1, 60]

    def mock_handler(self, name, **kwargs):
        replacement = patch.object(op, name, **kwargs)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def test_new_import_window(self):
        self.windows.side_effect = [[101], [101, 202]]
        op.dispatch(self.url, self.binding, self.send)
        self.entry.assert_called_once_with(self.root, {}, ("demo", 0, None))
        self.launch.assert_called_once_with(self.package, self.binding)
        self.assertEqual([c.args[0] for c in self.send.call_args_list], ["status", "status", "window"])
        self.send.assert_called_with("window", 202)
        self.clock.sleep.assert_not_called()

    def test_single_existing_zip_window_is_reused(self):
        archive = self.root / "sample.zip"
        self.entry.return_value = (archive, None)
        self.windows.return_value = [303]
        op.dispatch(self.url, self.binding, self.send)
        self.launch.assert_called_once_with(archive, self.binding)
        self.send.assert_called_with("window", 303)

    def test_old_import_window_times_out_with_file_location(self):
        self.windows.return_value = [101]
        op.dispatch(self.url, self.binding, self.send)
        self.clock.sleep.assert_called_once()
        self.record.assert_called_with("window-unconfirmed")
        event, (message, path) = self.send.call_args.args
        self.assertEqual(event, "fallback")
        self.assertIn("Unity", message)
        self.assertEqual(path, self.package)
        self.assertNotIn(call("window", 101), self.send.call_args_list)
        self.launch.assert_called_once_with(self.package, self.binding)

    def test_nonzero_editor_exit_reports_error(self):
        self.launch.return_value = Mock()
        self.launch.return_value.poll.return_value = 1
        op.dispatch(self.url, self.binding, self.send)
        self.assertEqual(self.send.call_args.args[0], "error")
        self.assertIn("Unity", self.send.call_args.args[1])
        self.record.assert_called_with("error-ValueError")
        self.clock.sleep.assert_not_called()

    def test_launch_failure_hides_exception_details(self):
        self.launch.side_effect = FileNotFoundError("internal-path")
        op.dispatch(self.url, self.binding, self.send)
        self.send.assert_called_with("error", op.friendly_error(FileNotFoundError()))
        self.record.assert_called_with("error-FileNotFoundError")
        self.assertNotIn("internal-path", str(self.send.call_args_list))

    def test_invalid_url_stops_before_catalog_or_launch(self):
        for url in (self.url + "?file=other", self.url.replace("d" * 32, "b" * 32)):
            with self.subTest(url=url):
                self.send.reset_mock()
                op.dispatch(url, self.binding, self.send)
                self.send.assert_called_once_with("error", op.INVALID)
                self.catalog.assert_not_called()
                self.windows.assert_not_called()
                self.launch.assert_not_called()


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

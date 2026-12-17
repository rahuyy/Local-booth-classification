"""Open only a catalog entry selected by the local wardrobe. No URL paths or commands."""
import ctypes
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

HOME = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HOME))
from package_cache import extract_package

URL = re.compile(r"(boothcloset-[a-f0-9]{16})://open/([a-f0-9]{32})/([A-Za-z0-9_-]{1,80})/"
                 r"(0|[1-9]\d{0,5})/(file|0|[1-9]\d{0,4})", re.ASCII)
INVALID = "옷장에서 파일을 다시 선택해 주세요."
CHANGED = "파일이나 옷장 목록이 변경되었습니다. 새로고침 후 다시 선택해 주세요."


def require(ok, msg=INVALID):
    if not ok:
        raise ValueError(msg)


def local(path, directory=False):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024,
            "연결된 파일과 폴더는 열 수 없습니다.")
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    return info


def folder(path):
    require(path.is_absolute() and re.fullmatch(r"[A-Za-z]:", path.drive)
            and path.parent != path and ".." not in path.parts, "이 PC에 연결된 옷장 폴더를 지정하세요.")
    for part in (*reversed(path.parents), path):
        local(part, True)
    require(path.resolve(strict=True) == path)
    return path


def serial(path):
    volume = ctypes.c_uint32()
    ok = ctypes.windll.kernel32.GetVolumeInformationW(path.anchor, None, 0, ctypes.byref(volume),
                                                      None, None, None, 0)
    require(ok, "옷장이 있는 드라이브를 연결해 주세요.")
    return volume.value


def parse_link(url, binding):
    found = URL.fullmatch(url)
    require(found)
    scheme, ticket, pid, idx, item = found.groups()
    spec = binding["openFiles"]
    require(scheme == spec["scheme"] and hmac.compare_digest(ticket, spec["ticket"]))
    require(item == "file" or spec["inside"] is True)
    return pid, int(idx), None if item == "file" else int(item)


def read_catalog(binding):
    root = folder(Path(binding["root"]))
    require(serial(root) == binding["volume"], "등록한 옷장 드라이브를 연결해 주세요.")
    app = binding["app"]
    require(app in ("BOOTH 옷장.html", "00_BOOTH 옷장.html"))
    work = folder(Path(binding["stateDir"]))
    require(not os.path.lexists(work / "pending.json"), "옷장 정리를 마친 뒤 다시 시도하세요.")
    require(local(work / "state.json").st_size < 32 * 1024**2)
    state = json.loads((work / "state.json").read_bytes())
    catalog = root / app
    require(local(catalog).st_size <= 512 * 1024**2, CHANGED)
    raw = catalog.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == state["meta"][app], CHANGED)
    mark = b'<script type="application/json" id="data">'
    require(raw.count(mark) == 1, CHANGED)
    start = raw.index(mark) + len(mark)
    data = json.loads(raw[start:raw.index(b"</script>", start)])
    require(data.get("openFiles") == binding["openFiles"], CHANGED)
    return root, data, state.get("lookup", {})


def segment(value):
    require(isinstance(value, str) and value and value not in (".", "..")
            and value == value.rstrip(" .") and not Path(value).is_reserved()
            and not re.search(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', value))
    return value


def resolve_entry(root, data, selection):
    pid, idx, member_id = selection
    matches = [p for p in data["products"] if p["id"] == pid]
    require(len(matches) == 1 and not matches[0].get("user"))
    p = matches[0]
    require(0 <= idx < len(p["files"]))
    entry = p["files"][idx]
    parts = re.split(r"[/\\]", p["folder"])
    require(len(parts) == 2 and re.fullmatch(r"(?:0[1-9]|10|99)\. .+", parts[0]))
    if entry["sub"]:
        parts.append(entry["sub"])
    dest = root
    for value in parts:
        dest = dest / segment(value)
        local(dest, True)
    path = dest / segment(entry["name"])
    ext = path.suffix.lower()
    require(ext in (".zip", ".unitypackage"))
    info = local(path)
    require(0 < info.st_size == entry["bytes"] and path.resolve(strict=True).is_relative_to(root), CHANGED)
    if member_id is None:
        return path, None
    require(ext == ".zip" and 0 <= member_id < len(entry["members"]))
    member = entry["members"][member_id]
    require(not entry.get("openOuterOnly") and isinstance(member, str) and member.lower().endswith((".unitypackage", ".zip")))
    require(not any(part == "__MACOSX" or part.startswith("._") for part in member.split("/")))
    return path, member


def resolve(url, binding):
    selection = parse_link(url, binding)
    root, data, lookup = read_catalog(binding)
    path, member = resolve_entry(root, data, selection)
    # Older local libraries keep the original SHA-256 for most archives.
    relative = str(path.relative_to(root))
    expected = next((sha for sha, name in lookup.items() if name == relative), None)
    if expected:
        h = hashlib.sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                h.update(block)
        require(h.hexdigest() == expected, CHANGED)
    if member is None:
        return path
    cache = root / ".booth-open-cache"
    cache.mkdir(exist_ok=True)
    folder(cache)
    return extract_package(path, member, cache)


def launch(path, binding):
    """Use the Windows open action. Never import assets automatically."""
    editor = binding.get("editor")
    if path.suffix.lower() == ".unitypackage" and editor:
        exe = Path(editor)
        require(exe.name.lower() == "unity.exe" and exe.is_absolute(), "Unity 에디터 위치를 확인하세요.")
        local(exe)
        subprocess.Popen([str(exe), "-openfile", str(path)], cwd=str(exe.parent))
    else:
        os.startfile(str(path), "open")


def main():
    if len(sys.argv) != 2 or not URL.fullmatch(sys.argv[1]):
        return
    try:
        cfg = HOME / "binding.json"
        local(cfg)
        binding = json.loads(cfg.read_bytes())
        if not hmac.compare_digest(URL.fullmatch(sys.argv[1])[2], binding["openFiles"]["ticket"]):
            return
        path = resolve(sys.argv[1], binding)
        if path is not None:
            launch(path, binding)
        return
    except FileNotFoundError:
        msg = "옷장 드라이브와 원본 파일, 연결 프로그램의 위치를 확인하세요."
    except ValueError as exc:
        msg = str(exc) or INVALID
    except OSError:
        msg = "파일을 열 수 없습니다. 드라이브와 Windows의 ZIP·Unity 패키지 연결 앱을 확인하세요."
    except (KeyError, IndexError, TypeError, RuntimeError):
        msg = CHANGED
    ctypes.windll.user32.MessageBoxW(None, msg[:400], "BOOTH 옷장 · 파일 열기", 0x30)


if __name__ == "__main__":
    main()

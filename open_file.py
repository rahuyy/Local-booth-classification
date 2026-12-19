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
import time

HOME = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HOME))

def extract_package(*args):
    from package_cache import extract_package as extract
    return extract(*args)

URL = re.compile(r"(boothcloset-[a-f0-9]{16})://open/([a-f0-9]{32})/([A-Za-z0-9_-]{1,80})/"
                 r"(0|[1-9]\d{0,5})/(file|0|[1-9]\d{0,4})/?", re.ASCII)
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


def resolve(url, binding, progress=lambda stage, text: None):
    selection = parse_link(url, binding)
    root, data, lookup = read_catalog(binding)
    path, member = resolve_entry(root, data, selection)
    # Older local libraries keep the original SHA-256 for most archives.
    progress("verifying", "원본 확인 중\n" + path.name)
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
    progress("extracting", "선택한 Unity 패키지를 준비합니다.\n" + member)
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
        return subprocess.Popen([str(exe), "-openfile", str(path)], cwd=str(exe.parent))
    else:
        os.startfile(str(path), "open")


def record(stage):
    """Keep only times and outcome codes. Never log a URL, ticket, or file name."""
    try:
        log = HOME / "opening.log"
        if os.path.lexists(log) and local(log).st_nlink != 1:
            return
        mode = "w" if log.exists() and log.stat().st_size > 65536 else "a"
        with log.open(mode, encoding="ascii") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(os.getpid()) + " " + stage + "\n")
    except (OSError, ValueError):
        pass


def windows(path):
    """Find matching visible windows, including minimized ones."""
    from ctypes import wintypes as w
    user = ctypes.windll.user32
    result = []
    unity = path.suffix.lower() == ".unitypackage"

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def collect(hwnd, _):
        handle = w.HWND(hwnd)
        if user.IsWindowVisible(handle):
            buf = ctypes.create_unicode_buffer(1024)
            user.GetWindowTextW(handle, buf, len(buf))
            title = buf.value.casefold()
            if unity:
                user.GetClassNameW(handle, buf, len(buf))
                if buf.value.startswith("Unity") and any(
                        s in title for s in ("import unity package", "패키지 임포트", "패키지 가져오기")):
                    result.append(hwnd)
            elif title.startswith(path.name.casefold()) or (
                    path.name.casefold() in title and any(s in title for s in ("반디집", "bandizip", "7-zip", "winrar"))):
                result.append(hwnd)
        return True
    user.EnumWindows(collect, 0)
    return result


def reveal(hwnd):
    from ctypes import wintypes as w
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = w.HWND
    target = w.HWND(hwnd)
    if user.IsIconic(target):
        user.ShowWindowAsync(target, 9)  # SW_RESTORE
    if user.GetForegroundWindow() == hwnd or user.SetForegroundWindow(target):
        return True
    user.FlashWindow(target, True)
    return False


def notify(msg):
    ctypes.windll.user32.MessageBoxW(None, msg[:400], "BOOTH 옷장 · 파일 열기", 0x50030)


def friendly_error(exc):
    if isinstance(exc, FileNotFoundError):
        return "옷장 드라이브와 원본 파일, 연결 프로그램의 위치를 확인하세요."
    if isinstance(exc, OSError):
        return "파일을 열 수 없습니다. 드라이브와 연결 앱을 확인하세요."
    if isinstance(exc, ValueError) and str(exc):
        return str(exc)[:300]
    return "파일 연결을 확인하지 못했습니다. 옷장을 새로고침한 뒤 다시 실행하세요."


def dispatch(url, binding, send):
    """Carry out slow disk operations off the progress window's event loop."""
    try:
        def progress(stage, text):
            record(stage)
            send("status", text)
        path = resolve(url, binding, progress)
        if path is None:
            record("cancelled")
            send("done", "")
            return
        unity = path.suffix.lower() == ".unitypackage"
        label = "Unity 가져오기 창" if unity else "압축 프로그램 창"
        progress("unity" if unity else "zip", label + "을 기다리고 있습니다.")
        before = set(windows(path))
        process = launch(path, binding)
        deadline = time.monotonic() + (12 if unity else 4)
        while time.monotonic() < deadline:
            visible = windows(path)
            candidates = [h for h in visible if h not in before]
            if not candidates and not unity and len(visible) == 1:
                candidates = visible
            if candidates:
                send("window", candidates[0])
                return
            if process is not None and process.poll() not in (0, None):
                raise ValueError("Unity가 파일 열기를 마치지 못했습니다. 편집기에서 열려 있는 대화상자를 확인하세요.")
            time.sleep(.12)
        record("window-unconfirmed")
        if unity:
            text = ("Unity에 전달했지만 새 가져오기 창을 확인하지 못했습니다.\n"
                    "열려 있는 프로젝트에서 Import 창을 확인하세요. 직접 가져오려면 아래에서 파일 위치를 열 수 있습니다.")
        else:
            text = ("Windows에 전달했지만 ZIP 창을 확인하지 못했습니다.\n"
                    "다른 창 뒤에 있는지 확인하거나 아래에서 파일 위치를 여세요.")
        send("fallback", (text, path))
    except Exception as exc:
        record("error-" + type(exc).__name__)
        send("error", friendly_error(exc))


def show(url, binding):
    import tkinter as tk
    from tkinter import ttk
    from queue import Queue, Empty
    import threading
    q = Queue()
    win = tk.Tk()
    win.title("BOOTH 옷장 · 파일 열기")
    win.resizable(False, False)
    frame = ttk.Frame(win, padding=18)
    frame.grid()
    label = ttk.Label(frame, text="옷장 목록을 확인하고 있습니다.", wraplength=375, width=47,
                      font=("Malgun Gothic", 10))
    label.grid(sticky="ew", pady=(0, 12))
    bar = ttk.Progressbar(frame, mode="indeterminate")
    bar.grid(sticky="ew")
    bar.start(12)
    controls = ttk.Frame(frame)
    controls.grid(sticky="e")
    win.update_idletasks()
    x = max(0, (win.winfo_screenwidth()-win.winfo_reqwidth())//2)
    y = max(0, (win.winfo_screenheight()-win.winfo_reqheight())//2)
    win.geometry(f"+{x}+{y}")
    win.attributes("-topmost", True)
    win.lift()
    win.after(1000, lambda: win.attributes("-topmost", False))
    win.protocol("WM_DELETE_WINDOW", win.withdraw)

    def finish(text, path=None):
        bar.stop()
        bar.grid_remove()
        label.configure(text=text)
        if path is not None:
            def select_file():
                try:
                    local(path)
                    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
                    subprocess.Popen([str(explorer), "/select,", str(path)])
                    win.destroy()
                except (ValueError, OSError):
                    label.configure(text="파일 위치를 열 수 없습니다. 드라이브 연결을 확인하세요.")
            ttk.Button(controls, text="파일 위치 열기", command=select_file).pack(side="left", padx=8)
        ttk.Button(controls, text="닫기", command=win.destroy).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.bind("<Escape>", lambda _: win.destroy())
        win.deiconify()
        win.lift()
        win.attributes("-topmost", True)
        win.after(1400, lambda: win.attributes("-topmost", False))

    def poll():
        try:
            while True:
                action, value = q.get_nowait()
                if action == "status":
                    label.configure(text=value)
                elif action == "window":
                    win.withdraw()
                    if reveal(value):
                        record("foreground")
                        win.destroy()
                    else:
                        record("background")
                        finish("창이 열렸습니다. 작업 표시줄에서 깜박이는 창을 선택하세요.")
                    return
                elif action == "done":
                    win.destroy()
                    return
                elif action == "fallback":
                    finish(*value)
                    return
                elif action == "error":
                    finish(value)
                    return
        except Empty:
            win.after(55, poll)
    win.after(50, poll)
    threading.Thread(target=dispatch, args=(url, binding, lambda *v: q.put(v)), daemon=False).start()
    win.mainloop()


def main():
    record("received")
    try:
        require(len(sys.argv) == 2, INVALID)
        url = sys.argv[1]
        cfg = HOME / "binding.json"
        local(cfg)
        binding = json.loads(cfg.read_bytes())
        parse_link(url, binding)
        record("validated")
        show(url, binding)
    except Exception as exc:
        record("startup-" + type(exc).__name__)
        notify(friendly_error(exc))


if __name__ == "__main__":
    main()

"""Optional per-user file opening. Registration happens only on explicit action."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import uuid

from open_file import folder, local, require, serial

SOURCE = Path(__file__).resolve().parent
FILES = ("members.py", "package_cache.py", "open_file.py", "quick_open.py")


def _place(root, app):
    root = folder(Path(root))
    key = hashlib.sha256(os.path.normcase(str(root / app)).encode("utf-8")).hexdigest()[:16]
    parent = folder(Path(os.environ["LOCALAPPDATA"])) / "BoothClosetOpen"
    return parent / key, "boothcloset-" + key


def _read(home):
    if not os.path.lexists(home):
        return None
    folder(home)
    path = home / "binding.json"
    if not os.path.lexists(path):
        return None
    require(local(path).st_size < 32768)
    return json.loads(path.read_bytes())


def _key(scheme):
    require(re.fullmatch("boothcloset-[0-9a-f]{16}", scheme))
    return "Software\\Classes\\" + scheme


def _command(scheme):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _key(scheme) + r"\shell\open\command") as key:
            return winreg.QueryValueEx(key, "")[0]
    except FileNotFoundError:
        return ""


def _registered(scheme):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _key(scheme)) as reg:
            return winreg.QueryValueEx(reg, "BoothClosetOwner")[0]
    except FileNotFoundError:
        return None


def active(root, app):
    """An HTML copy does not grant permission to register a new folder."""
    if os.name != "nt":
        return None
    home, scheme = _place(root, app)
    cfg = _read(home)
    if (not cfg or cfg.get("app") != app or cfg.get("root") != str(root)
            or cfg.get("volume") != serial(root) or _registered(scheme) != str(home)
            or _command(scheme) != cfg.get("command") or not cfg.get("command")):
        return None
    for name in FILES:
        path = home / name
        if not path.is_file() or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != cfg.get("hashes", {}).get(name):
            return None
    return cfg["openFiles"]


def _publish(path, data, old=None):
    if os.path.lexists(path):
        local(path)
        b = path.read_bytes()
        if b == data:
            return
        require(old and hashlib.sha256(b).hexdigest() == old, "기존 연결 도구 파일이 변경되었습니다.")
    else:
        old = None
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    with tmp.open("xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    require(tmp.read_bytes() == data)
    if old:
        require(hashlib.sha256(path.read_bytes()).hexdigest() == old)
        os.replace(tmp, path)
    else:
        os.rename(tmp, path)


def install(root, app, state_dir, inside=True, editor=""):
    import winreg
    root = folder(Path(root))
    folder(Path(state_dir))
    local(root / app)
    local(Path(state_dir) / "state.json")
    home, scheme = _place(root, app)
    base = _key(scheme)
    python = Path(sys.executable).with_name("pythonw.exe")
    local(python)
    if editor:
        exe = Path(editor)
        require(exe.is_absolute() and exe.name.lower() == "unity.exe")
        local(exe)
    existing = _read(home)
    command = f'"{python}" -I -S -B -X utf8 "{home / "open_file.py"}" "%1"'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base):
            require(_registered(scheme) == str(home) and existing
                    and _command(scheme) == existing["command"], "이미 다른 연결 프로그램이 있습니다.")
    except FileNotFoundError:
        pass
    if existing:
        require(existing["root"] == str(root) and existing["app"] == app)
    for d in (home.parent, home):
        d.mkdir(exist_ok=True)
        folder(d)
    old_files = (existing or {}).get("hashes", {})
    hashes = {}
    for name in FILES:
        b = (SOURCE / name).read_bytes()
        _publish(home / name, b, old_files.get(name))
        hashes[name] = hashlib.sha256(b).hexdigest()
    previous = (existing or {}).get("openFiles", {})
    same = existing and _registered(scheme) == str(home) and existing["volume"] == serial(root)
    ticket = previous.get("ticket", "") if same else ""
    spec = dict(scheme=scheme, ticket=ticket if re.fullmatch("[a-f0-9]{32}", ticket) else secrets.token_hex(16),
                inside=bool(inside))
    cfg = dict(root=str(root), stateDir=str(state_dir), app=app, volume=serial(root), openFiles=spec,
               command=command, editor=str(editor), hashes=hashes)
    target = home / "binding.json"
    prior = hashlib.sha256(target.read_bytes()).hexdigest() if existing else None
    _publish(target, json.dumps(cfg, ensure_ascii=False).encode("utf8"), prior)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as reg:
        for key, val in (("", "URL:BOOTH Closet"), ("URL Protocol", ""), ("BoothClosetOwner", str(home))):
            winreg.SetValueEx(reg, key, 0, winreg.REG_SZ, val)
        with winreg.CreateKey(reg, r"shell\open\command") as cmd:
            winreg.SetValueEx(cmd, "", 0, winreg.REG_SZ, command)
    require(active(root, app) == spec)
    return spec


def disconnect(root, app):
    """Unregister only our unchanged handler for this library."""
    import winreg
    home, scheme = _place(root, app)
    cfg = _read(home)
    if not cfg or _registered(scheme) is None:
        return
    require(cfg.get("app") == app and cfg.get("root") == str(root)
            and _registered(scheme) == str(home) and _command(scheme) == cfg["command"],
            "등록 정보가 변경되어 해제하지 않았습니다.")
    base = _key(scheme)
    for suffix in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base + suffix)


def open_catalog(root, app):
    """Use the installed local session only after an explicit file-link setup."""
    if not active(root, app):
        os.startfile(str(root / app))
        return
    import subprocess
    home, _ = _place(root, app)
    python = Path(sys.executable).with_name("pythonw.exe")
    local(python)
    subprocess.Popen([str(python), "-I", "-S", "-B", "-X", "utf8",
                      str(home / "quick_open.py")], cwd=str(home))

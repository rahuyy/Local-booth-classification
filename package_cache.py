"""Cache a single Unity package without importing it or unpacking its assets."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import shutil
import stat
import struct
import tarfile
import tempfile
import unicodedata
import zipfile
import zlib

from members import _check_path, _name, _zip

_MB = 1024 * 1024
_LIMIT = 1024 * _MB
_RESERVE = 256 * _MB
_SAMPLE = 64 * _MB


def _require(value, message="손상되었거나 지원하지 않는 유니티 패키지입니다."):
    if not value:
        raise ValueError(message)


def _local(path, directory=False):
    path = path.absolute()
    _require(".." not in path.parts, "상위 경로는 사용할 수 없습니다.")
    for p in [*reversed(path.parents), path]:
        info = p.lstat()
        _require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024,
                 "연결된 경로는 사용할 수 없습니다.")
    _require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode),
             "파일이나 폴더의 종류를 확인해 주세요.")
    return info


def _choose(archive, member, nested=False):
    target = unicodedata.normalize("NFC", member.replace("\\", "/"))
    _check_path(target)
    _require(target.lower().endswith(".zip" if nested else ".unitypackage"), "유니티 패키지만 열 수 있습니다.")
    matches = []
    for item in archive.infolist():
        name = item.orig_filename
        if not item.flag_bits & 0x800:
            name = _name(name.encode("cp437"), False)
        if unicodedata.normalize("NFC", name.replace("\\", "/")) == target:
            matches.append(item)
    _require(len(matches) == 1, "ZIP에서 요청한 패키지를 하나로 확인할 수 없습니다.")
    item = matches[0]
    _require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
             "지원하지 않는 ZIP 압축 방식입니다.")
    _require(20 <= item.file_size <= _LIMIT and item.compress_size <= _LIMIT + _MB
             and item.file_size <= max(_MB, item.compress_size * 100),
             "패키지 크기 또는 압축률이 자동 추출 한도를 넘었습니다.")
    return item


def _copy_hash(src, expected, dst=None):
    h, size = hashlib.sha256(), 0
    while block := src.read(_MB):
        size += len(block)
        _require(size <= expected)
        h.update(block)
        if dst is not None:
            dst.write(block)
    _require(size == expected)
    return h.hexdigest()


def _sample(path):
    # Check only a bounded tar prefix. The outer ZIP CRC covers the entire package.
    with path.open("rb") as src:
        src.seek(-4, 2)
        _require(int.from_bytes(src.read(4), "little") % 512 == 0)
        src.seek(0)
        with gzip.GzipFile(fileobj=src, mode="rb") as stream:
            for _ in range(2048):
                header = stream.read(512)
                if header == bytes(512) or stream.tell() >= _SAMPLE:
                    break
                _require(len(header) == 512)
                entry = tarfile.TarInfo.frombuf(header, "utf-8", "strict")
                _require(entry.type in (b"0", b"\0", b"5") and entry.size >= 0)
                _require(not entry.name.startswith("/") and ".." not in entry.name.split("/"))
                padded = (entry.size + 511) // 512 * 512
                if stream.tell() + padded > _SAMPLE:
                    break
                if entry.name.endswith("/pathname") and entry.isfile():
                    _require(0 < entry.size <= 4096)
                    data = stream.read(padded)
                    _require(len(data) == padded)
                    asset = data[:entry.size].decode("utf-8-sig").rstrip("\0\r\n")
                    parts = asset.replace("\\", "/").split("/")
                    _require(parts[0] == "Assets" and len(parts) > 1 and
                             all(p not in ("", ".", "..") and not any(c in p for c in ":\0\r\n")
                                 for p in parts))
                    # Check the gzip trailer for short packages without fully expanding large ones.
                    stream.read(min(_MB, max(0, _SAMPLE - stream.tell())))
                    return
                while padded:
                    block = stream.read(min(padded, _MB))
                    _require(block)
                    padded -= len(block)
    raise ValueError("유니티 패키지 앞부분에서 Assets 경로를 확인할 수 없습니다.")


def _cache(z, item, cache):
    with z.open(item) as src:
        digest = _copy_hash(src, item.file_size)
    target = cache / (digest + ".unitypackage")
    if os.path.lexists(target):
        info = _local(target)
        _require(info.st_nlink == 1 and info.st_size == item.file_size, "캐시 파일이 변경되었습니다.")
        with target.open("rb") as src:
            _require(os.path.samestat(info, os.fstat(src.fileno()))
                     and _copy_hash(src, item.file_size) == digest, "기존 캐시의 내용이 다릅니다.")
        _sample(target)
        return target
    _require(shutil.disk_usage(cache).free >= item.file_size + _RESERVE,
             "캐시 드라이브에 패키지 크기와 256MB 이상의 여유 공간이 필요합니다.")
    temp = tempfile.NamedTemporaryFile(dir=cache, suffix=".part", delete=False)
    stage = Path(temp.name)
    identity = os.fstat(temp.fileno())
    try:
        with temp, z.open(item) as src:
            _require(_copy_hash(src, item.file_size, temp) == digest)
            temp.flush()
            os.fsync(temp.fileno())
        _sample(stage)
        _require(os.path.samestat(identity, _local(stage)))
        if os.name == "nt":
            os.rename(stage, target)  # Windows refuses to replace an existing destination.
        else:
            os.link(stage, target)
        return target
    finally:
        if os.path.lexists(stage) and os.path.samestat(identity, stage.lstat()):
            stage.unlink()


def _pick(names):
    if len(names) == 1:
        return names[0]
    import tkinter as tk
    from tkinter import ttk
    win = tk.Tk()
    win.title("BOOTH 옷장 · Unity 패키지 선택")
    win.geometry("650x340")
    win.attributes("-topmost", True)
    win.after(1500, lambda: win.attributes("-topmost", False))
    ttk.Label(win, text="Unity에서 열 패키지를 선택하세요.").pack(anchor="w", padx=16, pady=12)
    box = tk.Listbox(win, font=("Malgun Gothic", 10), activestyle="none")
    box.pack(fill="both", expand=True, padx=16)
    for name in names:
        box.insert("end", name)
    result = []
    def choose(event=None):
        if box.curselection():
            result.append(names[box.curselection()[0]])
            win.destroy()
    box.bind("<Double-Button-1>", choose)
    box.bind("<Return>", choose)
    win.bind("<Escape>", lambda e: win.destroy())
    ttk.Button(win, text="Unity에서 열기", command=choose).pack(side="right", padx=16, pady=10)
    ttk.Button(win, text="취소", command=win.destroy).pack(side="right")
    win.mainloop()
    return result[0] if result else None


def _nested(z, member, cache):
    item = _choose(z, member, nested=True)
    _require(item.file_size <= 128 * _MB, "내부 ZIP이 128MB를 넘습니다. ZIP 열기로 직접 확인하세요.")
    with io.BytesIO() as inner, z.open(item) as stream:
        _copy_hash(stream, item.file_size, inner)
        names = [n for n in _zip(inner, item.file_size) if n.lower().endswith(".unitypackage")]
        _require(names, "내부 ZIP에서 Unity 패키지를 찾지 못했습니다.")
        chosen = _pick(names)
        if chosen:
            with zipfile.ZipFile(inner) as child:
                return _cache(child, _choose(child, chosen), cache)
    return None


def extract_package(archive: Path, member: str, cache: Path) -> Path | None:
    """Read one exact ZIP member into an existing private cache directory."""
    try:
        archive, cache = Path(archive), Path(cache)
        _require(archive.suffix.lower() == ".zip" and isinstance(member, str), "ZIP과 내부 경로를 확인하세요.")
        info = _local(archive)
        _local(cache, True)
        with archive.open("rb") as src:
            _require(os.path.samestat(info, os.fstat(src.fileno())))
            _zip(src, info.st_size)
            with zipfile.ZipFile(src) as z:
                if member.lower().endswith(".zip"):
                    target = _nested(z, member, cache)
                else:
                    target = _cache(z, _choose(z, member), cache)
            latest = _local(archive)
            _require(os.path.samestat(info, latest) and
                     (info.st_mtime_ns, info.st_size) == (latest.st_mtime_ns, latest.st_size),
                     "작업 중 원본이 바뀌었습니다. 다시 시도하세요.")
        return target
    except (OSError, EOFError, UnicodeError, RuntimeError, TypeError, OverflowError,
            zipfile.BadZipFile, zipfile.LargeZipFile, tarfile.TarError, struct.error, zlib.error) as exc:
        raise ValueError("ZIP이나 패키지가 손상되었거나 캐시를 사용할 수 없습니다.") from exc

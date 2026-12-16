"""의상과 기믹 분류용 파일명 단서만 읽는다. 압축 해제나 파일 실행, 악성 코드 검사는 하지 않는다."""
import os
from pathlib import Path
import re
import stat
import struct
import unicodedata
import zlib


_MAX_DIR = 4 * 1024 * 1024
_MAX_ENTRIES = 8192
_MAX_HINTS = 160
_EOCD = struct.Struct("<4s4H2IH")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_DANGER = set((
    "exe com bat cmd msi msp msix scr pif dll sys cpl ocx jar hta reg scf lnk "
    "ps1 ps1xml psm1 psd1 vbs vbe wsf wsh js jse sct chm gadget appx appinstaller "
    "iso img vhd vhdx py pyw sh bash command desktop application msu inf wsc mjs"
).split())
_PRIORITY = {
    "unitypackage": 0, "fbx": 1, "vrm": 1, "prefab": 1, "blend": 1,
    "zip": 2, "7z": 2, "rar": 2, "psd": 3, "clip": 3, "anim": 4,
    "mat": 4, "png": 5, "jpg": 5, "jpeg": 5, "webp": 5,
}
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:[ .]|$)", re.I)
_SPLIT = re.compile(r"(?:\.part\d+\.(?:rar|zip|7z)|\.(?:r\d\d|z\d\d|\d{3}))$", re.I)


def _require(ok, reason="파일 형식이 맞지 않거나 다운로드가 끝나지 않았습니다."):
    if not ok:
        raise ValueError(reason)


def _read(f, count):
    data = f.read(count)
    _require(len(data) == count)
    return data


def _name(raw, utf8):
    # 일부 일본어·한국어 ZIP은 UTF-8 표시 없이 로컬 코드 페이지를 사용한다.
    for codec in (("utf-8",) if utf8 else ("utf-8", "cp932", "cp949", "cp437")):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            pass
    raise ValueError("압축 안의 파일명 인코딩을 확인할 수 없습니다.")


def _check_path(name):
    safe = unicodedata.normalize("NFKC", name).replace("\\", "/")
    parts = safe.removesuffix("/").split("/")
    _require(len(parts) <= 64 and all(
        p and len(p) <= 255 and not p.endswith((" ", ".")) and not _RESERVED.match(p)
        for p in parts
    ) and not re.search(r'[<>:"|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', safe),
             "압축 안에 안전하지 않은 경로나 파일명이 있습니다.")
    leaf = parts[-1].casefold()
    suffix = leaf.rpartition(".")[2] if "." in leaf else ""
    _require(suffix not in _DANGER, "실행 파일이나 스크립트가 들어 있어 자동 분류를 보류합니다.")
    _require(not _SPLIT.search(leaf), "분할 압축 파일은 모든 조각을 함께 확인해야 합니다.")
    return safe, leaf, suffix


def _zip(f, size):
    # 디렉터리 크기를 검증하기 전에는 ZipFile조차 생성하지 않는다.
    tail_size = min(size, 65535 + _EOCD.size)
    f.seek(size - tail_size)
    tail = _read(f, tail_size)
    at = tail.rfind(b"PK\x05\x06")
    _require(at >= 0 and at + _EOCD.size <= tail_size)
    _, disk, start, count, total, length, offset, comment = _EOCD.unpack_from(tail, at)
    _require(at + _EOCD.size + comment == tail_size)
    _require(not disk and not start and count == total, "분할 ZIP 파일은 자동으로 분류할 수 없습니다.")
    _require(total and total <= _MAX_ENTRIES and length <= _MAX_DIR and offset < 0xffffffff,
             "빈 ZIP이거나 ZIP64 또는 자동으로 확인할 수 있는 목록 크기를 넘었습니다.")
    _require(offset + length == size - tail_size + at and length >= total * _CENTRAL.size)
    f.seek(offset)
    directory = _read(f, length)
    pos = 0
    seen, blocks, hints = set(), [], []
    for _ in range(total):
        _require(pos + _CENTRAL.size <= length)
        (sig, made, version, flags, method, _, _, crc, packed, real, n, extra, note,
         part, _, attr, local) = _CENTRAL.unpack_from(directory, pos)
        pos += _CENTRAL.size
        _require(sig == b"PK\x01\x02" and 0 < n <= 1024 and pos + n + extra + note <= length)
        _require(not part and max(packed, real, local) < 0xffffffff,
                 "분할 ZIP 또는 ZIP64 항목은 별도 확인이 필요합니다.")
        _require(not flags & 0x2041, "암호가 걸린 ZIP은 내부 파일을 확인할 수 없습니다.")
        _require(method in (0, 8, 12, 14) and (method != 0 or packed == real))
        _require(packed or not real)
        mode = stat.S_IFMT(attr >> 16)
        _require((made >> 8 != 3 or mode in (0, stat.S_IFREG, stat.S_IFDIR)) and not attr & 0x400,
                 "압축 안에 링크나 특수 파일이 있습니다.")
        raw = directory[pos:pos+n]
        pos += n + extra + note
        name = _name(raw, flags & 0x800)
        safe, leaf, suffix = _check_path(name)
        key = safe.rstrip("/").casefold()
        _require(key not in seen, "압축 안에 같은 경로의 항목이 여러 개 있습니다.")
        seen.add(key)
        blocks.append((local, raw, flags, method, packed))
        if safe.endswith("/") or safe.startswith("__MACOSX/") or leaf.startswith("._"):
            continue
        if suffix in _PRIORITY and not leaf.startswith(("readme", "license", "terms_of_use")):
            hints.append((_PRIORITY[suffix], name.replace("\\", "/")))
    _require(pos == length)
    # Compare the recorded names to local headers without reading compressed contents.
    blocks.sort()
    _require(blocks[0][0] == 0)
    for i, (local, raw, flags, method, packed) in enumerate(blocks):
        stop = blocks[i+1][0] if i+1 < len(blocks) else offset
        _require(local + 30 + len(raw) + packed <= stop)
        f.seek(local)
        header = _read(f, 30)
        _require(header.startswith(b"PK\x03\x04"))
        _require(struct.unpack_from("<HH", header, 6) == (flags, method))
        n, extra = struct.unpack_from("<HH", header, 26)
        _require(n == len(raw) and local + 30 + n + extra + packed <= stop)
        _require(_read(f, n) == raw, "ZIP 목록과 개별 파일의 이름이 일치하지 않습니다.")
    _require(hints, "ZIP 목록에서 분류할 수 있는 모델이나 의상·기믹 관련 파일을 찾지 못했습니다.")
    return [path for _, path in sorted(hints, key=lambda h: h[0])[:_MAX_HINTS]]


def _header(f, size, suffix):
    head = _read(f, min(size, 64))
    if suffix == ".psd":
        _require(size >= 40 and head.startswith(b"8BPS\x00\x01" + bytes(6)))
        channels, h, w, depth, mode = struct.unpack_from(">HIIHH", head, 12)
        _require(1 <= channels <= 56 and 0 < h <= 30000 and 0 < w <= 30000
                 and depth in (1, 8, 16, 32) and mode in (0, 1, 2, 3, 4, 7, 8, 9))
    elif suffix == ".unitypackage":
        _require(size >= 20 and head.startswith(b"\x1f\x8b\x08") and not head[3] & 0xe0)
        f.seek(size - 4)
        _require(int.from_bytes(_read(f, 4), "little") % 512 == 0,
                 "유니티 패키지의 끝부분이 올바르지 않습니다. 다운로드 상태를 확인하세요.")
    elif suffix == ".7z":
        _require(size >= 32 and head.startswith(b"7z\xbc\xaf\x27\x1c"))
        crc, off, length = struct.unpack_from("<IQQ", head, 8)
        _require(crc == zlib.crc32(head[12:32]) and length and 32 + off + length == size)
    elif suffix == ".rar":
        if head.startswith(b"Rar!\x1a\x07\x00"):
            _require(size >= 20 and head[9] == 0x73)
            flags, length = struct.unpack_from("<HH", head, 10)
            _require(13 <= length <= size - 7)
            _require(not flags & 0x81, "분할되거나 암호화된 RAR은 별도 확인이 필요합니다.")
        else:
            _require(size >= 24 and head.startswith(b"Rar!\x1a\x07\x01\x00"))
            _require(3 <= head[12] < 128 and 13 + head[12] <= size and head[13] == 1)
            _require(head[14] in (0, 1) and not head[15 + head[14]] & 1,
                     "분할 RAR은 모든 조각을 함께 확인해야 합니다.")
    return []


def inspect_file(path: Path) -> list[str]:
    """ZIP의 참고 경로만 반환한다. 나머지는 헤더만 확인하므로 호출자가 외부 이름을 사용한다."""
    try:
        path = Path(path)
        suffix = path.suffix.lower()
        _require(suffix in {".zip", ".7z", ".rar", ".unitypackage", ".psd"},
                 "ZIP, 7z, RAR, 유니티 패키지, PSD 파일만 분류할 수 있습니다.")
        _check_path(path.name)
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
                 "일반 파일만 확인합니다. 폴더와 링크는 제외합니다.")
        with path.open("rb") as f:
            current = os.fstat(f.fileno())
            _require(os.path.samestat(info, current) and current.st_size == info.st_size
                     and current.st_mtime_ns == info.st_mtime_ns and current.st_size > 0,
                     "파일이 비어 있거나 아직 다운로드 중입니다.")
            result = _zip(f, current.st_size) if suffix == ".zip" else _header(f, current.st_size, suffix)
            end = os.fstat(f.fileno())
            _require((end.st_size, end.st_mtime_ns) == (current.st_size, current.st_mtime_ns),
                     "확인 중 파일이 변경되었습니다. 다운로드가 끝난 후 다시 시도하세요.")
            return result
    except (OSError, struct.error, OverflowError) as exc:
        raise ValueError("파일을 읽을 수 없습니다. 권한과 다운로드 상태를 확인하세요.") from exc

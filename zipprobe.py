"""Bounded, read-only Unity metadata hints. Run inspect_file before probe.

All returned strings are untrusted display/classification hints, never paths to open.
No importer, pickle, YAML parser, external command, or extraction is used.
"""
from io import BytesIO
import json
from pathlib import Path
import re
import struct
import time
import zipfile
import zlib
from members import _zip as _validated_names


_MB = 1024 * 1024
_CHUNK = 64 * 1024
_SECONDS = 4.0
_SOURCE = 96 * _MB
_EXPANDED = 160 * _MB
_PER_PACKAGE = 48 * _MB
_INNER = 64 * _MB
_TOTAL_INNER = 72 * _MB
_MAX_HINTS = 250
_KINDS = re.compile(
    r"dress|outfit|cloth|hood|skirt|shirt|jacket|pants|shorts|coat|suit|swim|bikini|"
    r"outer|leotard|bra\b|lingerie|panty|sock|stocking|shoe|boot|heel|glove|sleeve|belt|ribbon|"
    r"hair|bangs|body|skin|eye|makeup|tattoo|nail|face|pierc|necklace|earring|"
    r"gimmick|toggle|contact|physbone|prop\b|particle|constraint|wardrobe|"
    r"衣装|服|水着|スカート|シャツ|ドレス|髪|メイク|靴|下着|ギミック|의상|치마|상의|기믹", re.I)
_YAML = re.compile(rb"(?m)^[ \t-]{0,64}(?:m_Name|attribute|path|m_Path|m_BlendShapeName):[ \t]{0,8}([^\r\n\x00]{2,240})")
_FBX_TOKEN = re.compile(rb"\x00\x01(?:Model|Geometry|Material|Deformer)")
_FBX_NAME = re.compile(rb"([\x20-\x7e\x80-\xff]{2,160})$")
_FBX_ASCII = re.compile(rb'(?:Model|Geometry|Material|Deformer)::([^"\r\n\x00,]{2,160})')
_BAD = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_EXCEPT = (OSError, ValueError, EOFError, RuntimeError, OverflowError, IndexError,
           struct.error, zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error)


class _Stop(Exception):
    pass


class _NestedRejected(Exception):
    """Keep a failed nested ZIP check distinct from ordinary metadata errors."""


class _Budget:
    def __init__(self):
        self.until = time.monotonic() + _SECONDS
        self.source = _SOURCE
        self.expanded = _EXPANDED
        self.packages = 8
        self.hints = {}

    def ranked(self, limit):
        # Let each visited package contribute useful names even if one variant
        # provides hundreds of nearly identical prefab paths.
        groups = {}
        for text, (score, source) in self.hints.items():
            groups.setdefault(source, []).append((score, text))
        items = []
        for group in groups.values():
            group.sort(key=lambda x: -x[0])
            for index, (score, text) in enumerate(group):
                items.append((score - min(index // 10, 12), text))
        return [text for _, text in sorted(items, key=lambda x: -x[0])[:limit]]

    def check(self):
        if time.monotonic() >= self.until:
            raise _Stop

    def hint(self, raw, path=False, nested=False):
        if not raw or len(raw) > 1024:
            return
        try:
            value = raw.decode("utf-8-sig").strip()
        except UnicodeError:
            return
        if not path and not nested:
            if value.startswith('"') and value.endswith('"') and "\\" in value:
                try:
                    value = json.loads(value)
                except ValueError:
                    return
            value = value.strip("'\" ")
        if (len(value) < 2 or _BAD.search(value) or "\\" in value
                or re.search(r"[\ud800-\udfff]", value)):
            return
        if path and not value.startswith("Assets/"):
            return
        if any(p in (".", "..", "") for p in value.split("/")):
            return
        text = "Nested/" + value if nested else value if path else "Object/" + value
        if text in self.hints:
            return
        score = 5 if path or nested else 0
        low = value.casefold()
        if low.endswith((".prefab", ".fbx", ".vrm", ".controller", ".anim", ".blend", ".unitypackage")):
            score += 12
        if _KINDS.search(value):
            score += 9 if path or nested else 22
        if re.search(r"(?:^|/)(?:liltoon|poiyomi|shaders?|editor|thirdparty)(?:/|$)", low):
            score -= 10
        if not (path or nested) and (value.isdecimal() or score == 0 and len(value) > 96):
            return
        if len(self.hints) >= 4096:
            self.hints = {k: self.hints[k] for k in self.ranked(1000)}
        self.hints[text] = (score, self.packages)


class _Guard:
    """Bound reads even when ZipFile follows bogus offsets or empty deflate blocks."""
    def __init__(self, f, budget):
        self.f, self.budget = f, budget
        self.seek, self.tell, self.seekable = f.seek, f.tell, f.seekable

    def read(self, n=-1):
        b = self.budget
        b.check()
        if n < 0:
            here = self.tell()
            n = self.seek(0, 2) - here
            self.seek(here)
        if n < 0 or n > 4 * _MB or n > b.source:
            raise _Stop
        data = self.f.read(n)
        b.source -= len(data)
        return data


def _inflate(f, b):
    dec = zlib.decompressobj(31)
    local = _PER_PACKAGE
    while not dec.eof and local and b.expanded:
        b.check()
        buf = dec.unconsumed_tail or f.read(_CHUNK)
        if not buf:
            raise EOFError
        data = dec.decompress(buf, min(_CHUNK, local, b.expanded))
        local -= len(data)
        b.expanded -= len(data)
        if data:
            yield data


class _TarStream:
    def __init__(self, f, budget):
        self.chunks = _inflate(f, budget)
        self.buffer = memoryview(b"")

    def take(self, n, keep=0):
        result = bytearray()
        while n:
            if not self.buffer:
                self.buffer = memoryview(next(self.chunks, b""))
                if not self.buffer:
                    raise EOFError
            used = min(n, len(self.buffer))
            if len(result) < keep:
                result.extend(self.buffer[:min(used, keep - len(result))])
            self.buffer = self.buffer[used:]
            n -= used
        return bytes(result)


def _objects(data, b, binary=False):
    if data.startswith((b"%YAML", b"--- !u!", b"\xef\xbb\xbf%YAML")):
        pattern = _YAML
    elif binary or data.startswith(b"Kaydara FBX Binary"):
        for i, token in enumerate(_FBX_TOKEN.finditer(data)):
            if i >= 256:
                break
            b.check()
            pos = token.start()
            match = _FBX_NAME.search(data, max(0, pos - 160), pos)
            if match:
                b.hint(match.group(1))
        return
    elif data.startswith((b"; FBX", b"FBXHeaderExtension")):
        pattern = _FBX_ASCII
    else:
        return
    for i, match in enumerate(pattern.finditer(data)):
        if i >= 180:
            break
        b.check()
        b.hint(match.group(1))


def _package(f, b):
    if not b.packages or not b.expanded:
        return
    b.packages -= 1
    tar = _TarStream(f, b)
    for _ in range(12000):
        b.check()
        header = tar.take(512, 512)
        if not header[0]:
            return
        if int(header[148:156].strip(b"\x00 "), 8) != sum(header[:148]) + 256 + sum(header[156:]):
            return
        size = int(header[124:136].strip(b"\x00 "), 8)
        if size < 0:
            return
        name = header[:100].split(b"\x00", 1)[0].rsplit(b"/", 1)[-1]
        if header[156:157] in (b"0", b"\x00") and name == b"pathname" and size <= 1024:
            b.hint(tar.take(size, size).rstrip(b"\x00"), path=True)
        elif header[156:157] in (b"0", b"\x00") and name == b"asset":
            prefix = min(size, 192 * 1024)
            data = tar.take(prefix, prefix)
            _objects(data, b)
            left = size - prefix
            if data.startswith(b"Kaydara FBX Binary"):
                while left:
                    n = min(_CHUNK, left)
                    data = data[-200:] + tar.take(n, n)
                    _objects(data, b, binary=True)
                    left -= n
            else:
                tar.take(left)
        else:
            tar.take(size)
        tar.take((-size) % 512)


def _nested_archive(inner, b):
    # The complete central directory must pass the same checks as an outer ZIP
    # before even one filename can contribute to the classification.
    f = _Guard(inner, b)
    try:
        names = _validated_names(f, inner.tell())
    except ValueError as exc:
        # A README-only archive is harmless and has no useful names.
        if str(exc).startswith("ZIP 목록에서 분류할 수 있는"):
            return
        raise _NestedRejected(f"내부 ZIP 확인 필요. {exc}") from exc
    for name in names:
        b.check()
        b.hint(name.encode("utf-8"), nested=True)
    if any(name.lower().endswith(".unitypackage") for name in names):
        return f, {name.casefold() for name in names}


def _archive(f, b, preferred, nested=False):
    # Bound central directory construction before creating a ZipFile.
    size = f.seek(0, 2)
    f.seek(max(0, size - 65557))
    tail = f.read()
    p = tail.rfind(b"PK\x05\x06")
    if p < 0 or p + 22 > len(tail):
        return
    disk, start, count, total, length, offset, note = struct.unpack_from("<4H2IH", tail, p+4)
    if (disk or start or count != total or not 0 < total <= 8192 or length > 4 * _MB
            or offset + length != size - len(tail) + p or p + 22 + note != len(tail)
            or tail[max(0, p-20):p-16] == b"PK\x06\x07"):
        return
    # Count records ourselves. A forged EOCD can substantially understate the count.
    f.seek(offset)
    directory = f.read(length)
    pos = 0
    for _ in range(total):
        if pos + 46 > len(directory) or directory[pos:pos+4] != b"PK\x01\x02":
            return
        n, extra, comment = struct.unpack_from("<HHH", directory, pos+28)
        if not 0 < n <= 1024:
            return
        pos += 46 + n + extra + comment
    if pos != length:
        return
    del directory
    with zipfile.ZipFile(f) as archive:
        children, choices = [], []
        for item in archive.infolist():
            name = item.filename.replace("\\", "/")
            low = name.casefold()
            if (name.startswith(("__MACOSX/", "/")) or ".." in name.split("/")
                    or name.split("/")[-1].startswith("._") or _BAD.search(name) or ":" in name):
                continue
            if not nested and low.endswith(".zip"):
                children.append(item)
            if low.endswith(".unitypackage") and item.compress_type in (0, 8) and not item.flag_bits & 0x2041:
                noise = bool(re.search(r"liltoon|poiyomi|shader|material|texture|readme|gimmick_pack", low))
                choices.append(((noise, low not in preferred, item.file_size), item))

        # Validate all first-level ZIP listings before sampling any packages.
        # Running out of budget here must not silently approve a partial list.
        if (len(children) > 4 or sum(x.file_size for x in children) > _TOTAL_INNER
                or any(x.file_size > _INNER or x.compress_type not in (0, 8) for x in children)):
            raise _NestedRejected("내부 ZIP의 수·크기 또는 압축 방식이 자동 확인 범위를 넘습니다.")
        inner_packages = []
        for item in sorted(children, key=lambda x: x.file_size):
            try:
                b.check()
                inner = BytesIO()
                with archive.open(item) as stream:
                    while True:
                        b.check()
                        chunk = stream.read(_CHUNK)
                        if not chunk:
                            break
                        b.expanded -= len(chunk)
                        if b.expanded < 0 or inner.tell() + len(chunk) > item.file_size:
                            raise _Stop
                        inner.write(chunk)
                result = _nested_archive(inner, b)
                if result:
                    inner_packages.append(result)
            except _Stop as exc:
                raise _NestedRejected("내부 ZIP 목록을 제한 시간이나 용량 내에 확인하지 못했습니다.") from exc
            except _EXCEPT as exc:
                raise _NestedRejected("내부 ZIP을 읽을 수 없습니다. 손상 여부를 확인하세요.") from exc
        for stream, names in inner_packages:
            if b.packages:
                _archive(stream, b, names, True)
        for _, item in sorted(choices, key=lambda r: r[0]):
            b.check()
            if not b.expanded or not b.packages:
                break
            try:
                with archive.open(item) as stream:
                    _package(stream, b)
            except _EXCEPT:
                continue


def probe(path: Path, members: list[str]) -> list[str]:
    """Return up to 250 Assets/, Object/ or Nested/ hints. Invalid inner ZIPs raise ValueError."""
    b = _Budget()
    try:
        path = Path(path)
        suffix = path.suffix.casefold()
        if suffix not in (".zip", ".unitypackage"):
            return []
        with path.open("rb") as stream:
            guarded = _Guard(stream, b)
            if suffix == ".zip":
                preferred = {s.replace("\\", "/").casefold() for s in members[:250]}
                _archive(guarded, b, preferred)
            else:
                _package(guarded, b)
    except _NestedRejected as exc:
        raise ValueError(str(exc)) from exc
    except (_Stop, *_EXCEPT):
        pass
    return b.ranked(_MAX_HINTS)

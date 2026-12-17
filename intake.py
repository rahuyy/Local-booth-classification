"""Local-only wardrobe, legacy import and recoverable, on-demand Windows file moves."""

import csv
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import stat
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import file_links
from evidence import analyze, material_last
from members import inspect_file
from public_cover import public_cover

PROGRAM = Path(__file__).resolve().parent
APP = "BOOTH 옷장.html"
LEGACY = "00_BOOTH 옷장.html"
INBOX = "00. 새 옷"
CATEGORIES = {"2": "02. 의상", "8": "08. 기믹 & 애니메이션"}
CSV = "BOOTH 제품목록.csv"
GUIDE = "00_안내.txt"
LOCAL = ".booth-local"
STATE = "state.json"
PENDING = "pending.json"
EXTENSIONS = {".zip", ".unitypackage", ".7z", ".rar", ".psd"}
SKIP = {"desktop.ini", "thumbs.db", "00_넣는 방법.txt", "00_정리 결과.txt", "새 옷 정리.lnk"}


class Halt(Exception):
    """Stop with a user-facing explanation. Never force an overwrite."""


def require(ok, message):
    if not ok:
        raise Halt(message)


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sha(content):
    return hashlib.sha256(content).hexdigest()


def ordinary(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 1024,
            f"연결된 경로는 처리하지 않습니다. {path}")
    return info


def child(root, relative):
    rel = Path(relative)
    require(rel.parts and not rel.drive and not rel.root, "상대 경로를 확인하세요.")
    current = root
    for part in rel.parts:
        require(part not in (".", "..") and part == part.rstrip(" .")
                and not re.search(r'[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]', part)
                and not re.fullmatch(r"(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?", part, re.I),
                f"지원하지 않는 파일명입니다. {part}")
        current = current / part
        if os.path.lexists(current):
            ordinary(current)
    require(current.resolve().is_relative_to(root) and len(str(current).encode("utf-16le")) <= 492,
            "경로가 너무 길거나 옷장 밖을 가리킵니다.")
    return current


@contextmanager
def locked(root):
    import msvcrt
    root = Path(root).absolute()
    require(root.is_dir() and root.resolve() == root and root.parent != root
            and not root.is_relative_to(PROGRAM) and not PROGRAM.is_relative_to(root),
            "프로그램 폴더와 분리된 전용 옷장 폴더를 선택하세요.")
    for part in (root, *root.parents):
        ordinary(part)
    local = child(root, LOCAL)
    if not local.exists():
        others = [x.name for x in root.iterdir() if x.name.lower() not in {"desktop.ini", "thumbs.db"}]
        require(not others or (root / LEGACY).is_file() or (root / APP).is_file(),
                "빈 폴더 또는 기존 BOOTH 옷장의 HTML이 들어 있는 폴더를 선택하세요.")
        local.mkdir()
    require(local.is_dir(), "관리 폴더를 열 수 없습니다.")
    with child(local, "run.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise Halt("다른 창에서 정리 중입니다.") from exc
        yield root, local


def fingerprint(path):
    st = ordinary(path)
    require(stat.S_ISREG(st.st_mode) and st.st_size > 0, "비어 있거나 일반 파일이 아닙니다.")
    return st.st_size, st.st_mtime_ns, st.st_ino


def digest(path, exclusive=False):
    """Refuse files that still have a writer, even if their size has stopped changing."""
    ordinary(path)
    if exclusive:
        import msvcrt
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.restype = ctypes.c_void_p
        handle = create(str(path), 0x80000000, 1, None, 3, 0x08000000, None)
        require(handle != ctypes.c_void_p(-1).value, "복사 중이거나 다른 앱에서 열려 있습니다.")
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(ctypes.c_void_p(handle))
            raise
        stream = os.fdopen(fd, "rb")
    else:
        stream = path.open("rb")
    h = hashlib.sha256()
    with stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def old_hash(path):
    return digest(path) if os.path.lexists(path) else None


def write_new(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def replace_document(path, content, expected):
    if old_hash(path) == sha(content):
        return
    temp = path.with_name(".booth-" + uuid.uuid4().hex + ".tmp")
    write_new(temp, content)
    require(digest(temp) == sha(content) and old_hash(path) == expected,
            f"변경된 문서를 보호하기 위해 중단했습니다. {path}")
    if expected is None:
        os.rename(temp, path)  # Windows refuses to overwrite a destination.
    else:
        os.replace(temp, path)
    require(digest(path) == sha(content), "저장된 목록의 검증에 실패했습니다.")


def section(text, name):
    tag = f'<script type="application/json" id="{name}">'
    require(text.count(tag) == 1, f"지원하는 옷장 형식이 아닙니다. {name}")
    start = text.index(tag) + len(tag)
    return start, text.index("</script>", start)


def read_json(text, name):
    start, end = section(text, name)
    return json.loads(text[start:end])


def render(data, covers):
    text = (PROGRAM / "wardrobe.html").read_text("utf-8-sig")
    for name, obj in (("data", data), ("covers", covers)):
        start, end = section(text, name)
        safe = encoded(obj).decode().replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
        text = text[:start] + safe + text[end:]
    return text.encode("utf-8")


def library(source):
    """Read JSON only. Never carry over executable HTML from a previous installation."""
    template = (PROGRAM / "wardrobe.html").read_text("utf-8-sig")
    clean = read_json(template, "data")
    clean.pop("openFiles", None)  # Tickets belong to a Windows account and folder, never a template.
    if not source:
        return clean, {}
    raw = source.read_text("utf-8-sig")
    products = read_json(raw, "data")["products"]
    covers = read_json(raw, "covers")
    ids = set()
    for p in products:
        pid = p["id"]
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", pid) and pid not in ids
                and pid not in {"__proto__", "constructor", "prototype"}
                and p["cat"] in clean["cats"] and isinstance(p["files"], list),
                "제품 정보가 올바르지 않습니다.")
        ids.add(pid)
        require(all(isinstance(v, int) and 0 < v < 10**10 for v in p.get("codes", [])),
                "상품 번호가 올바르지 않습니다.")
    for pid, entries in covers.items():
        require(pid in ids, "사진과 제품 목록이 일치하지 않습니다.")
        for item in entries:
            require(re.fullmatch(r"data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}", item["image"])
                    and type(item["code"]) is int and item["code"] > 0, "잘못된 상품 사진 정보입니다.")
    clean["products"] = products
    return clean, covers


def product_csv(data):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["분류", "제품명", "종류", "설명", "검색어", "아바타", "구성", "원본명", "상대 경로", "바이트", "포함 파일 수"])
    for p in data["products"]:
        for f in p["files"]:
            row = [data["cats"][p["cat"]], p["name"], " · ".join(p["tags"]), p["desc"],
                   " · ".join(p["aliases"]), " · ".join(f["avatars"]), f["sub"], f["name"],
                   str(Path(p["folder"]) / f["sub"] / f["name"]), f["bytes"], f["count"]]
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for v in row])
    return buf.getvalue().encode("utf-8-sig")


def checked_library(root, local):
    require(not child(local, PENDING).exists(), "먼저 ‘새 옷 정리’를 눌러 이전 작업을 마쳐 주세요.")
    raw = child(local, STATE).read_bytes()
    saved = json.loads(raw)
    for key in (APP, CSV):
        require(old_hash(child(root, key)) == saved["meta"][key], f"목록이 변경되었습니다. {key}")
    data, covers = library(child(root, APP))
    return sha(raw), saved, data, covers


def local_links(root, data):
    """Keep the wardrobe usable when the optional Windows handler is unavailable."""
    data.pop("openFiles", None)
    try:
        spec = file_links.active(root, APP)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return
    if spec:
        data["openFiles"] = spec


def update_view(root, local, prior, saved, data, covers, progress):
    html = render(data, covers)
    if sha(html) != saved["meta"][APP]:
        commit(root, local, prior, saved, [], {APP: html}, progress)


def refresh(root, local, progress, *, connect=None, editor=""):
    """Caller holds the wardrobe lock. Only explicit actions change the Windows binding."""
    prior, saved, data, covers = checked_library(root, local)
    if connect is True:
        data["openFiles"] = file_links.install(root, APP, local, inside=True, editor=editor)
    elif connect is False:
        file_links.disconnect(root, APP)
        data.pop("openFiles", None)
    else:
        local_links(root, data)
    update_view(root, local, prior, saved, data, covers, progress)
    return data


def configure_links(root, progress, *, connect, editor=""):
    with locked(root) as (root, local):
        refresh(root, local, progress, connect=connect, editor=editor)


def prepare(root, progress):
    """Create a fresh library, attach a portable one, or import an earlier catalog."""
    progress("옷장 폴더를 확인하고 있습니다.")
    with locked(root) as (root, local):
        state = child(local, STATE)
        app, csv_path, legacy = (child(root, name) for name in (APP, CSV, LEGACY))
        if child(local, PENDING).exists():
            return "이전 작업이 남아 있습니다. ‘새 옷 정리’를 누르면 이어서 완료합니다."
        if state.exists():
            data = refresh(root, local, progress)
        else:
            source = app if app.is_file() else legacy if legacy.is_file() else None
            progress("기존 목록과 사진을 불러오고 있습니다." if source else "빈 옷장을 만듭니다.")
            data, covers = library(source)
            documents = {APP: render(data, covers), CSV: product_csv(data)}
            for key, content in documents.items():
                target = child(root, key)
                require(not target.exists() or old_hash(target) == sha(content),
                        f"같은 이름의 문서가 있어 덮어쓰지 않았습니다. {key}")
            for key, content in documents.items():
                replace_document(child(root, key), content, None)
            saved = {"meta": {key: sha(b) for key, b in documents.items()}}
            replace_document(state, encoded(saved), None)
        for name in [INBOX, *CATEGORIES.values()]:
            child(root, name).mkdir(exist_ok=True)
        return f"옷장에 제품 {len(data['products']):,}개가 있습니다.\n‘{INBOX}’에 파일을 넣고 ‘새 옷 정리’를 누르세요."



def guide(product, sub):
    folder = " / ".join(filter(None, (CATEGORIES[product["cat"]], product["name"], sub)))
    lines = [folder, "", " · ".join(product["tags"]), product["desc"], "", "포함 파일"]
    for item in product["files"]:
        if not sub or item["sub"] == sub:
            lines.append(str(Path(item["sub"]) / item["name"]))
    return "\r\n".join(lines).encode("utf-8-sig")


def document(root, local, key):
    if key == STATE:
        return child(local, key)
    parts = Path(key).parts
    require(key in (APP, CSV) or (len(parts) in (3, 4)
            and parts[0] in CATEGORIES.values() and parts[-1] == GUIDE), "문서 경로를 확인하세요.")
    return child(root, key)


def pair(root, move):
    name, path = move["name"], Path(move["dest"])
    require(Path(name).name == name and len(path.parts) == 4 and path.name == name
            and path.parts[0] in CATEGORIES.values() and path.suffix.lower() in EXTENSIONS,
            "이동할 파일 경로를 확인하세요.")
    return child(root, Path(INBOX) / name), child(root, path)


def finish(root, local, progress):
    journal = child(local, PENDING)
    job = json.loads(journal.read_bytes())
    require(re.fullmatch(r"batch-[a-f0-9]{32}", job["batch"]), "정리 기록을 확인하세요.")
    cache = child(local, job["batch"])
    lines = []
    for i, move in enumerate(job["moves"], 1):
        src, dst = pair(root, move)
        progress(f"이동 및 검증 {i} / {len(job['moves'])}  ·  {src.name}")
        if not os.path.lexists(dst):
            require(digest(src, True) == move["hash"], f"원본이 바뀌었습니다. {src.name}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            src, dst = pair(root, move)
            os.rename(src, dst)
        require(digest(dst, True) == move["hash"], f"대상 파일의 해시가 다릅니다. {dst}")
        lines.append(f"정리  {src.name}\n    → {dst.parent.relative_to(root)}")
    progress("검색 목록과 안내문을 저장하고 있습니다.")
    for i, info in enumerate(job["docs"]):
        target = document(root, local, info["key"])
        if old_hash(target) == info["sha"]:
            continue
        content = child(cache, str(i)).read_bytes()
        require(sha(content) == info["sha"], "갱신할 문서가 손상되었습니다.")
        replace_document(target, content, info["old"])
    os.rename(journal, child(cache, "done.json"))
    # Only our private staging files are disposable. Retain the small move record.
    for i, info in enumerate(job["docs"]):
        staged = child(cache, str(i))
        try:
            if digest(staged) == info["sha"]:
                staged.unlink()
        except OSError:
            pass
    return lines


def commit(root, local, prior, state, moves, documents, progress):
    free = shutil.disk_usage(root).free
    require(free > 3 * sum(map(len, documents.values())) + 20 * 2**20, "옷장 드라이브의 여유 공간을 확인하세요.")
    cache = child(local, "batch-" + uuid.uuid4().hex)
    cache.mkdir()
    job = {"batch": cache.name, "moves": moves, "docs": []}
    for key in [*documents, STATE]:
        path = document(root, local, key)
        actual = old_hash(path)
        if key == STATE:
            require(actual == prior, "다른 창에서 정리 기록을 변경했습니다.")
            content = encoded(state)
        else:
            if actual != state["meta"].get(key):
                require(key != APP and key != CSV, "목록이 변경되어 정리를 중단했습니다.")
                continue  # Keep user-written notes.
            content = documents[key]
            state["meta"][key] = sha(content)
        if actual != sha(content):
            write_new(cache / str(len(job["docs"])), content)
            job["docs"].append({"key": key, "old": actual, "sha": sha(content)})
    for move in moves:
        src, dst = pair(root, move)
        require(not os.path.lexists(dst) and fingerprint(src) == move["file_info"],
                "원본 또는 대상이 달라졌습니다. 복사가 끝난 후 다시 실행하세요.")
    replace_document(child(local, PENDING), encoded(job), None)
    return finish(root, local, progress)


def existing_sizes(products):
    by_size = {}
    for p in products:
        for item in p["files"]:
            path = Path(p["folder"]) / item["sub"] / item["name"]
            if path.suffix.lower() in EXTENSIONS:
                by_size.setdefault(item["bytes"], []).append(path)
    return by_size


def plan(root, local, online, progress):
    prior, state, data, covers = checked_library(root, local)
    local_links(root, data)
    # Updating the search index must not rewrite catalog metadata on a no-move pass.
    products = [dict(p) for p in data["products"]]
    index = {p["id"]: p for p in products}
    for pid, entries in covers.items():
        if entries:
            index[pid]["codes"] = [v["code"] for v in entries]
    by_size = existing_sizes(products)
    targets, changed, queued, moves, held = set(), {}, {}, [], []
    folder_names = {p["folder"].casefold() for p in products}
    inputs = []
    for src in sorted(child(root, INBOX).iterdir(), key=lambda x: x.name.casefold()):
        if src.name.lower() in SKIP:
            continue
        try:
            require(src.suffix.lower() in EXTENSIONS, "지원하지 않는 파일이나 하위 폴더입니다.")
            child(root, src.relative_to(root))
            inputs.append((src, fingerprint(src)))
        except (OSError, Halt) as exc:
            held.append(f"보류  {src.name}  ·  {exc}")
    if inputs:
        time.sleep(1)
    inputs.sort(key=material_last)
    for i, (src, info) in enumerate(inputs, 1):
        progress(f"분류 {i} / {len(inputs)}  ·  {src.name}")
        try:
            require(fingerprint(src) == info, "복사가 끝나면 다시 실행하세요.")
            file_hash = digest(src, True)
            require(file_hash not in queued, f"같은 내용의 파일이 있습니다. {queued.get(file_hash, '')}")
            for candidate in by_size.get(info[0], []):
                # Read only same-sized originals within registered library categories.
                require(candidate.parts[0] in {k.zfill(2) + ". " + v for k, v in data["cats"].items()},
                        "기존 목록의 경로를 확인하세요.")
                original = child(root, candidate)
                if original.is_file() and original.stat().st_size == info[0]:
                    require(digest(original) != file_hash, f"기존 파일과 내용이 같습니다. {candidate}")
            members = inspect_file(src)
            require(fingerprint(src) == info, "파일이 바뀌었습니다.")
            c = analyze(src, members, products, data["kor"], file_hash)
            require(fingerprint(src) == info, "검사 중에 파일이 변경되었습니다.")
            if "reason" in c:
                raise Halt(c["reason"])
            cat, sub = c["cat"], c["sub"]
            require(cat in CATEGORIES and Path(c["name"]).name == c["name"], "제품 이름을 확인하세요.")
            require(sub in ("Common", "Fullpack") or (cat == "8" and sub in ("Active", "Passive"))
                    or (c["avs"] and sub == " + ".join(c["avs"]) and all(a in data["kor"] for a in c["avs"])),
                    "아바타 이름을 확인하세요.")
            pid = c["existing"] or "n" + uuid.uuid4().hex
            folder = Path(CATEGORIES[cat]) / c["name"]
            relative = str(folder / sub / src.name)
            move = {"name": src.name, "dest": relative, "hash": file_hash, "file_info": info}
            _, dest = pair(root, move)
            require(not os.path.lexists(dest) and relative.casefold() not in targets, "같은 이름이 있어 보류합니다.")
            for parent in (dest.parent, dest.parent.parent):
                require(not parent.exists() or parent.is_dir(), "동일한 이름의 파일이 있습니다.")
                child(root, (parent / GUIDE).relative_to(root))
            if pid not in index:
                require(str(folder).casefold() not in folder_names and not dest.parent.parent.exists(),
                        "같은 이름의 기존 폴더가 있습니다.")
                p = dict(id=pid, name=c["name"], cat=cat, folder=str(folder), files=[], avs=[],
                         tags=c["tags"], desc=c["desc"], aliases=c.get("aliases", []), codes=[])
                products.append(p)
                index[pid] = p
                folder_names.add(str(folder).casefold())
            else:
                p = index[pid]
                require(p["cat"] == cat and Path(p["folder"]) == folder, "기존 제품 경로와 다릅니다.")
                require(not any(f["name"].casefold() == src.name.casefold()
                                and f["sub"].casefold() == sub.casefold() for f in p["files"]),
                        "이미 이 이름으로 등록한 파일입니다.")
            if c.get("code") and not p.get("codes"):
                p["codes"] = [c["code"]]
            if c.get("addon") and "의상 기믹" not in p["tags"]:
                p["tags"].append("의상 기믹")
            p["imported"] = int(time.time() * 1000) + i
            p["files"].append(dict(name=src.name, bytes=info[0], avatars=c["avs"], members=members,
                                   count=1, sub=sub, note=c.get("note", ""), added=p["imported"]))
            p["avs"] = sorted(set(p["avs"] + c["avs"]))
            changed.setdefault(pid, set()).add(sub)
            targets.add(relative.casefold())
            queued[file_hash] = relative
            moves.append(move)
        except (OSError, ValueError, Halt) as exc:
            held.append(f"보류  {src.name}  ·  {exc}")
    if not moves:
        update_view(root, local, prior, state, data, covers, progress)
        return [], held
    data["products"] = products
    docs = {}
    for pid, subs in changed.items():
        p = index[pid]
        if online and p["cat"] == "2" and p.get("codes") and not covers.get(pid):
            progress("BOOTH 공개 사진 확인 중  ·  " + p["name"])
            picture = public_cover(p["codes"][0])
            if picture:
                covers[pid] = [picture]
            time.sleep(0.5)
        for sub in ["", *sorted(subs)]:
            key = str(Path(p["folder"]) / sub / GUIDE)
            docs[key] = guide(p, sub)
    docs[CSV] = product_csv(data)
    docs[APP] = render(data, covers)
    return commit(root, local, prior, state, moves, docs, progress), held


def organize(root, online, progress):
    """Called only by the user's explicit organize action."""
    with locked(root) as (root, local):
        for name in [INBOX, *CATEGORIES.values()]:
            require(child(root, name).is_dir(), "옷장 폴더를 다시 선택하세요.")
        if child(local, PENDING).exists():
            lines = finish(root, local, progress)
            refresh(root, local, progress)
            return "이전 정리를 완료했습니다", "\n".join(lines) + "\n새 파일은 ‘새 옷 정리’를 다시 눌러 주세요."
        moved, held = plan(root, local, online, progress)
        if not (moved or held):
            return "새 옷 폴더가 비어 있습니다", "ZIP, 7Z, RAR, UNITYPACKAGE, PSD 파일을 넣어 주세요."
        title = f"정리 {len(moved)}개  ·  보류 {len(held)}개"
        report = "\n\n".join(moved + held)
        name = datetime.now().strftime("result-%Y%m%d-%H%M%S-%f.txt")
        write_new(child(local, name), (title + "\n\n" + report).encode("utf-8-sig"))
        return title, "옷장을 새로고침하고 ‘최근 정리’를 확인하세요.\n\n" + report


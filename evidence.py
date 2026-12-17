"""Infer clothing from a validated archive without extracting or running assets."""
import re
import unicodedata
from pathlib import Path

from classify import _JP, _RULES, _clean, _generic, _key, _split, _stem, classify
from zipprobe import probe


# Use token boundaries for Latin names. For example, "hair" in "chair" and
# "dress" in "address" must not count. A style or accessory alone is weak.
_EXTRA = [
    ("아우터", r"outer(?:wear)?|아우터|アウター"),
    ("블라우스", r"blouse|블라우스|ブラウス"),
    ("카디건", r"cardigan|가디건|카디건|カーディガン"),
    ("코르셋", r"corset|코르셋|コルセット"),
    ("란제리", r"lingerie|란제리|ランジェリー"),
    ("상의", r"croptop|tanktop|상의|トップス"),
    ("양말", r"socks?|양말|靴下|ソックス"),
    ("타이츠", r"tights|타이츠|タイツ"),
    ("스타킹", r"stockings?|스타킹|ストッキング"),
    ("장갑", r"gloves?|장갑|手袋|グローブ"),
    ("신발", r"shoes?|boots?|sneakers?|부츠|신발|ブーツ|スニーカー"),
    ("벨트", r"belts?|벨트|ベルト"),
]
_WEAK = {"바니걸", "메이드", "양말", "타이츠", "스타킹", "장갑", "신발", "벨트"}
_RULESET = [(tag, re.compile("|".join(
    rf"(?<![a-z])(?:{term})(?![a-z])" if term.isascii() else term
    for term in pattern.split("|")), re.I)) for tag, pattern in [*_RULES, *_EXTRA]]
_SPLIT = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_MODEL = (".prefab", ".fbx", ".blend")
_PACK = (".unitypackage", ".zip")
_NEGATIVE = re.compile(
    r"hair|ponytail|sidetail|bangs|makeup|tattoo|eye.?texture|skin(?!ned)|avatar.?base|"
    r"avatar.?body|body.?base|body.?texture|base.?body|full.?avatar|blink.?fix|"
    r"헤어|머리카락|타투|메이크업|아바타본체|ヘア|髪型|メイク|素体|アバター本体", re.I)
_NOISE = re.compile(r"(?:^|/)(?:liltoon|poiyomi|shaders?|editor|scripts?|thirdparty|samples?)(?:/|$)", re.I)
_IGNORE = set("download downloads archive compressed export exported bundle main content "
              "prefab prefabs fbx mesh meshes texture textures mat tex materials models "
              "shop creator object objects folder cloth unitypackage vrchat asset assets "
              "vrc vrchatavatar unisex 다운로드 압축파일 ダウンロード".split())
_UNCERTAIN = "압축 내부에서 의상 종류나 제품명을 확인하기 어려워 그대로 두었습니다."


def _parts(text, aliases):
    # A version can be attached directly to the end of a variant name.
    text = re.sub(r"(?<=[a-z])v(?:er)?\d+(?:[._]\d+)+(?![a-z0-9])", "", text, flags=re.I)
    raw, codes = _stem(text)
    raw = re.sub(r"(?<![a-z0-9])mat(?![a-z0-9])", "Material", raw, flags=re.I)
    return (*_split(raw, aliases), codes)


def material_last(item):
    """Plan models before companion material packs, regardless of directory order."""
    return _parts(item[0].name, {})[2]


def _title(text):
    text = _clean(unicodedata.normalize("NFKC", text))
    if not text or len(text) > 100 or re.search(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", text):
        return ""
    if _key(text) in _IGNORE or re.fullmatch(r"[0-9a-f]{16,}", text, re.I):
        return ""
    # A numbered series is a product identity even when its style is generic.
    numbered = re.fullmatch(r"(\d{2,5})\s*([^\W\d_].*)", text)
    if numbered:
        return " ".join(numbered.groups())
    if _generic(text) or all(_key(w) in _IGNORE or w.isdigit() for w in text.split()):
        return ""
    return text[0].upper() + text[1:] if text.islower() else text


def _unique(candidates):
    titles = {_key(t): t for t in candidates if t}
    return next(iter(titles.values())) if len(titles) == 1 else ""


def _identity(name, paths, aliases, inside):
    # Short suffixes are ambiguous until a full matching avatar is seen inside.
    if len(inside) == 1 and " " in name:
        first, suffix = name.rsplit(" ", 1)
        if 3 <= len(suffix) <= 5 and _key(next(iter(inside))).startswith(_key(suffix)):
            name = first
    outer = _title(name)
    if outer:
        return outer
    packages, folders, models = [], [], []
    for path in paths:
        bits = path.removeprefix("Nested/").split("/")
        leaf = bits[-1]
        if leaf.lower().endswith(_PACK):
            packages.append(_title(_parts(leaf, aliases)[0]))
        elif leaf.lower().endswith(_MODEL):
            models.append(_title(_parts(leaf.rsplit(".", 1)[0], aliases)[0]))
        if len(bits) >= 4 and bits[0] == "Assets":
            folders.append(_title(_parts(bits[2], aliases)[0]))
    # Distinct packages in a generic download may be unrelated products.
    if len({_key(t) for t in packages if t}) > 1:
        return None
    return _unique(packages) or _unique(folders) or _unique(models)


def _signals(paths, aliases):
    represented, other = set(), set()
    words = []
    for path in paths:
        leaf = path.rsplit("/", 1)[-1]
        if path.startswith("Object/"):
            words.append(leaf)
            continue
        low = leaf.lower()
        if not low.endswith((*_MODEL, *_PACK, ".mat", ".png", ".psd", ".jpg", ".controller")):
            continue
        stem = path.rsplit(".", 1)[0]
        if low.endswith((*_MODEL, *_PACK, ".mat")):
            words.append(stem)
        else:
            words.append(stem.split("/")[-1])
        found = represented if low.endswith(_MODEL) else other
        for word in _clean(stem).split():
            key = _key(re.sub(r"(?:用|対応|전용|용)$", "", word))
            if key in aliases:
                found.add(aliases[key])
    # Look at both BodySuit and Body Suit, but do not combine unrelated paths.
    text = "\n".join(dict.fromkeys(words))
    text += "\n" + _SPLIT.sub(" ", text)
    tags = [tag for tag, regex in _RULESET if regex.search(text)]
    return represented or other, tags


def analyze(path: Path, members: list[str], products: list[dict], kor: dict, digest: str = "") -> dict:
    """Keep explicit choices and catalog conflict checks ahead of inference."""
    base = classify(path.name, members, products, kor)
    if path.suffix.lower() not in (".zip", ".unitypackage"):
        return base
    if "reason" in base and not base.get("inspect_contents"):
        return base
    hints = probe(path, members)
    if base.get("cat") == "8" or base.get("addon"):
        return base
    aliases = {_key(k): v for k, v in _JP.items() if v in kor}
    aliases.update({_key(local): av for av, local in kor.items() if local})
    aliases.update({_key(av): av for av in kor})
    raw, _ = _stem(path.name)
    if "__" in raw:
        rest, targets, common, full = _split(raw.rsplit("__", 1)[-1], aliases)
        if not rest and (targets or common or full):
            return base
    name, avs, common, full, codes = _parts(path.name, aliases)
    if len(codes) > 1 or (common and full):
        return base
    paths = [s for s in [*members, *hints] if not _NOISE.search(s)]
    labels = [path.name, *(p.rsplit("/", 1)[-1] for p in paths
                           if p.lower().endswith((*_PACK, *_MODEL, ".vrm")))]
    if any(_NEGATIVE.search(label) or label.lower().endswith(".vrm") for label in labels):
        return {"reason": "헤어·아바타 본체 등 다른 자료의 단서가 있어 보류합니다."}
    inside, tags = _signals(paths, aliases)
    if avs and inside and not full and set(avs).isdisjoint(inside):
        return {"reason": "파일명과 내부 구성의 아바타가 달라 보류합니다."}
    title = base.get("name") if base.get("existing") else _identity(name, paths, aliases, inside)
    strong = [tag for tag in tags if tag not in _WEAK]
    if title is None:
        return {"reason": "한 압축 안에 여러 상품명이 있어 그대로 두었습니다."}
    if not title:
        # No unique product name: keep distinct outfits apart using the SHA-256
        # already calculated by the import transaction, never a guessed ID.
        if common or not strong or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            return {"reason": _UNCERTAIN}
        title = f"{strong[0]} {digest[:10]}"
    code = next(iter(codes), 0)
    matches = [p for p in products if _key(p["name"]) == _key(title)
               or (base.get("existing") and str(p["id"]) == base["existing"])
               or (code and code in p.get("codes", []))]
    if len(matches) > 1:
        return {"reason": "여러 제품과 일치해 보류합니다."}
    existing = matches[0] if matches else None
    if existing:
        if (str(existing["cat"]) != "2" or
                (code and existing.get("codes") and code not in existing["codes"])):
            return {"reason": "기존 제품과 분류 또는 상품 번호가 다릅니다."}
        title = existing["name"]
    if not existing and common and not avs and not strong:
        return {"reason": "함께 쓸 의상을 찾지 못해 공용 자료를 남겼습니다."}
    if "reason" in base and not (common and existing) and not strong:
        return {"reason": _UNCERTAIN}
    if not hints and not tags and not inside and "reason" not in base and not common and title == base["name"]:
        return base
    if common and not avs:
        sub = "Common"
    else:
        if not avs or full:
            avs = sorted(set(avs) | inside)
            full = full or len(avs) > 1
        sub = "Fullpack" if full or not avs else " + ".join(avs)
    kinds = list(dict.fromkeys([*base.get("tags", []), *tags]))
    if set(kinds) - {"의상", "종류 미확인"}:
        kinds = [t for t in kinds if t not in ("의상", "종류 미확인")]
    if existing:
        kinds = existing.get("tags") or kinds
    kinds = kinds or ["의상"]
    summary = " · ".join(kinds)
    note = "함께 사용하는 공용 자료입니다." if sub == "Common" else f"파일명과 내부 구성으로 추정한 종류  ·  {summary}"
    return dict(cat="2", name=title, existing=str(existing["id"]) if existing else "",
                sub=sub, avs=avs, tags=kinds, code=code or base.get("code", 0),
                desc=(existing or {}).get("desc") or f"{title} 의상 패키지입니다. 추정 구성  ·  {summary}",
                note=note, aliases=list((existing or {}).get("aliases", [])))

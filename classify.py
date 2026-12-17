"""Classify clothing and standalone gimmicks using supplied names only."""
import re
import unicodedata
from datetime import datetime

_JP = dict(x.split(':') for x in (
    'シフォン:Chiffon 愛莉:Airi ミルティナ:Milltina セレスティア:Selestia しなの:Shinano シナノ:Shinano '
    'マヌカ:Manuka キプフェル:Kipfel ショコラ:Chocolat ライム:Lime 舞夜:Maya 桔梗:Kikyo ルルネ:Rurune '
    '萌:Moe 森羅:Shinra カリン:Karin 瑞希:Mizuki ミルフィ:Milfy エク:Eku しお:Sio ひきくまりのクマリ:Kumaly '
    'アイリ:Airi プラム:Plum ソルト:Salt 쉬폰:Chiffon Celestia:Selestia Miltina:Milltina').split())
_RULES = [
    ('바니걸', r'bunny|바니걸|바니슈트|バニー'),
    ('메이드', r'maid|메이드|メイド'),
    ('한복', r'hanbok|한복|韓服'),
    ('기모노', r'kimono|yukata|기모노|유카타|着物|浴衣'),
    ('교복', r'uniform|교복|制服|セーラー服'),
    ('비키니', r'bikini|비키니|ビキニ'),
    ('수영복', r'swimsuit|swimwear|bikini|수영복|비키니|ビキニ|水着'),
    ('잠옷', r'pa[jy]amas?|잠옷|파자마|パジャマ'),
    ('드레스', r'dress|one.?piece|드레스|원피스|ドレス|ワンピース'),
    ('스커트', r'skirt|치마|스커트|スカート'),
    ('후드', r'hoodie|parka|후드|후디|パーカー'),
    ('재킷', r'jacket|blazer|자켓|재킷|ジャケット'),
    ('셔츠', r'shirt|셔츠|シャツ'),
    ('니트', r'knit|sweater|니트|스웨터|セーター|ニット'),
    ('코트', r'coat|코트|コート'),
    ('반바지', r'shorts|반바지|ショートパンツ'),
    ('바지', r'pants|jeans|trousers|바지|청바지|ズボン'),
    ('바디슈트', r'bodysuit|바디[수슈]트|ボディスーツ'),
    ('레오타드', r'leotard|레오타드|レオタード'),
    ('의상', r'outfit|costume|clothing|clothes|의상|옷세트|衣装|洋服|衣服'),
]
_OTHER = re.compile(
    r'hair|makeup|skin|tattoo|shader|ponytail|eyetexture|avatar(?:base|body|only)|'
    r'shoes?|stockings?|sneakers?|gloves?|necklace|earrings?|tools?|editor|plugin|'
    r'헤어|머리카락|아바타본체|메이크업|문신|타투|스킨|셰이더|눈동자|스타킹|안경|속눈썹|신발|편집기|도구|'
    r'アバター本体|ヘア|髪型|肌テクスチャ|瞳|メイク|靴|シェーダー|ツール', re.I)
_GIM = re.compile(r'gimmicks?|기믹|ギミック', re.I)
_MANUAL = re.compile(r'^\s*(?:기믹|gimmick|ギミック)__(.+)$', re.I)
_ADDON = re.compile(r'\b(?:plus|add[ -]?on|additional|extra|option|추가|부속|追加)\b', re.I)
_FACE = re.compile(r'\b(?:fac(?:e|ial)\s*tracking|ft\s*settings?|ft|native\s*ft)\b|페이셜|얼굴\s*추적|フェイストラッキング', re.I)
_MOTION = re.compile(r'\b(?:poses?|animations?|emotes?|gestures?|dances?)(?:pack|set)?\b|'
                     r'포즈|애니메이션|제스처|댄스|アニメーション|ポーズ|ダンス|ジェスチャー', re.I)
_PHYSICS = re.compile(r'\b(?:phys\s*bones?|collider\s*drop)\b|피직스본|フィズボーン', re.I)
_EFFECT = re.compile(r'\b(?:sweat|wet|rain|snow|sparkle|particle|water|light|trail)\s*(?:system|fx|effects?)\b|'
                     r'파티클|이펙트|パーティクル|エフェクト', re.I)
_COMMON = re.compile(r'(?:common|materials?|materialpack(?:age)?|mat(?:tex|erials?textures?)|textures?|tex|uv|psd|'
                     r'공용|공통|재질|머티리얼|텍스처|素材|共通|マテリアル|テクスチャ)', re.I)
_FULL = re.compile(r'(?:full(?:pack|set)?|통합(?:본|판)?|풀팩|풀세트|フル(?:セット|パック)|全部入り)', re.I)
_EXT = re.compile(r'\.(zip|rar|7z|unitypackage|fbx|psd|blend)$', re.I)
_VER = re.compile(r'(?<![a-z])(?:v(?:er(?:sion)?)?[\s._-]*\d+(?:[._]\d+)*[a-z]?|'
                  r'\d+\.\d+(?:\.\d+)*|20\d\d[-_.]?\d\d[-_.]?\d\d)(?![a-z0-9])', re.I)
_CODE = re.compile(r'(?<![a-z\d])(?:booth[\s_.#-]+|^)\[?([0-9]{6,8})\]?(?![a-z\d])', re.I)
_RESERVED = re.compile(r'(?:con|aux|nul|prn|com\d|lpt\d)(?:[. ].*)?$', re.I)
_INVALID = re.compile(r'[/\\:<>|"?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
_GENERIC = set((
    'new vrc vrchat test sample free data package avatar avatars file set pack model unknown backup '
    'unitypackage full common fullpack materials material 3d unity samplefile untitled ma plus system '
    'asset assets addon default base effect update ver option extra settings add on '
    '衣装 의상 옷 다운로드 새폴더 압축 新規 기본 미분류 자료 텍스처 기타 vrc衣装 vrc의상 '
    'vrc용 vrchat용 vrc用 vrchat用 기본의상 원본 신규 新作 제품명 상품명'
).split())


def _key(text):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', text)).casefold()


def _clean(text):
    return re.sub(r'[\s_+&/()\[\]【】「」『』・,<>:"\\|?*#-]+', ' ', text).strip(' .')


def _words(text):
    return re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', _clean(text))


def _generic(text):
    key = _key(text)
    if len(key) < 2 or key in _GENERIC or not any(c.isalpha() for c in key):
        return True
    words = _words(text).split()
    return all(_key(w) in _GENERIC or w.isdigit() or
               any(re.fullmatch(rx, w, re.I) for _, rx in _RULES) for w in words)


def _date(digits):
    for fmt in {8: ['%Y%m%d'], 6: ['%Y%m', '%y%m%d']}.get(len(digits), []):
        try:
            datetime.strptime(digits, fmt)
            return True
        except ValueError:
            pass
    return False


def _stem(filename):
    name = _EXT.sub('', unicodedata.normalize('NFKC', filename).strip())
    name = re.sub(r'\s*\(\d{1,3}\)$', '', name)
    codes = {int(m[1]) for m in _CODE.finditer(name)
             if not m[1].startswith('0') and not _date(m[1])}
    name = _CODE.sub(' ', name)
    name = re.sub(r'\d+\s*(?:アバター対応|avatars?対応|avatars?)|(?:\[|【)(?:VRC|VRChat|SALE)(?:\]|】)',
                  ' ', name, flags=re.I)
    return _VER.sub(' ', name).strip(), codes


def _avatars(kor):
    # Only enable translations for avatars the caller has actually configured.
    result = {_key(alias): av for alias, av in _JP.items() if av in kor}
    for av, local in kor.items():
        if local:
            result[_key(local)] = av
    result.update({_key(av): av for av in kor})
    return result


def _split(raw, avatars):
    found, kept = set(), []
    common = full = False
    words = _clean(raw).split()
    for i, word in enumerate(words):
        token = re.sub(r'(?:用|対応|전용|용)$', '', word)
        avatar = avatars.get(_key(token))
        if avatar:
            found.add(avatar)
            if kept and kept[-1].lower() == 'for':
                kept.pop()
        elif _COMMON.fullmatch(word) and not (i == 0 and word.lower() == 'common' and len(words) > 1):
            common = True
        elif _FULL.fullmatch(word):
            full = True
        elif (common or full) and word.lower() in ('pack', 'set', 'package'):
            continue
        else:
            kept.append(word)
    return ' '.join(kept), sorted(found), common, full


def _types(name):
    words = _words(name).split()
    return [tag for tag, rx in _RULES if any(
        re.fullmatch(part, w, re.I) if part.isascii() else re.search(part, w)
        for part in rx.split('|') for w in words)]


def _gimmick(name):
    """Return normalized name, tags and optional role inferred from standard terms."""
    words = _words(name)
    tags, role = [], ''
    if _FACE.search(words):
        tags.extend(['페이셜', '얼굴추적'])
        words = re.sub(r'\s+Native\s*FT(?:\s+Beta\d*)?$', '', words, flags=re.I)
        if re.fullmatch(r'FT\s*settings?|Fac(?:e|ial)\s*Tracking(?: Add ?on)?', words, re.I):
            words = 'Face Tracking'
    if _MOTION.search(words):
        tags.append('애니메이션')
        for kind, pattern in (('포즈', r'pose|포즈|ポーズ'), ('댄스', r'dance|댄스|ダンス'),
                              ('제스처', r'gesture|제스처|ジェスチャー')):
            if re.search(pattern, words, re.I):
                tags.append(kind)
    if _PHYSICS.search(words):
        tags.append('물리')
    if _EFFECT.search(words):
        tags.append('이펙트')
    if tags or _GIM.search(words):
        mode = re.search(r'\s+(Active|Passive|Base|Effect)$', words, re.I)
        if mode and not _generic(words[:mode.start()]):
            role = mode[1].title()
            words = words[:mode.start()]
        return words, ['기믹', *tags], role
    return name, [], role


def _lookup(products, avatars, filename, keys, addon, code):
    """Use whole normalized names and file variants. Never match by substring."""
    direct, byname, variants, bycode, addons = (set() for _ in range(5))
    index = {}
    for p in products:
        ident = str(p['id'])
        index[ident] = p
        if code and code in p.get('codes', ()):
            bycode.add(ident)
        primary = _key(p['name'])
        if primary in keys:
            byname.add(ident)
        for alias in p.get('aliases', []):
            key = _key(alias)
            if len(key) >= 3 and key in keys and not _generic(alias):
                variants.add(ident)
            if key == addon and len(key) >= 3 and not _generic(alias):
                addons.add(ident)
        if addon and primary == addon:
            addons.add(ident)
        for f in p.get('files', []):
            original = f.get('name', '') if isinstance(f, dict) else f
            if original.casefold() == filename.casefold():
                direct.add(ident)
            old, _ = _stem(original)
            old = _MANUAL.sub(r'\1', old)
            label, _, _, _ = _split(old, avatars)
            if _key(label) in keys and not _generic(label):
                variants.add(ident)
    matches = direct or byname or variants or addons
    if bycode:
        if matches and not matches.intersection(bycode):
            return None, '상품 번호와 파일명이 서로 다른 제품을 가리킵니다.'
        matches = bycode if not matches else matches.intersection(bycode)
    if len(matches) > 1:
        return None, '일치하는 제품이 여러 개입니다. 상품명과 번호를 확인하세요.'
    item = index[next(iter(matches))] if matches else None
    if item and code and item.get('codes') and code not in item['codes']:
        return None, '기존 제품과 상품 번호가 다릅니다.'
    return item, ''


def classify(filename: str, members: list[str], products: list[dict], kor: dict) -> dict:
    """Return an intake proposal or a short Korean reason to leave the file pending."""
    filename = unicodedata.normalize('NFKC', filename)
    if not filename or _INVALID.search(filename) or not _EXT.search(filename):
        return {'reason': '지원하지 않는 파일 이름이나 형식입니다.'}
    raw, codes = _stem(filename)
    if len(codes) > 1:
        return {'reason': '상품 번호가 여러 개입니다.'}
    code = next(iter(codes), 0)
    avatars = _avatars(kor)
    manual = _MANUAL.fullmatch(raw)
    if manual:
        raw = manual[1]
    name, avs, common, full = _split(raw, avatars)
    explicit = False
    if '__' in raw:
        left, right = raw.rsplit('__', 1)
        rest, targets, cm, fp = _split(right, avatars)
        if _clean(left) and not rest and (targets or cm or fp):
            name, avs, common, full = _clean(left), targets, cm, fp
            explicit = True
        elif manual or (_clean(left) and _clean(right)):
            return {'reason': '구분자 뒤에 등록된 아바타명, Common 또는 Fullpack을 적어 주세요.'}
    if common and full:
        return {'reason': '공용 자료와 통합판 표시가 함께 있습니다.'}
    if _RESERVED.match(name) or (not code and (_generic(name) or _key(name) in avatars)):
        return {'reason': '고유한 제품 이름이 필요합니다.', 'inspect_contents': True}

    title, gimmick_tags, role = _gimmick(name)
    signal = bool(_GIM.search(name))
    bare = _key(_ADDON.sub('', _GIM.sub(' ', _words(name)))) if signal and not manual else ''
    if signal and not manual and (not bare or bare in _GENERIC or bare in avatars):
        return {'reason': '기믹 이름이 필요합니다. 기믹__상품명__아바타 형식으로 지정하세요.'}
    keys = {_key(v) for v in (raw, name, title) if _key(v)}
    p, reason = _lookup(products, avatars, filename, keys, bare, code)
    if reason:
        return {'reason': reason}
    if p and str(p['cat']) not in ('2', '8'):
        return {'reason': '다른 분류에 등록된 제품입니다.'}
    if not p and _MOTION.search(_words(name)):
        identity = _MOTION.sub(' ', _GIM.sub(' ', _words(name)))
        if _generic(identity):
            return {'reason': '동작 외에 고유한 제품 이름이 필요합니다.'}
    if not p and (_generic(name) or _key(name) in avatars):
        return {'reason': '의상이나 기믹의 고유한 이름을 확인할 수 없습니다.', 'inspect_contents': True}
    if _OTHER.search(name) and not (p and _key(p['name']) == _key(name)):
        return {'reason': '헤어·소품·편집 도구 등 다른 종류의 자료일 수 있습니다.'}

    kinds, packages, inside = _types(name), [], set()
    for path in members:
        if not re.search(r'\.(unitypackage|fbx|prefab|zip|rar|7z|blend)$', path, re.I):
            continue
        leaf = re.split(r'[/\\]', path)[-1]
        if leaf.lower().endswith('.unitypackage'):
            packages.append(leaf)
        stem, _ = _stem(leaf)
        part, targets, _, _ = _split(stem, avatars)
        inside.update(targets)
        if not p and not manual and not gimmick_tags:
            kinds.extend(_types(part))
    kinds = list(dict.fromkeys(kinds))
    if not (p or manual or explicit or kinds or gimmick_tags):
        if len(packages) == 1 and not code:
            candidate = classify(packages[0], [], products, kor)
            if candidate.get('cat') == '8':
                if avs and candidate['avs'] and avs != candidate['avs']:
                    return {'reason': '파일명과 내부 패키지의 아바타가 다릅니다.'}
                if avs and not candidate['avs']:
                    candidate.update(avs=avs, sub=' + '.join(avs))
                return candidate
        return {'reason': '의상은 상품명__아바타, 기믹은 기믹__상품명__아바타로 지정하세요.', 'inspect_contents': True}

    category = str(p['cat']) if p else ('8' if manual or gimmick_tags else '2')
    addon = category == '2' and signal
    if manual and category != '8':
        return {'reason': '명시한 기믹 이름과 기존 의상 이름이 겹칩니다.'}
    if not manual and not p and gimmick_tags and (kinds or (signal and _ADDON.search(_words(name)))):
        return {'reason': '의상 부속인지 확인하세요. 독립 기믹은 기믹__상품명__아바타 형식으로 지정하세요.'}
    if p:
        title = p['name']
        if not code and len(p.get('codes', [])) == 1:
            code = p['codes'][0]
    if not title or len(title) > 120 or _RESERVED.match(title) or _INVALID.search(title):
        return {'reason': '제품 이름을 확인해 주세요.'}

    if full:
        avs = sorted(set(avs) | inside)
    elif not avs and not common:
        avs = sorted(inside)
        full = len(avs) > 1
    if full:
        sub = 'Fullpack'
    elif avs:
        sub = ' + '.join(avs)
    elif common or addon or category == '8':
        sub = 'Common'
    else:
        sub = 'Fullpack'
    if category == '8' and role in ('Active', 'Passive'):
        sub = role

    note = ''
    if category == '8':
        kinds = ['기믹', *gimmick_tags, *(p or {}).get('tags', [])]
        description = f'{title} 기믹 패키지입니다.'
        if role in ('Base', 'Effect'):
            note = '기본 구성 파일입니다.' if role == 'Base' else '효과 파일입니다.'
    else:
        kinds = list((p or {}).get('tags') or kinds or ['종류 미확인'])
        if len(kinds) > 1 and '의상' in kinds:
            kinds.remove('의상')
        description = f'{title} 의상 패키지입니다.'
        if addon:
            note = '이 의상에 딸린 추가 기믹입니다.'
    return dict(cat=category, name=title, existing=str(p['id']) if p else '', sub=sub,
                avs=avs, tags=list(dict.fromkeys(kinds)), desc=(p or {}).get('desc') or description,
                aliases=list((p or {}).get('aliases', [])), code=code, note=note, addon=addon)

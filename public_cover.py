"""Read one public, all-ages BOOTH clothing thumbnail. Python 3.10 stdlib."""

import base64
import http.client
import json
import re
import ssl
import time
import unicodedata
import zlib


_IMAGE_PATH = re.compile(
    r"https://booth\.pximg\.net/c/(?:72x72|300x300)_a2_g5/"
    r"([a-z0-9-]{1,80})/i/([0-9]{1,9})/([a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,199})"
)
_RESTRICTED = re.compile(r"R[\s‐‑–—-]*18|18\s*禁|成人向け|18歳以上|18歳未満|年齢制限|18\+", re.I)
_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")


def _get(host, path, allowed, maximum, deadline):
    # Direct HTTPS only: no cookies, proxy credentials, redirects or search.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    conn = http.client.HTTPSConnection(host, timeout=min(4, remaining), context=context)
    try:
        conn.request("GET", path, headers={
            "Accept": ", ".join(allowed), "Accept-Encoding": "identity",
            "User-Agent": "Wardrobe/1.0", "Connection": "close",
        })
        with conn.getresponse() as response:
            mime = response.headers.get_content_type()
            if response.status != 200 or mime not in allowed:
                raise ValueError("Unexpected response")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Unexpected encoding")
            length = response.getheader("Content-Length")
            if length is not None and not 0 < int(length) <= maximum:
                raise ValueError("Invalid response size")
            data = bytearray()
            while len(data) <= maximum and time.monotonic() < deadline:
                chunk = response.read1(min(65536, maximum + 1 - len(data)))
                if not chunk:
                    if length is not None and len(data) != int(length):
                        raise ValueError("Truncated response")
                    return mime, bytes(data)
                data.extend(chunk)
            raise ValueError("Size or time limit exceeded")
    finally:
        conn.close()


def _jpeg300(data):
    if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
        return False
    pos, frame = 2, False
    while pos + 4 < len(data):
        if data[pos] != 255:
            return False
        while pos < len(data) and data[pos] == 255:
            pos += 1
        if pos + 3 > len(data):
            return False
        marker = data[pos]
        pos += 1
        size = int.from_bytes(data[pos:pos+2], "big")
        if size < 2 or pos + size > len(data) - 2:
            return False
        if marker in (0xC0, 0xC1, 0xC2):
            if frame or size < 11 or data[pos+2:pos+7] != b"\x08\x01\x2c\x01\x2c":
                return False
            frame = True
        elif marker == 0xDA:
            return frame and size >= 8 and pos + size < len(data) - 2
        elif marker not in (0xC4, 0xCC, 0xDB, 0xDD, 0xFE) and not 0xE0 <= marker <= 0xEF:
            return False
        pos += size
    return False


def _png300(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos, image = 8, False
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos:pos+4], "big")
        kind = data[pos+4:pos+8]
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], "big"):
            return False
        if pos == 8:
            if kind != b"IHDR" or size != 13 or data[16:24] != (300).to_bytes(4, "big") * 2:
                return False
        elif kind in (b"IHDR", b"acTL", b"fcTL", b"fdAT"):
            return False
        elif kind == b"IDAT" and size:
            image = True
        elif kind == b"IEND":
            return image and size == 0 and end + 4 == len(data)
        pos = end + 4
    return False


def _webp300(data):
    def le(b):
        return int.from_bytes(b, "little")
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP" or le(data[4:8]) != len(data) - 8:
        return False
    pos, frame = 12, False
    while pos + 8 <= len(data):
        kind = data[pos:pos+4]
        size = le(data[pos+4:pos+8])
        pos += 8
        if pos + size > len(data) or kind in (b"ANIM", b"ANMF"):
            return False
        if kind == b"VP8X":
            if pos != 20 or size != 10 or data[pos] & 2 or data[pos+4:pos+10] != b"\x2b\x01\x00" * 2:
                return False
        if kind in (b"VP8 ", b"VP8L"):
            if frame:
                return False
            if kind == b"VP8 ":
                if size <= 10 or data[pos+3:pos+6] != b"\x9d\x01\x2a":
                    return False
                w, h = le(data[pos+6:pos+8]) & 16383, le(data[pos+8:pos+10]) & 16383
            else:
                if size <= 5 or data[pos] != 47:
                    return False
                dims = le(data[pos+1:pos+5])
                w, h = (dims & 16383) + 1, ((dims >> 14) & 16383) + 1
            if (w, h) != (300, 300):
                return False
            frame = True
        pos += size + (size & 1)
    return frame and pos == len(data)


def public_cover(code: int) -> dict | None:
    """Return a verified thumbnail data URI and product metadata, or None."""
    if type(code) is not int or not 1 <= code <= 999_999_999:
        return None
    try:
        deadline = time.monotonic() + 10
        _, raw = _get("booth.pm", f"/ja/items/{code}.json",
                      ("application/json",), 1_500_000, deadline)
        item = json.loads(raw.decode("utf-8"))
        if (type(item.get("id")) is not int or item["id"] != code or item.get("is_adult") is not False
                or item.get("is_placeholder") or item["category"]["id"] != 209):
            return None
        title, shop = item["name"].strip(), item["shop"]["name"].strip()
        if (not title or not shop or len(title) > 512 or len(shop) > 256
                or _RESTRICTED.search(unicodedata.normalize("NFKC", title + " " + shop))):
            return None
        match = _IMAGE_PATH.fullmatch(item["images"][0]["resized"])
        if not match or match[2] != str(code):
            return None
        path = f"/c/300x300_a2_g5/{match[1]}/i/{code}/{match[3]}"
        mime, data = _get("booth.pximg.net", path, _IMAGE_TYPES, 1_100_000, deadline)
        if not dict(zip(_IMAGE_TYPES, (_jpeg300, _png300, _webp300)))[mime](data):
            return None
        payload = base64.b64encode(data).decode("ascii")
        return dict(code=code, title=title, shop=shop, source="https://booth.pximg.net"+path, image=f"data:{mime};base64,{payload}")
    except (OSError, http.client.HTTPException, ValueError, TypeError,
            KeyError, IndexError, AttributeError, RecursionError, OverflowError):
        return None

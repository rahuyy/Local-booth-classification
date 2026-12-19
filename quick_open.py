"""One local wardrobe session. Only a validated catalog selection may be sent."""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

HOME = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HOME))

import open_file as op

# No catalog, archive, file system path or permanent ticket is served over HTTP.
PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8">
<title>BOOTH 옷장 · 파일 열기</title>
<style>body{font:15px/1.7 'Malgun Gothic',sans-serif;margin:24px;color:#27253a}
b{color:#6142cb}button{padding:7px 16px;border:0;border-radius:7px;cursor:pointer}</style>
<b>BOOTH 옷장</b><p>옷장에 요청을 전달하고 있습니다.</p>
<button type="button">닫기</button><script>
const msg=document.querySelector('p'),selection=location.hash.slice(1);
history.replaceState(null,'','/open');
document.querySelector('button').onclick=()=>window.close();
async function submit(){
 try{
   if(!selection)throw Error();
   const response=await fetch('/select',{method:'POST',mode:'same-origin',credentials:'omit',
     headers:{'X-Closet':'open','Content-Type':'text/plain'},body:selection,
     signal:AbortSignal.timeout(8000)});
   if(!response.ok)throw Error();
   msg.textContent='요청을 전달했습니다. 파일 열기 창을 확인하세요.';
   setTimeout(()=>window.close(),220);
 }catch{msg.textContent='연결을 확인할 수 없습니다. 옷장 바로가기 또는 실행 프로그램의 ‘옷장 열기’로 다시 열어 주세요.'}
}
submit();
</script></html>""".encode("utf-8")
IDLE = 3600


def binding():
    import winreg
    path = HOME / "binding.json"
    op.require(op.local(path).st_size < 32768)
    cfg = json.loads(path.read_bytes())
    spec = cfg["openFiles"]
    op.require(re.fullmatch("boothcloset-[a-f0-9]{16}", spec["scheme"]))
    key = "Software\\Classes\\" + spec["scheme"]
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as reg:
        op.require(winreg.QueryValueEx(reg, "BoothClosetOwner")[0] == str(HOME))
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + r"\shell\open\command") as reg:
        op.require(winreg.QueryValueEx(reg, "")[0] == cfg["command"])
    for name in ("members.py", "package_cache.py", "open_file.py", "quick_open.py"):
        file = HOME / name
        op.local(file)
        op.require(hashlib.sha256(file.read_bytes()).hexdigest() == cfg["hashes"][name])
    return cfg


def accept(body, nonce, original):
    key, slash, selected = body.partition("/")
    op.require(slash and hmac.compare_digest(nonce, key))
    spec = original["openFiles"]
    link = spec["scheme"] + "://open/" + spec["ticket"] + "/" + selected
    op.parse_link(link, original)
    op.require(binding() == original)
    subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8",
                      str(HOME / "open_file.py"), link], cwd=str(HOME))


class Request(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, payload=b""):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def valid(self, path):
        return self.path == path and self.headers.get_all("Host") == [self.server.host]

    def do_GET(self):
        if self.valid("/open"):
            self.reply(200, PAGE)
        else:
            self.reply(404)

    def do_POST(self):
        if (not self.valid("/select") or self.headers.get_all("Origin") != ["http://" + self.server.host]
                or self.headers.get_all("X-Closet") != ["open"] or "Transfer-Encoding" in self.headers
                or self.headers.get_content_type() != "text/plain"):
            return self.reply(403)
        try:
            lengths = self.headers.get_all("Content-Length") or []
            op.require(len(lengths) == 1 and lengths[0].isdigit() and 1 <= int(lengths[0]) <= 170)
            data = self.rfile.read(int(lengths[0]))
            op.require(len(data) == int(lengths[0]))
            accept(data.decode("ascii"), self.server.nonce, self.server.config)
        except Exception:
            self.reply(403)
            return
        self.server.last_used = time.monotonic()
        self.reply(204)


class Session(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, cfg):
        self.nonce = secrets.token_hex(24)
        self.config = cfg
        self.last_used = time.monotonic()
        super().__init__(("127.0.0.1", 0), Request)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.timeout = 2

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(4)
        return conn, addr

    def handle_error(self, request, client_address):
        pass

    def catalog_url(self, path):
        return path.as_uri() + "#closet=" + str(self.server_port) + "." + self.nonce


def browser():
    import winreg
    for name in ("chrome.exe", "msedge.exe", "firefox.exe"):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + name
                with winreg.OpenKey(hive, key) as reg:
                    exe = Path(winreg.QueryValueEx(reg, "")[0].strip('"'))
                if exe.name.lower() == name and exe.is_absolute() and exe.is_file():
                    return str(exe)
            except OSError:
                continue
    raise ValueError("Chrome, Edge 또는 Firefox의 설치 위치를 확인하세요.")


def run():
    cfg = binding()
    root, _, _ = op.read_catalog(cfg)
    with Session(cfg) as session:
        subprocess.Popen([browser(), session.catalog_url(root / cfg["app"])])
        while time.monotonic() - session.last_used < IDLE:
            session.handle_request()


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        op.notify("옷장 바로 열기 연결을 시작하지 못했습니다.\n" + op.friendly_error(exc))

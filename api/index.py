"""Budget Buddy API for Vercel (Python serverless function, standard library only).
Storage: Upstash Redis over its REST API (add it from Vercel > Storage / Marketplace)."""
import hashlib, hmac, json, os, secrets, time, urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

def _env(*suffixes):
    for k, v in os.environ.items():
        if v and any(k.endswith(x) for x in suffixes):
            return v
    return ""

URL = _env("REST_API_URL", "REDIS_REST_URL")
TOKEN = _env("REST_API_TOKEN", "REDIS_REST_TOKEN")
TOKEN_TTL = 60 * 60 * 24 * 60  # logins last 60 days

def redis(*cmd):
    req = urllib.request.Request(URL, data=json.dumps(list(cmd)).encode(),
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())["result"]

hp = lambda p, s: hashlib.pbkdf2_hmac("sha256", p.encode(), s, 200000)

def forecast(hist, cur, day, dim):
    ys = [float(h["total"]) for h in hist if h["month"] < cur][-6:]
    now = [float(h["total"]) for h in hist if h["month"] == cur]
    if now and day > 0:
        ys.append(now[0] / day * dim)
    n = len(ys)
    if n == 0: return 0, "no data"
    if n < 3: return sum(ys) / n, "average"
    mx, my = (n - 1) / 2, sum(ys) / n
    b = sum((i - mx) * (y - my) for i, y in enumerate(ys)) / sum((i - mx) ** 2 for i in range(n))
    return max(0, my + b * (n - mx)), "trend"

class handler(BaseHTTPRequestHandler):
    def out(self, code, obj=None):
        body = json.dumps(obj if obj is not None else {}).encode()
        self.send_response(code)
        for k, v in (("Content-Type", "application/json"), ("Content-Length", str(len(body))),
                     ("Cache-Control", "no-store"), ("Access-Control-Allow-Origin", "*"),
                     ("Access-Control-Allow-Headers", "Content-Type, Authorization"),
                     ("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")):
            self.send_header(k, v)
        self.end_headers()
        if code != 204: self.wfile.write(body)

    def route(self):
        u = urlparse(self.path)
        r = (parse_qs(u.query).get("r") or [""])[0] or u.path
        return "/" + r.strip("/").replace("api/", "", 1).split("/")[-1]

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: return json.loads(self.rfile.read(n) or b"{}") if n < 1_000_000 else {}
        except ValueError: return {}

    def user(self):
        t = self.headers.get("Authorization", "")[7:]
        return redis("GET", "tok:" + t) if t else None

    def issue(self, name):
        t = secrets.token_hex(24)
        redis("SET", "tok:" + t, name, "EX", TOKEN_TTL)
        self.out(200, {"token": t})

    def do_OPTIONS(self): self.out(204)

    def run(self, method):
        if not URL or not TOKEN:
            return self.out(500, {"error": "Database not connected. Add Upstash Redis in Vercel Storage."})
        try:
            self.dispatch(method)
        except Exception:
            self.out(500, {"error": "Server error"})

    def do_GET(self): self.run("GET")
    def do_PUT(self): self.run("PUT")
    def do_POST(self): self.run("POST")

    def dispatch(self, method):
        r = self.route()
        if r == "/data" and method == "GET":
            u = self.user()
            if not u: return self.out(401, {"error": "Please log in again"})
            rec = json.loads(redis("GET", "user:" + u) or "{}")
            return self.out(200, {"data": rec.get("data")})
        if r == "/data" and method == "PUT":
            u, b = self.user(), self.body()
            if not u: return self.out(401, {"error": "Please log in again"})
            if not isinstance(b.get("data"), dict) or "profile" not in b["data"]:
                return self.out(400, {"error": "Bad data"})
            rec = json.loads(redis("GET", "user:" + u) or "{}")
            rec["data"] = b["data"]
            redis("SET", "user:" + u, json.dumps(rec))
            return self.out(200, {"ok": True})
        if method != "POST": return self.out(404, {"error": "Not found"})
        b = self.body()
        if r == "/predict":
            try: f, m = forecast(b.get("history", []), b.get("current", ""), int(b.get("day", 0)), int(b.get("dim", 30)))
            except (KeyError, TypeError, ValueError): return self.out(400, {"error": "Bad data"})
            return self.out(200, {"forecast": round(f), "method": m})
        name, pw = str(b.get("username", "")).strip().lower(), str(b.get("password", ""))
        if r == "/register":
            if not 3 <= len(name) <= 30 or len(pw) < 6:
                return self.out(400, {"error": "Username 3+ characters, password 6+"})
            salt = os.urandom(16)
            rec = json.dumps({"salt": salt.hex(), "hash": hp(pw, salt).hex(), "data": None})
            if redis("SET", "user:" + name, rec, "NX") is None:
                return self.out(409, {"error": "That username is taken"})
            return self.issue(name)
        if r == "/login":
            ip = (self.headers.get("X-Forwarded-For") or "?").split(",")[0].strip()
            k = "fail:" + ip
            if int(redis("GET", k) or 0) >= 10:
                return self.out(429, {"error": "Too many attempts. Try again in a few minutes"})
            raw = redis("GET", "user:" + name)
            if raw:
                rec = json.loads(raw)
                if hmac.compare_digest(hp(pw, bytes.fromhex(rec["salt"])).hex(), rec["hash"]):
                    return self.issue(name)
            redis("INCR", k); redis("EXPIRE", k, 600)
            return self.out(401, {"error": "Wrong username or password"})
        self.out(404, {"error": "Not found"})

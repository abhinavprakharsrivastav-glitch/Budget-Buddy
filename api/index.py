"""Budget Buddy API for Vercel (Python serverless function, standard library only).
Storage: Upstash Redis over its REST API.  Email (password reset codes): SMTP, e.g. Gmail app password."""
import hashlib, hmac, json, os, re, secrets, smtplib, urllib.request
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

def _env(*suffixes):
    """Find the Upstash REST variable whatever prefix Vercel gave it (KV_, UPSTASH_, STORAGE_, ...)."""
    for k, v in os.environ.items():
        if v and any(k.endswith(x) for x in suffixes):
            return v
    return ""

URL = _env("REST_API_URL", "REDIS_REST_URL")
TOKEN = _env("REST_API_TOKEN", "REDIS_REST_TOKEN")
TOKEN_TTL = 60 * 60 * 24 * 60   # logins last 60 days
CODE_TTL = 600                  # reset codes last 10 minutes
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def redis(*cmd):
    req = urllib.request.Request(URL, data=json.dumps(list(cmd)).encode(),
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())["result"]

hp = lambda p, s: hashlib.pbkdf2_hmac("sha256", p.encode(), s, 200000)
code_hash = lambda email, code: hmac.new(TOKEN.encode(), (email + ":" + code).encode(), "sha256").hexdigest()

def send_mail(to, code):
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
    user, pw = os.environ.get("SMTP_USER", "").strip(), os.environ.get("SMTP_PASS", "").strip()
    if not user or not pw:
        raise RuntimeError("smtp not configured")
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "Your Budget Buddy reset code", os.environ.get("SMTP_FROM") or user, to
    m.set_content(f"Your Budget Buddy password reset code is {code}\n\nIt works for 10 minutes. "
                  "If you did not ask for this, you can ignore this email; your password has not changed.")
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=6) as s:
        s.starttls(); s.login(user, pw.replace(" ", "")); s.send_message(m)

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
        raw = redis("GET", "tok:" + t) if t else None
        if not raw: return None
        name, _, v = raw.partition("|")
        rec = redis("GET", "user:" + name)
        # a password reset bumps "v", which signs out every older login
        if not rec or json.loads(rec).get("v", 0) != int(v or 0): return None
        return name

    def issue(self, name, v=0):
        t = secrets.token_hex(24)
        redis("SET", "tok:" + t, f"{name}|{v}", "EX", TOKEN_TTL)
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

    def too_many(self, key, limit, ttl):
        n = int(redis("INCR", key))
        if n == 1: redis("EXPIRE", key, ttl)
        return n > limit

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

        if r == "/logout":
            t = self.headers.get("Authorization", "")[7:]
            if t: redis("DEL", "tok:" + t)   # the token stops working immediately
            return self.out(200, {"ok": True})

        name = str(b.get("email") or b.get("username") or "").strip().lower()
        pw = str(b.get("password", ""))
        ip = (self.headers.get("X-Forwarded-For") or "?").split(",")[0].strip()

        if r == "/register":
            if not EMAIL_RE.match(name) or len(name) > 100: return self.out(400, {"error": "Enter a valid email address"})
            if len(pw) < 6: return self.out(400, {"error": "Password must be at least 6 characters"})
            salt = os.urandom(16)
            rec = json.dumps({"salt": salt.hex(), "hash": hp(pw, salt).hex(), "email": name, "v": 0, "data": None})
            if redis("SET", "user:" + name, rec, "NX") is None:
                return self.out(409, {"error": "An account with this email already exists"})
            return self.issue(name, 0)

        if r == "/login":
            if int(redis("GET", "fail:" + ip) or 0) >= 10:
                return self.out(429, {"error": "Too many attempts. Try again in a few minutes"})
            raw = redis("GET", "user:" + name)
            if raw:
                rec = json.loads(raw)
                if hmac.compare_digest(hp(pw, bytes.fromhex(rec["salt"])).hex(), rec["hash"]):
                    return self.issue(name, rec.get("v", 0))
            redis("INCR", "fail:" + ip); redis("EXPIRE", "fail:" + ip, 600)
            return self.out(401, {"error": "Wrong email or password"})

        if r == "/forgot":
            # Always answers the same, so nobody can use this to find out which emails have accounts.
            if not EMAIL_RE.match(name): return self.out(400, {"error": "Enter a valid email address"})
            if self.too_many("fgip:" + ip, 10, 3600) or self.too_many("fgem:" + name, 3, 900):
                return self.out(429, {"error": "Too many code requests. Wait 15 minutes and try again"})
            if not redis("GET", "user:" + name):
                print("FORGOT: no account with that email, nothing sent", flush=True)   # only visible in Vercel > Logs
            else:
                code = f"{secrets.randbelow(1000000):06d}"
                # Save the code first: if the function is cut off while the mail is being sent,
                # the code in the email must still be valid.
                redis("SET", "reset:" + name, code_hash(name, code), "EX", CODE_TTL)
                redis("DEL", "rfail:" + name)
                try: send_mail(name, code)
                except Exception as e:
                    print("SMTP ERROR:", repr(e), flush=True)  # shows up in Vercel > Logs
                    redis("DEL", "reset:" + name)
                    return self.out(500, {"error": "Could not send the email. Check SMTP_USER and SMTP_PASS in Vercel"})
                print("FORGOT: email handed to the mail server", flush=True)
            return self.out(200, {"ok": True})

        if r == "/reset":
            code = str(b.get("code", "")).strip()
            if not EMAIL_RE.match(name) or not re.fullmatch(r"\d{6}", code): return self.out(400, {"error": "Enter the 6-digit code"})
            if len(pw) < 6: return self.out(400, {"error": "Password must be at least 6 characters"})
            if int(redis("GET", "rfail:" + name) or 0) >= 5:
                return self.out(429, {"error": "Too many wrong codes. Ask for a new code in a few minutes"})
            stored, raw = redis("GET", "reset:" + name), redis("GET", "user:" + name)
            if not stored or not raw or not hmac.compare_digest(stored, code_hash(name, code)):
                self.too_many("rfail:" + name, 10**9, CODE_TTL)   # count only wrong tries
                return self.out(400, {"error": "That code is wrong or has expired"})
            rec = json.loads(raw)
            salt = os.urandom(16)
            rec.update(salt=salt.hex(), hash=hp(pw, salt).hex(), v=rec.get("v", 0) + 1)
            redis("SET", "user:" + name, json.dumps(rec))
            redis("DEL", "reset:" + name); redis("DEL", "rfail:" + name)
            return self.issue(name, rec["v"])

        self.out(404, {"error": "Not found"})

#!/usr/bin/env python3
"""Budget Buddy server: serves the app, accounts, sync and forecasting. Standard library only.
Run:  python3 server.py [port]   then open http://localhost:8000"""
import hashlib, json, os, secrets, sqlite3, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", HERE); os.makedirs(DATA, exist_ok=True)
db = sqlite3.connect(os.path.join(DATA, "budget_buddy.db"), check_same_thread=False)
db.executescript("create table if not exists users(name text primary key,salt blob,hash blob,data text);"
                 "create table if not exists tokens(token text primary key,name text);")
L = threading.Lock()
FAILS = {}
def blocked(ip):
    t = time.time(); FAILS[ip] = [x for x in FAILS.get(ip, []) if t - x < 600]; return len(FAILS[ip]) >= 10
hp = lambda p, s: hashlib.pbkdf2_hmac("sha256", p.encode(), s, 200000)

def forecast(hist, cur, day, dim):
    ys = [float(h["total"]) for h in hist if h["month"] < cur][-6:]
    now = [float(h["total"]) for h in hist if h["month"] == cur]
    if now and day > 0:
        ys.append(now[0] / day * dim)  # pace-projected current month
    n = len(ys)
    if n == 0: return 0, "no data"
    if n < 3: return sum(ys) / n, "average"
    mx, my = (n - 1) / 2, sum(ys) / n
    b = sum((i - mx) * (y - my) for i, y in enumerate(ys)) / sum((i - mx) ** 2 for i in range(n))
    return max(0, my + b * (n - mx)), "trend"

class H(BaseHTTPRequestHandler):
    def out(self, code, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Access-Control-Allow-Origin", "*"),
                     ("Access-Control-Allow-Headers", "Content-Type, Authorization"),
                     ("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")):
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: return json.loads(self.rfile.read(n) or b"{}") if n < 5_000_000 else {}
        except ValueError: return {}
    def user(self):
        with L: r = db.execute("select name from tokens where token=?", (self.headers.get("Authorization", "")[7:],)).fetchone()
        return r and r[0]
    def token(self, name):
        t = secrets.token_hex(24)
        with L: db.execute("insert into tokens values(?,?)", (t, name)); db.commit()
        self.out(200, {"token": t})
    def do_OPTIONS(self): self.out(204, raw=b"")
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self.out(200, raw=open(os.path.join(HERE, "budget_buddy.html"), "rb").read(), ctype="text/html; charset=utf-8")
        if self.path == "/api/data":
            u = self.user()
            if not u: return self.out(401, {"error": "Please log in again"})
            with L: d = db.execute("select data from users where name=?", (u,)).fetchone()[0]
            return self.out(200, {"data": json.loads(d) if d else None})
        self.out(404, {"error": "Not found"})
    def do_PUT(self):
        u, b = self.user(), self.body()
        if not u: return self.out(401, {"error": "Please log in again"})
        if self.path != "/api/data" or not isinstance(b.get("data"), dict) or "profile" not in b["data"]:
            return self.out(400, {"error": "Bad data"})
        with L: db.execute("update users set data=? where name=?", (json.dumps(b["data"]), u)); db.commit()
        self.out(200, {"ok": True})
    def do_POST(self):
        b = self.body()
        if self.path == "/api/predict":
            try: f, m = forecast(b.get("history", []), b.get("current", ""), int(b.get("day", 0)), int(b.get("dim", 30)))
            except (KeyError, TypeError, ValueError): return self.out(400, {"error": "Bad data"})
            return self.out(200, {"forecast": round(f), "method": m})
        name, pw = str(b.get("username", "")).strip().lower(), str(b.get("password", ""))
        if self.path == "/api/register":
            if not 3 <= len(name) <= 30 or len(pw) < 6: return self.out(400, {"error": "Username 3+ characters, password 6+"})
            salt = os.urandom(16)
            try:
                with L: db.execute("insert into users values(?,?,?,null)", (name, salt, hp(pw, salt))); db.commit()
            except sqlite3.IntegrityError: return self.out(409, {"error": "That username is taken"})
            return self.token(name)
        if self.path == "/api/login":
            ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
            if blocked(ip): return self.out(429, {"error": "Too many attempts. Try again in a few minutes"})
            with L: r = db.execute("select salt,hash from users where name=?", (name,)).fetchone()
            if r and secrets.compare_digest(hp(pw, r[0]), r[1]): return self.token(name)
            FAILS.setdefault(ip, []).append(time.time()); return self.out(401, {"error": "Wrong username or password"})
        self.out(404, {"error": "Not found"})
    def log_message(self, *a): pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8000))
    print(f"Budget Buddy running at http://localhost:{port}  (phone: http://<this computer's IP>:{port})")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()

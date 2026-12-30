"""Haushaltsplaner: kleiner Server für Home Assistant.
Port 8099: nur Home Assistant (Ingress). Port 8080: nur mit gültiger Cloudflare-Access-Anmeldung.
Alle Personen teilen denselben Datenbestand."""
import json, math, os, re, signal, sys, threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
import jwt

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("HAUSHALT_DATA", "/data")
INGRESS = os.environ.get("HAUSHALT_INGRESS", "172.30.32.2")
STATE = os.path.join(DATA, "haushalt.json")
LOCK = threading.Lock()
try:
    with open(os.path.join(DATA, "options.json"), encoding="utf8") as f:
        OPT = json.load(f)
except FileNotFoundError:
    OPT = {}
opt = lambda k: str(OPT.get(k) or "").strip()
TEAM = re.sub(r"^https?://|/.*$", "", opt("access_team"))
if TEAM and "." not in TEAM:
    TEAM += ".cloudflareaccess.com"
AUD = opt("access_aud")
OWNER = opt("email_ich").lower()
KEYS = jwt.PyJWKClient(f"https://{TEAM}/cdn-cgi/access/certs", cache_keys=True) if TEAM and AUD else None


def read(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()


PAGE, ICON = read("index.html"), read("icon.png")
VERSION = re.search(r"^## (\d+\.\d+\.\d+)", read("CHANGELOG.md").decode(), re.M)[1]

AREAS = {"gem", "brot", "fleisch", "kuehl", "vorrat", "getraenk", "haus", "rest", "basis"}
LIMITS = {"recipes": 1000, "plan": 4000, "items": 500, "bought": 3000, "often": 500, "child": 1, "notes": 1500, "tags": 1000}
OWNER_ONLY = {"recipes", "child"}  # Rezeptbuch und Name des Kindes
START = [("Milch", "kuehl"), ("Eier", "kuehl"), ("Butter", "kuehl"), ("Brot", "brot"), ("Kaffee", "getraenk"), ("Klarspüler", "haus"), ("Toilettenpapier", "haus"), ("Müllbeutel", "haus")]


# ---------- Prüfen ----------
def need(ok, what):
    if not ok:
        raise ValueError(what)


txt = lambda x, n: isinstance(x, str) and 0 < len(x.strip()) and len(x) <= n
num = lambda x, hi=100000: type(x) in (int, float) and math.isfinite(x) and 0 <= x <= hi
ident = lambda x: isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", x)


def day(x):
    need(isinstance(x, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", x), "Tag")
    date.fromisoformat(x)


def keys(v, must, may=()):
    need(isinstance(v, dict) and set(must) <= set(v) <= set(must) | set(may), "Felder")


def check_plan(i, v):
    need(ident(i), "Kennung")
    keys(v, ["d"], ["r", "x", "of", "p", "w", "k", "g", "h", "c", "v"])
    day(v["d"])
    need(sum(k in v for k in ("r", "x", "of")) == 1, "Art")
    need(ident(v["r"]) if "r" in v else txt(v["x"], 60) if "x" in v else ident(v["of"]) and v["of"] != i, "Gericht")
    need("x" in v or "p" in v, "Portionen")
    need("p" not in v or type(v["p"]) is int and 1 <= v["p"] <= 12, "Portionen")
    need(v.get("w", 1) == 1 and v.get("k", "mit") in ("mit", "gem", "nix") and v.get("v", "veg") in ("veg", "halb") and v.get("c", "haupt") in ("vor", "haupt", "bei", "nach"), "Angabe")
    g = v.get("g", [])
    need(isinstance(g, list) and len(g) <= 20 and all(txt(x, 40) for x in g), "Gemüse")
    h = v.get("h", [])  # Zutaten, die schon im Haus sind
    need(isinstance(h, list) and len(h) <= 60 and all(txt(x, 60) for x in h), "Vorhanden")


def check_items(i, v):
    need(ident(i), "Kennung")
    keys(v, ["n", "q", "a"], ["ok", "t"])
    need("t" not in v or txt(v["t"], 120), "Notiz")
    need(txt(v["n"], 60) and isinstance(v["q"], str) and len(v["q"]) <= 30 and v["a"] in AREAS and type(v.get("ok", False)) is bool, "Produkt")


def check_bought(i, v):
    need(isinstance(i, str) and len(i) <= 120 and re.match(r"\d{4}-\d\d-\d\d\|", i) and num(v), "Einkauf")
    day(i[:10])


def check_often(i, v):
    need(txt(i, 80), "Kennung")
    keys(v, ["n", "a"], ["t", "c"])
    need(num(v.get("c", 0), 1e9), "Anzahl")
    need(txt(v["n"], 60) and v["a"] in AREAS and num(v.get("t", 0), 1e14), "Produkt")


def check_notes(i, v):
    need(txt(i, 100) and txt(v, 120), "Notiz")


def check_tags(i, v):
    need(txt(i, 80), "Kennung")
    keys(v, ["q", "n"])
    need(all(isinstance(v[k], list) and len(v[k]) <= 12 and all(txt(x, 120) for x in v[k]) for k in ("q", "n")), "Tags")


def check_child(i, v):
    need(i == "n" and txt(v, 40), "Name")


def check_recipes(i, v):
    need(ident(i), "Kennung")
    keys(v, ["n", "k", "min", "por", "c", "z", "s", "kid"], ["t", "veg", "vt"])
    t = v.get("t", [])  # weitere Filter neben der Kategorie
    need(isinstance(t, list) and len(t) <= 6 and all(txt(x, 30) for x in t), "Filter")
    need(txt(v["n"], 80) and txt(v["k"], 30) and isinstance(v["kid"], str) and len(v["kid"]) <= 400, "Text")
    need(num(v["min"], 2000) and num(v["por"], 50) and v["por"] > 0, "Zahl")
    c = v["c"]
    need(isinstance(c, list) and len(c) == 4 and all(isinstance(x, str) and re.fullmatch(r"#[0-9a-f]{6}", x) for x in c[:3]) and c[3] in ("n", "d", "p"), "Bild")
    need(isinstance(v["z"], list) and 0 < len(v["z"]) <= 60 and all(isinstance(z, list) and len(z) == 4 and txt(z[0], 60) and num(z[1]) and z[1] > 0 and txt(z[2], 20) and z[3] in AREAS for z in v["z"]), "Zutaten")
    g = v.get("veg", [])  # Ersatz für Fleisch: [Zutat] oder [Zutat, Ersatz, Menge, Einheit, Abteilung]
    names = {z[0] for z in v["z"]}
    need(isinstance(g, list) and len(g) <= 10 and all(isinstance(x, list) and len(x) in (1, 5) and isinstance(x[0], str) and x[0] in names for x in g), "Ersatz")
    need(all(txt(x[1], 60) and num(x[2]) and x[2] > 0 and txt(x[3], 20) and x[4] in AREAS for x in g if len(x) == 5), "Ersatz")
    need(isinstance(v.get("vt", ""), str) and len(v.get("vt", "")) <= 500, "Ersatz")
    need(isinstance(v["s"], list) and len(v["s"]) <= 40 and all(txt(x, 1000) for x in v["s"]), "Schritte")


CHECK = {"plan": check_plan, "items": check_items, "bought": check_bought, "often": check_often, "child": check_child, "notes": check_notes, "tags": check_tags, "recipes": check_recipes}


# ---------- Speicher ----------
def load():
    if not os.path.exists(STATE):  # eine defekte Datei soll auffallen und nicht überschrieben werden
        return {"v": 0, "s": {**{k: {} for k in LIMITS}, "often": {n.lower(): {"n": n, "a": a} for n, a in START}}}
    with open(STATE, encoding="utf8") as f:
        x = json.load(f)
    for k in LIMITS:  # Sammlungen, die es in älteren Versionen noch nicht gab
        x["s"].setdefault(k, {})
    return x


def store(x):
    with open(STATE + ".tmp", "w", encoding="utf8") as f:
        json.dump(x, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(STATE + ".tmp", STATE)


def tidy(s):
    """Reste ohne zugehöriges Gericht und sehr alte Einträge entfernen."""
    p, old = s["plan"], (date.today() - timedelta(days=400)).isoformat()
    for i in [i for i, m in p.items() if m["d"] < old]:
        del p[i]
    for i in [i for i, m in p.items() if "of" in m and (m["of"] not in p or "of" in p[m["of"]])]:
        del p[i]
    old = (date.today() - timedelta(days=60)).isoformat()
    for i in [i for i in s["bought"] if i[:10] < old]:
        del s["bought"][i]
    for i in [i for i in s["notes"] if re.match(r"\d{4}-\d\d-\d\d\|", i) and i[:10] < old]:
        del s["notes"][i]
    if len(s["often"]) > LIMITS["often"] - 50:
        for i in sorted(s["often"], key=lambda i: s["often"][i].get("t", 0))[:50]:
            del s["often"][i]


def change(ops, owner):
    """Einzelne Einträge setzen oder löschen. Ganz oder gar nicht."""
    global DB
    need(isinstance(ops, list) and 0 < len(ops) <= 500, "Umfang")
    for op in ops:
        need(isinstance(op, list) and len(op) == 3 and isinstance(op[0], str) and op[0] in CHECK and isinstance(op[1], str), "Aufbau")
        need(owner or op[0] not in OWNER_ONLY, "Nicht erlaubt")
        if op[0] == "recipes" and isinstance(op[2], dict):  # nur einzelne Felder ändern ist erlaubt
            op[2] = {**DB["s"]["recipes"].get(op[1], {}), **op[2]}
        if op[2] is not None:
            CHECK[op[0]](op[1], op[2])
    with LOCK:
        s = {k: dict(v) for k, v in DB["s"].items()}
        for c, i, v in ops:
            if v is None:
                s[c].pop(i, None)
            else:
                s[c][i] = v
        tidy(s)
        need(all(len(s[k]) <= n for k, n in LIMITS.items()), "Zu viele Einträge")
        new = {"v": DB["v"] + 1, "s": s}
        store(new)
        DB = new
        return new


DB = load()


# ---------- Zugang ----------
class Base(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *a):
        pass

    def send(self, code, body, kind="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "SAMEORIGIN", **(extra or {})}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def person(self):
        try:
            me = self.who()
        except Exception as e:
            print("Zugang abgelehnt:", type(e).__name__)
            me = None
        if me is None:
            self.send(403, "Kein Zugang.".encode(), "text/plain; charset=utf-8")
        return me

    def do_GET(self):
        if self.person() is None:
            return
        path, _, query = self.path.partition("?")
        path = "/" + path.strip("/")
        if path in ("/", "/index.html"):
            return self.send(200, PAGE, "text/html; charset=utf-8")
        if path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"):
            return self.send(200, ICON, "image/png", {"Cache-Control": "private, max-age=86400"})
        if path == "/api/state":
            now = DB
            if parse_qs(query).get("v") == [str(now["v"])]:
                return self.send(200, {"v": now["v"]})
            return self.send(200, {**now, "version": VERSION})
        self.send(404, {"error": "Nicht gefunden"})

    def do_POST(self):
        me = self.person()
        if me is None:
            return
        if "/" + self.path.split("?")[0].strip("/") != "/api/change":
            return self.send(404, {"error": "Nicht gefunden"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            need(self.headers.get("X-Haushalt") == "1" and 0 < n <= 3_000_000, "Anfrage")
            new = change(json.loads(self.rfile.read(n))["ops"], me == "owner")
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return self.send(400, {"error": "Ungültig", "grund": str(e)[:200]})
        self.send(200, {**new, "version": VERSION})


class Ingress(Base):
    def who(self):
        return "owner" if self.client_address[0] == INGRESS else None


class Access(Base):
    def who(self):
        token = self.headers.get("Cf-Access-Jwt-Assertion")
        if not (KEYS and token):
            return None
        key = KEYS.get_signing_key_from_jwt(token).key
        c = jwt.decode(token, key, algorithms=["RS256"], audience=AUD, issuer=f"https://{TEAM}", options={"require": ["exp", "iss", "aud"]})
        mail = str(c.get("email") or "").strip().lower()
        if "@" not in mail or len(mail) > 254:  # z. B. Dienst-Token ohne Person
            return None
        return "owner" if mail == OWNER else mail


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))  # sauber beenden, wenn Home Assistant die App stoppt
    ext = ThreadingHTTPServer(("0.0.0.0", 8080), Access)
    threading.Thread(target=ext.serve_forever, daemon=True).start()
    print(f"Haushaltsplaner {VERSION} läuft. Zugang von außen:", "eingerichtet" if KEYS else "gesperrt (noch nicht eingerichtet)")
    ThreadingHTTPServer(("0.0.0.0", 8099), Ingress).serve_forever()

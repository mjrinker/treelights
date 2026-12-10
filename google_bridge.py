"""Google Home bridge for the tree lights.

A small separate web service that Google can reach (through a tunnel). It has two jobs:
  1. A tiny OAuth 2.0 server so you can link your Google account (a one-time step).
  2. The "fulfillment" endpoint that answers Google's SYNC, QUERY, EXECUTE and DISCONNECT requests.

It never touches the IR hardware itself. It forwards every command to the main app
(app.py) on this same Pi, so the main app and its web page stay on your home network only.
Run setup_bridge.py once before starting this.
"""
import hashlib, hmac, html, json, os, secrets, threading, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, request

BASE = Path(__file__).parent
CONFIG_FILE = BASE / "bridge_config.json"
STATE_FILE = BASE / "bridge_state.json"
APP_URL = os.environ.get("TREE_APP_URL", "http://127.0.0.1:8000")
PORT = int(os.environ.get("BRIDGE_PORT", "8001"))

DEVICE_ID = "christmas-tree"
AGENT_USER = "tree-owner"
GOOGLE_TIMER = "Google timer"        # name given to timers started by voice
MAX_TIMER_SEC = 366 * 86400          # the main app allows timers up to a year ahead
ACCESS_TTL = 3600                    # access tokens last an hour
CODE_TTL = 600                       # authorization codes last ten minutes
PBKDF2_ROUNDS = 100_000


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


CFG = load_config()
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024  # Google's requests are tiny; refuse anything big


# ---------- token storage (only hashes of tokens are saved) ----------
state_lock = threading.Lock()
codes = {}  # authorization codes live in memory only


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def load_state():
    try:
        d = json.loads(STATE_FILE.read_text())
    except Exception:
        d = {}
    for k in ("access", "refresh"):
        d.setdefault(k, {})
    return d


def save_state(d):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.chmod(tmp, 0o600)
    tmp.replace(STATE_FILE)


def issue_access():
    tok = secrets.token_urlsafe(32)
    with state_lock:
        d, now = load_state(), time.time()
        d["access"] = {k: v for k, v in d["access"].items() if v > now}
        d["access"][sha(tok)] = now + ACCESS_TTL
        save_state(d)
    return tok


def issue_refresh():
    tok = secrets.token_urlsafe(32)
    with state_lock:
        d = load_state()
        d["refresh"][sha(tok)] = int(time.time())
        save_state(d)
    return tok


def access_valid(tok):
    with state_lock:
        return load_state()["access"].get(sha(tok), 0) > time.time()


def refresh_valid(tok):
    with state_lock:
        return sha(tok) in load_state()["refresh"]


def revoke_all():
    with state_lock:
        d = load_state()
        d["access"], d["refresh"] = {}, {}
        save_state(d)


# ---------- sign-in protection ----------
fail_lock = threading.Lock()
fails = []
MAX_FAILS, FAIL_WINDOW = 5, 900


def locked_out():
    now = time.time()
    with fail_lock:
        fails[:] = [t for t in fails if now - t < FAIL_WINDOW]
        return len(fails) >= MAX_FAILS


def record_fail():
    with fail_lock:
        fails.append(time.time())


def same(a, b):
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def password_ok(pw):
    want = bytes.fromhex(CFG["password_hash"])
    got = hash_password(pw, bytes.fromhex(CFG["password_salt"]))
    return hmac.compare_digest(got, want)


def allowed_redirects():
    pid = CFG["project_id"]
    return {f"https://oauth-redirect.googleusercontent.com/r/{pid}",
            f"https://oauth-redirect-sandbox.googleusercontent.com/r/{pid}"}


# ---------- OAuth: authorization page ----------
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Link Christmas tree lights</title>
<style>
body{{font:16px/1.45 system-ui,sans-serif;background:#0d1b17;color:#f3ead8;margin:0;padding:24px}}
main{{max-width:420px;margin:8vh auto}}
h1{{font:600 1.5rem Georgia,serif;margin:0 0 12px}}
input{{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #27413a;background:#0a1512;color:inherit;font:inherit;margin:6px 0 14px}}
button{{padding:12px 16px;border-radius:12px;border:1px solid #27413a;background:transparent;color:inherit;font:inherit;cursor:pointer}}
button.go{{background:#e0a93e;border-color:#e0a93e;color:#1a1405;font-weight:600}}
.err{{color:#ff7a6b}}
small{{color:#9db2a8}}
</style></head><body><main>
<h1>Christmas tree lights</h1>
<p>By signing in, you are authorizing Google to control your devices.</p>
<form method="post">
<input type="hidden" name="client_id" value="{client_id}">
<input type="hidden" name="redirect_uri" value="{redirect_uri}">
<input type="hidden" name="state" value="{state}">
<input type="hidden" name="response_type" value="code">
<label>Password<input type="password" name="password" autocomplete="current-password" autofocus required></label>
<p class="err">{error}</p>
<button class="go" type="submit">Agree and link</button>
<button type="submit" name="cancel" value="1" formnovalidate>Cancel</button>
</form>
<p><small>This links your Google account to this Raspberry Pi. See Google's privacy policy at policies.google.com.</small></p>
</main></body></html>"""


@app.route("/oauth/authorize", methods=["GET", "POST"])
def authorize():
    a = request.values
    client_id, redirect_uri, state = a.get("client_id", ""), a.get("redirect_uri", ""), a.get("state", "")
    if not same(client_id, CFG.get("client_id")) or redirect_uri not in allowed_redirects() or a.get("response_type") != "code":
        return Response("Invalid request", 400)
    error = ""
    if request.method == "POST":
        if request.form.get("cancel"):
            return redirect(f"{redirect_uri}?{urllib.parse.urlencode({'error': 'access_denied', 'state': state})}")
        if locked_out():
            error = "Too many attempts. Try again in 15 minutes."
        elif password_ok(request.form.get("password", "")):
            code = secrets.token_urlsafe(32)
            codes[sha(code)] = {"exp": time.time() + CODE_TTL, "redirect_uri": redirect_uri}
            return redirect(f"{redirect_uri}?{urllib.parse.urlencode({'code': code, 'state': state})}")
        else:
            record_fail()
            error = "Wrong password."
    esc = html.escape
    return Response(PAGE.format(client_id=esc(client_id), redirect_uri=esc(redirect_uri), state=esc(state), error=esc(error)),
                    mimetype="text/html", headers={"Cache-Control": "no-store"})


# ---------- OAuth: token exchange ----------
@app.post("/oauth/token")
def token():
    cid, secret = request.form.get("client_id"), request.form.get("client_secret")
    if not cid and request.authorization:  # Google can be set to send these as a Basic auth header instead
        cid, secret = request.authorization.username, request.authorization.password
    if not (same(cid, CFG.get("client_id")) and same(secret, CFG.get("client_secret"))):
        return jsonify(error="invalid_client"), 401
    grant = request.form.get("grant_type")
    if grant == "authorization_code":
        entry = codes.pop(sha(request.form.get("code", "")), None)
        if not entry or entry["exp"] < time.time() or entry["redirect_uri"] != request.form.get("redirect_uri"):
            return jsonify(error="invalid_grant"), 400
        return jsonify(token_type="Bearer", access_token=issue_access(), refresh_token=issue_refresh(), expires_in=ACCESS_TTL)
    if grant == "refresh_token":
        if not refresh_valid(request.form.get("refresh_token", "")):
            return jsonify(error="invalid_grant"), 400
        return jsonify(token_type="Bearer", access_token=issue_access(), expires_in=ACCESS_TTL)
    return jsonify(error="unsupported_grant_type"), 400


# ---------- talking to the main app ----------
class AppError(Exception):
    def __init__(self, code, message=""):
        super().__init__(message)
        self.code, self.message = code, message


def call_app(method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(APP_URL + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Tree-Source": "google"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", "")
        except Exception:
            msg = ""
        raise AppError("hardError", msg)
    except (urllib.error.URLError, OSError) as e:
        raise AppError("deviceOffline", str(e))


# ---------- what the device looks like to Google ----------
NAMES = {1: "Color cycle", 2: "Multicolor", 3: "Warm white", 4: "Warm white with color", 5: "Color with warm white",
         6: "Slo-glo", 7: "Breathing", 8: "Multicolor flashing", 9: "Warm white flashing",
         10: "Color cycle flashing", 11: "In wave"}
WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven"]
PATTERNS = {f"mode{i}" for i in range(1, 12)}
REMOTE_TIMERS = {"timer6": ["6 hours", "six hours"], "timer8": ["8 hours", "eight hours"],
                 "timer6639": ["6639 hours"], "timer_clear": ["off", "cancel", "clear"]}
LEVEL_PCT = {1: 25, 2: 50, 3: 75, 4: 100}


def tile_list():
    """Which patterns also appear as their own switch in the Google Home app (the app shows only on/off
    and brightness for a light). Off by default. In bridge_config.json set "mode_tiles" to a list such
    as [3, 2, 6] (the remote's mode numbers), to true for all 11, or leave it out for none."""
    v = CFG.get("mode_tiles", False)
    if v is True:
        return list(range(1, 12))
    if isinstance(v, list):
        return sorted({n for n in v if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 11})
    return []


def tiles_enabled():
    return bool(tile_list())


def tile_id(n):
    return f"mode-{n}"


def tile_number(device_id):
    tail = (device_id or "")[5:] if (device_id or "").startswith("mode-") else ""
    n = int(tail) if tail.isdigit() else None
    return n if n in tile_list() else None


def tile_name(n):
    return f"Tree {NAMES[n].lower()}"


_last_preset = [None]  # the preset Google last ran (the tree can't tell us which one is showing)


def preset_key(pid):
    return "preset_" + pid


def preset_settings(presets):
    """One Google mode setting per saved preset, spoken as the preset's name. Names must differ, so repeats get a number."""
    out, seen = [], set()
    for p in presets:
        name, n = (p.get("name") or "Preset").strip(), 1
        while name.lower() in seen:
            n += 1
            name = f'{(p.get("name") or "Preset").strip()} {n}'
        seen.add(name.lower())
        out.append({"setting_name": preset_key(p["id"]), "setting_values": [{"setting_synonym": [name], "lang": "en"}]})
    return out


def available_modes(presets=()):
    pattern = [{"setting_name": f"mode{i}",
                "setting_values": [{"setting_synonym": [NAMES[i], f"mode {i}", f"mode {WORDS[i-1]}", str(i), WORDS[i-1]], "lang": "en"}]}
               for i in range(1, 12)]
    timers = [{"setting_name": k, "setting_values": [{"setting_synonym": v, "lang": "en"}]} for k, v in REMOTE_TIMERS.items()]
    modes = [
        {"name": "pattern", "name_values": [{"name_synonym": ["pattern", "mode", "light mode", "lights"], "lang": "en"}],
         "settings": pattern, "ordered": False},
        {"name": "remote_timer", "name_values": [{"name_synonym": ["remote timer", "tree timer", "built-in timer"], "lang": "en"}],
         "settings": timers, "ordered": False},
    ]
    if presets:  # Google needs at least one setting in a mode, so with no presets there is no preset mode
        modes.append({"name": "preset", "name_values": [{"name_synonym": ["preset", "scene", "setting"], "lang": "en"}],
                      "settings": preset_settings(presets), "ordered": False})
    return modes


def get_presets():
    try:
        return call_app("GET", "/api/state").get("presets", [])
    except AppError:
        return []


def sync():
    presets = get_presets()
    devices = [{
        "id": DEVICE_ID,
        "type": "action.devices.types.LIGHT",
        "traits": ["action.devices.traits.OnOff", "action.devices.traits.Brightness",
                   "action.devices.traits.Modes", "action.devices.traits.Timer"],
        "name": {"name": CFG.get("device_name", "Christmas tree"), "defaultNames": ["Christmas tree"],
                 "nicknames": ["Christmas lights"]},
        "willReportState": False,
        "deviceInfo": {"manufacturer": "DIY", "model": "IR remote bridge", "hwVersion": "1.0", "swVersion": "1.0"},
        "attributes": {
            "commandOnlyOnOff": CFG.get("command_only", False), "commandOnlyBrightness": CFG.get("command_only", False),
            "commandOnlyModes": CFG.get("command_only", False),
            "availableModes": available_modes(presets),
            "maxTimerLimitSec": MAX_TIMER_SEC,
        },
    }]
    if tiles_enabled():
        for n in tile_list():
            devices.append({
                "id": tile_id(n), "type": "action.devices.types.SWITCH", "traits": ["action.devices.traits.OnOff"],
                "name": {"name": tile_name(n), "defaultNames": [tile_name(n)], "nicknames": [f"Tree mode {n}"]},
                "willReportState": False,
                "deviceInfo": {"manufacturer": "DIY", "model": "IR remote bridge pattern", "hwVersion": "1.0", "swVersion": "1.0"},
                "attributes": {},
            })
    return {"agentUserId": AGENT_USER, "devices": devices}


def level_for(value):
    """1-4 means 'level n' (so 'brightness to 3' works). Anything else is treated as a percentage."""
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        v = 100
    v = max(0, min(100, v))
    if v <= 4:
        return max(1, v)
    return 1 if v <= 25 else 2 if v <= 50 else 3 if v <= 75 else 4


def google_timers():
    st = call_app("GET", "/api/state")
    mine = [t for t in st.get("timers", []) if t.get("name") == GOOGLE_TIMER]
    return mine, st.get("now_ms", int(time.time() * 1000))


def remaining(timers, now_ms):
    return max(0, round((timers[0]["run_at_ms"] - now_ms) / 1000)) if timers else -1


def cancel_timers():
    mine, _ = google_timers()
    for t in mine:
        call_app("DELETE", "/api/timers/" + t["id"])
    return len(mine)


def start_timer(seconds):
    if seconds < 1:
        raise AppError("belowMinimumTimerDuration")
    if seconds > MAX_TIMER_SEC:
        raise AppError("aboveMaximumTimerDuration")
    cancel_timers()  # one voice timer at a time
    call_app("POST", "/api/timers", {"in_seconds": seconds, "steps": ["off"], "name": GOOGLE_TIMER})
    return {"timerRemainingSec": seconds, "timerPaused": False}


def mode_states(pattern=None, remote_timer=None, presets=(), preset=None):
    cur = {"pattern": pattern if pattern in PATTERNS else "mode1",
           "remote_timer": remote_timer if remote_timer in REMOTE_TIMERS else "timer_clear"}
    if presets:
        ids = [preset_key(p["id"]) for p in presets]
        cur["preset"] = preset if preset in ids else _last_preset[0] if _last_preset[0] in ids else ids[0]
    return {"currentModeSettings": cur}


def apply(command, params):
    """Run one Google command. Returns the new states, or raises AppError."""
    name = command.rsplit(".", 1)[-1]
    if name == "OnOff":
        on = bool(params.get("on"))
        call_app("POST", "/api/press/" + ("on" if on else "off"))
        return {"on": on}
    if name == "BrightnessAbsolute":
        level = level_for(params.get("brightness"))
        call_app("POST", f"/api/press/level{level}")
        return {"brightness": LEVEL_PCT[level]}
    if name == "BrightnessRelative":
        amount = params.get("brightnessRelativePercent") or params.get("brightnessRelativeWeight") or 0
        presses = 1 if abs(amount) <= 30 else 2
        for _ in range(presses):
            call_app("POST", "/api/press/" + ("brighten" if amount > 0 else "dim"))
        return {}
    if name == "SetModes":
        chosen = {}
        for key, value in (params.get("updateModeSettings") or {}).items():
            if key == "pattern" and value in PATTERNS:
                call_app("POST", "/api/press/" + value)
                chosen["pattern"] = value
            elif key == "remote_timer" and value in REMOTE_TIMERS:
                call_app("POST", "/api/press/" + value)
                chosen["remote_timer"] = value
            elif key == "preset" and str(value).startswith("preset_"):
                presets = get_presets()
                if not any(preset_key(p["id"]) == value for p in presets):
                    raise AppError("hardError", "That preset no longer exists. Say: Hey Google, sync my devices")
                call_app("POST", f"/api/presets/{value[7:]}/run")
                chosen["preset"] = _last_preset[0] = value
            else:
                raise AppError("functionNotSupported")
        return mode_states(chosen.get("pattern"), chosen.get("remote_timer"), get_presets(), chosen.get("preset"))
    if name == "TimerStart":
        return start_timer(int(params.get("timerTimeSec", 0)))
    if name == "TimerCancel":
        if not cancel_timers():
            raise AppError("noTimerExists")
        return {"timerRemainingSec": -1}
    if name == "TimerAdjust":
        mine, now_ms = google_timers()
        if not mine:
            raise AppError("noTimerExists")
        return start_timer(remaining(mine, now_ms) + int(params.get("timerTimeSec", 0)))
    raise AppError("functionNotSupported")  # includes pause and resume


def apply_tile(n, command, params):
    """A pattern tile: On picks that pattern. Off turns the tree off."""
    if command.rsplit(".", 1)[-1] != "OnOff":
        raise AppError("functionNotSupported")
    if params.get("on"):
        call_app("POST", f"/api/press/mode{n}")
        return {"on": True}
    call_app("POST", "/api/press/off")
    return {"on": False}


def execute(payload):
    results = []
    for cmd in payload.get("commands", []):
        for dev in cmd.get("devices", []):
            dev_id = dev.get("id")
            n = tile_number(dev_id) if tiles_enabled() else None
            if dev_id == DEVICE_ID:
                run = apply
            elif n:
                run = lambda c, p, n=n: apply_tile(n, c, p)
            else:
                results.append({"ids": [dev_id], "status": "ERROR", "errorCode": "deviceNotFound"})
                continue
            states = {"online": True}
            try:
                for ex in cmd.get("execution", []):
                    states.update(run(ex.get("command", ""), ex.get("params") or {}))
                results.append({"ids": [dev_id], "status": "SUCCESS", "states": states})
            except AppError as e:
                if e.code == "deviceOffline":
                    results.append({"ids": [dev_id], "status": "OFFLINE", "states": {"online": False}})
                else:
                    results.append({"ids": [dev_id], "status": "ERROR", "errorCode": e.code, "debugString": e.message[:200]})
    return {"commands": results}


def query(payload):
    """Report the tree's state as the main app last knew it (what it sent, or heard from the real remote)."""
    out = {}
    try:
        st = call_app("GET", "/api/state")
    except AppError:
        st = None
    dev = (st or {}).get("device") or {}
    for d in payload.get("devices", []):
        i = d.get("id")
        n = tile_number(i) if tiles_enabled() else None
        if n is None and i != DEVICE_ID:
            out[i] = {"status": "ERROR", "errorCode": "deviceNotFound"}
        elif st is None:
            out[i] = {"online": False, "status": "OFFLINE"}
        elif n:
            out[i] = {"online": True, "status": "SUCCESS", "on": dev.get("on") is True and dev.get("mode") == f"mode{n}"}
        else:
            mine = [t for t in st.get("timers", []) if t.get("name") == GOOGLE_TIMER]
            out[i] = {"online": True, "status": "SUCCESS", "on": dev.get("on") is True,
                      "brightness": LEVEL_PCT.get(dev.get("level") or 4, 100),
                      "timerRemainingSec": remaining(mine, st.get("now_ms", int(time.time() * 1000))),
                      "timerPaused": False, **mode_states(dev.get("mode"), dev.get("timer"), st.get("presets", []))}
    return {"devices": out}


# ---------- Google's fulfillment endpoint ----------
@app.post("/fulfillment")
def fulfillment():
    body = request.get_json(silent=True) or {}
    rid = body.get("requestId", "")
    header = request.headers.get("Authorization", "")
    tok = header[7:] if header.lower().startswith("bearer ") else ""
    if not tok or not access_valid(tok):
        return jsonify(requestId=rid, payload={"errorCode": "authExpired"}), 401
    inputs = body.get("inputs") or [{}]
    intent = inputs[0].get("intent")
    payload = inputs[0].get("payload") or {}
    if intent == "action.devices.SYNC":
        out = sync()
    elif intent == "action.devices.QUERY":
        out = query(payload)
    elif intent == "action.devices.EXECUTE":
        out = execute(payload)
    elif intent == "action.devices.DISCONNECT":
        revoke_all()
        return jsonify({})
    else:
        return jsonify(requestId=rid, payload={"errorCode": "protocolError"}), 400
    return jsonify(requestId=rid, payload=out)


@app.get("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    if not CFG.get("client_id"):
        raise SystemExit("bridge_config.json not found. Run: python3 setup_bridge.py")
    # Only the tunnel on this Pi should talk to this port.
    app.run(host="127.0.0.1", port=PORT, threaded=True)

import hashlib, json, os, random, re, secrets, struct, subprocess, threading, time, urllib.request, uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from flask import Flask, jsonify, make_response, request, send_from_directory

import sun

BASE = Path(__file__).parent
CODES = BASE / "codes"
DATA = BASE / "data.json"
GAP = 0.3  # seconds between IR sends so the receiver doesn't drop codes


def detect_tx():
    """Find the /dev/lirc* device that can send. Numbering changes with overlay order."""
    for dev in sorted(Path("/dev").glob("lirc*")):
        try:
            r = subprocess.run(["ir-ctl", "-d", str(dev), "-f"], capture_output=True, text=True, timeout=5)
        except Exception:
            continue
        if "can send raw IR" in (r.stdout + r.stderr):
            return str(dev)
    return "/dev/lirc0"


def detect_rx():
    """Find the /dev/lirc* device that can receive (None if there isn't one)."""
    for dev in sorted(Path("/dev").glob("lirc*")):
        try:
            r = subprocess.run(["ir-ctl", "-d", str(dev), "-f"], capture_output=True, text=True, timeout=5)
        except Exception:
            continue
        if "can receive raw IR" in (r.stdout + r.stderr):
            return str(dev)
    return None


# Set IR_TX_DEVICE to override auto-detection.
TX = os.environ.get("IR_TX_DEVICE") or detect_tx()
print(f"Using IR transmitter: {TX}", flush=True)
RX = os.environ.get("IR_RX_DEVICE") or detect_rx()  # used only to log the real remote's button presses
print(f"Using IR receiver: {RX}" if RX else "No IR receiver found (remote logging is unavailable)", flush=True)

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LEVELS = {f"level{n}": n for n in range(1, 5)}
BASIC = (["on", "off", "dim", "brighten", "timer6", "timer8", "timer6639", "timer_clear"]
         + [f"mode{i}" for i in range(1, 12)])
VALID = set(BASIC) | set(LEVELS)

app = Flask(__name__, static_folder="static", static_url_path="/static")
ir_lock = threading.Lock()    # one IR send at a time
data_lock = threading.Lock()  # guards data.json


def load():
    try:
        d = json.loads(DATA.read_text())
    except Exception:
        d = {}
    d.setdefault("hidden", [])
    d.setdefault("schedules", [])
    d.setdefault("timers", [])
    d.setdefault("settings", {})  # location for sun-based schedules
    d.setdefault("plans", {})     # today's chosen run time for sun-based and random schedules
    d.setdefault("skips", {})     # schedule id -> the date (YYYY-MM-DD) of the one run to skip
    d.setdefault("presets", [])   # saved step combinations shown as buttons
    d.setdefault("security", {})  # the PIN (stored as a hash)
    d.setdefault("sessions", {})  # signed-in phones (stored as hashes)
    d.setdefault("power", [])     # scheduled shutdowns and restarts of the Pi
    return d


def save(d):
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(DATA)


def expand(step):
    """level N = dimmer x4, then brighter x(N-1); everything else is one code."""
    if step in LEVELS:
        return ["dim"] * 4 + ["brighten"] * (LEVELS[step] - 1)
    return [step]


MODE_NAMES = {1: "Color cycle", 2: "Multicolor", 3: "Warm white", 4: "Warm + color", 5: "Color + warm", 6: "Slo-glo",
              7: "Breathing", 8: "Color flash", 9: "Warm flash", 10: "Cycle flash", 11: "In Wave"}
FIXED_LABELS = {"on": "On", "off": "Off", "dim": "Dimmer", "brighten": "Brighter", "timer6": "6h timer",
                "timer8": "8h timer", "timer6639": "6/6/3/9 timer", "timer_clear": "Clear timer"}


def label(step):
    if step in FIXED_LABELS:
        return FIXED_LABELS[step]
    if step in LEVELS:
        return f"Brightness {LEVELS[step]}"
    if step.startswith("mode") and step[4:].isdigit() and int(step[4:]) in MODE_NAMES:
        return f"Mode {int(step[4:])}: {MODE_NAMES[int(step[4:])]}"
    return step


# ---------- wait steps ("wait:30" means pause 30 seconds) ----------
WAIT_RE = re.compile(r"wait:(\d{1,3})")
MAX_WAIT = 600          # one wait: up to 10 minutes
MAX_TOTAL_WAIT = 3600   # all the waits in one list: up to an hour (use a timer for longer)


def wait_seconds(step):
    """Seconds for a valid wait step, otherwise None."""
    m = WAIT_RE.fullmatch(step) if isinstance(step, str) else None
    return int(m[1]) if m and 1 <= int(m[1]) <= MAX_WAIT else None


def clean_steps(raw):
    """Keep the valid steps. Returns (steps, None) or (None, error message)."""
    steps = [x for x in (raw or []) if isinstance(x, str) and (x in VALID or wait_seconds(x) is not None)]
    if not any(x in VALID for x in steps):
        return None, "Add at least one step"
    if sum(wait_seconds(x) or 0 for x in steps) > MAX_TOTAL_WAIT:
        return None, "The waits in one list can add up to at most 1 hour. Use a timer for longer."
    return steps, None


# ---------- activity log (one JSON line per event, newest kept) ----------
LOG_FILE = BASE / "activity.jsonl"
LOG_KEEP = 500
log_lock = threading.Lock()
_log_lines = None


def log_event(source, text, ok=True, detail=""):
    """source: app, preset, schedule, timer, google, remote or system."""
    global _log_lines
    entry = {"t": int(time.time() * 1000), "source": source, "text": text, "ok": ok}
    if detail:
        entry["detail"] = str(detail)[:120]
    try:
        with log_lock:
            if _log_lines is None:
                _log_lines = sum(1 for _ in LOG_FILE.open()) if LOG_FILE.exists() else 0
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(entry) + "\n")
            _log_lines += 1
            if _log_lines > LOG_KEEP + 100:  # trim in batches so the SD card isn't rewritten every time
                keep = LOG_FILE.read_text().splitlines()[-LOG_KEEP:]
                LOG_FILE.write_text("\n".join(keep) + "\n")
                _log_lines = len(keep)
    except OSError as e:
        print(f"Could not write the activity log: {e}", flush=True)


def read_log(limit=100):
    with log_lock:
        try:
            lines = LOG_FILE.read_text().splitlines()[-limit:]
        except OSError:
            return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def clear_log():
    global _log_lines
    with log_lock:
        LOG_FILE.write_text("")
        _log_lines = 0


# ---------- the tree's last known state ----------
# The tree reports nothing back, so this is what we last sent it or heard the real remote send.
DEVICE_FILE = BASE / "device.json"
device_lock = threading.Lock()
HW_TIMER_HOURS = {"timer6": 6, "timer8": 8}  # on for this long, then the tree switches itself off
# 6639: the tree is on 6 hours, off 6, on 3, off 9, then starts over until the timer is cleared
PARTS_6639 = [(6, True), (6, False), (3, True), (9, False)]
CYCLE_MS = sum(h for h, _ in PARTS_6639) * 3600 * 1000
device = {"on": None, "mode": None, "level": None, "timer": None, "timer_off_ms": None, "as_of": None, "source": None}


def load_device():
    try:
        device.update(json.loads(DEVICE_FILE.read_text()))
    except (OSError, ValueError):
        pass


def save_device():
    try:
        tmp = DEVICE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(device))
        tmp.replace(DEVICE_FILE)
    except OSError as e:
        print(f"Could not save the tree's state: {e}", flush=True)


HISTORY_KEEP = 20
BURST_MS = 10_000   # settings changes this close together count as one (a preset, or a few taps of dimmer)
_recalling = 0      # while Last state is running, its own button presses are not added to the history


def _entry(settings, t):
    return {"mode": settings[0], "level": settings[1], "t": t}


def _record(before, now):
    """Remember mode and brightness changes so that Last state can go back. On and Off don't count."""
    after = (device.get("mode"), device.get("level"))
    if after == before or _recalling:
        return
    h = device.setdefault("history", [])
    if not h:
        if before != (None, None):
            h.append(_entry(before, 0))
        h.append(_entry(after, now))
    elif now - h[-1]["t"] < BURST_MS:  # still adjusting: keep the state from before this burst as the 'last' one
        h[-1] = _entry(after, now)
        if len(h) > 1 and (h[-2]["mode"], h[-2]["level"]) == after:
            h.pop()  # changed it and changed it right back
    else:
        h.append(_entry(after, now))
    del h[:-HISTORY_KEEP]


def note_step(step, source):
    """Update the last known state after a button was sent (or heard from the real remote)."""
    now = int(time.time() * 1000)
    with device_lock:
        before = (device.get("mode"), device.get("level"))
        lv = device.get("level")
        if step == "on":
            device["on"] = True
        elif step == "off":
            device["on"] = False
            device["timer"], device["timer_off_ms"] = None, None  # Off cancels the tree's own timer too
            device.pop("timer_start_ms", None)
        elif device.get("on") is False:
            return  # while the tree is off it ignores every button except On
        elif step.startswith("mode"):
            device["mode"] = step
        elif step in LEVELS:
            device["level"] = LEVELS[step]
        elif step == "dim":
            device["level"] = max(1, lv - 1) if lv else None
        elif step == "brighten":
            device["level"] = min(4, lv + 1) if lv else None
        elif step in HW_TIMER_HOURS:
            device["timer"] = step
            device["timer_off_ms"] = now + HW_TIMER_HOURS[step] * 3600 * 1000
            device.pop("timer_start_ms", None)
        elif step == "timer6639":
            device["timer"] = step
            device["timer_off_ms"] = None
            device["timer_start_ms"] = now
            device["part_seen"] = 0
        elif step == "timer_clear":
            device["timer"], device["timer_off_ms"] = None, None
            device.pop("timer_start_ms", None)
        else:
            return
        _record(before, now)
        device["as_of"], device["source"] = now, source
        device.pop("note", None)
        save_device()


def part_6639(start, now):
    """Which part of the 6-6-3-9 cycle we are in: (number 1-4, hours, lights on, when it ends, parts since the start)."""
    elapsed = max(0, now - start)
    cycles, pos = divmod(elapsed, CYCLE_MS)
    t = 0
    for i, (hours, lit) in enumerate(PARTS_6639):
        t += hours * 3600 * 1000
        if pos < t:
            return i + 1, hours, lit, start + cycles * CYCLE_MS + t, cycles * len(PARTS_6639) + i


def current_device():
    with device_lock:
        part = None
        if device.get("timer") == "timer6639" and device.get("timer_start_ms"):
            part = part_6639(device["timer_start_ms"], int(time.time() * 1000))
            if part[4] != device.get("part_seen", 0):  # moved on to another part: the tree switched itself on or off
                device["part_seen"] = part[4]
                device.update(on=part[2], as_of=part[3] - part[1] * 3600 * 1000, source="tree timer",
                              note="The tree's own timer switched it " + ("on." if part[2] else "off."))
                save_device()
        off_at = device.get("timer_off_ms")
        if off_at and time.time() * 1000 >= off_at:
            # the tree's own timer has run out: the timer is over, and the tree should have switched itself off
            device["timer"], device["timer_off_ms"] = None, None
            if device.get("on") is not False:
                device.update(on=False, as_of=int(off_at), source="tree timer", note="The tree's own timer ended.")
            save_device()
        d = {k: device.get(k) for k in ("on", "mode", "level", "timer", "as_of", "source")}
        d["timer_end"] = part[3] if part else device.get("timer_off_ms")
        if part:
            d["timer_part"] = {"n": part[0], "of": len(PARTS_6639), "hours": part[1], "on": part[2]}
        if device.get("note"):
            d["note"] = device["note"]
        h = device.get("history") or []
        d["back"] = {"mode": h[-2]["mode"], "level": h[-2]["level"]} if len(h) >= 2 else None
    return d


load_device()


# ---------- push notifications (ntfy) ----------
# Everything is off until the owner turns it on: a master switch, a topic, and one switch per event.
NOTIFY_EVENTS = {  # key: (what it is, minimum seconds between two of them)
    "send_failed": ("A send to the tree failed", 900),
    "remote_away": ("The real remote is used while vacation mode is on", 300),
    "pi_restarted": ("The Pi restarted (a power cut or reboot)", 0),
    "pi_hot": ("The Pi is running hot (75 \u00b0C or more)", 3600),
}
NOTIFY_DEFAULT_SERVER = "https://ntfy.sh"
_notify_last = {}


def notify_public(n):
    """The notify settings as the page may see them (never the access token)."""
    n = n or {}
    return {"enabled": bool(n.get("enabled")), "server": n.get("server") or NOTIFY_DEFAULT_SERVER,
            "topic": n.get("topic") or "", "has_token": bool(n.get("token")),
            "events": {k: bool((n.get("events") or {}).get(k)) for k in NOTIFY_EVENTS}}


def public_settings(settings):
    out = dict(settings)
    out["notify"] = notify_public(settings.get("notify"))
    return out


def _notify_post(n, title, message, priority=3, tags=""):
    """Send one message. Returns None on success, or a short error text."""
    url = f"{(n.get('server') or NOTIFY_DEFAULT_SERVER).rstrip('/')}/{n.get('topic', '')}"
    headers = {"Title": title, "Priority": str(priority)}
    if tags:
        headers["Tags"] = tags
    if n.get("token"):
        headers["Authorization"] = f"Bearer {n['token']}"
    try:
        req = urllib.request.Request(url, data=message.encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return None if 200 <= r.status < 300 else f"HTTP {r.status}"
    except Exception as e:
        return str(getattr(e, "reason", None) or e)[:100]


def notify(event, title, message, priority=3, tags=""):
    """Tell the owner's phone, if they turned this event on. Never raises and never blocks."""
    try:
        n = load()["settings"].get("notify") or {}
        if not (n.get("enabled") and n.get("topic") and (n.get("events") or {}).get(event)):
            return
        now = time.monotonic()
        last = _notify_last.get(event)
        if last is not None and now - last < NOTIFY_EVENTS[event][1]:
            return
        _notify_last[event] = now

        def work():
            err = _notify_post(n, title, message, priority, tags)
            if err:
                log_event("system", "Notification failed", ok=False, detail=err)
        threading.Thread(target=work, daemon=True, name="notify").start()
    except Exception as e:
        print(f"notify failed: {e}", flush=True)


def announce_boot():
    """After a power cut the Wi-Fi comes back a bit later than the app, so keep trying for a few minutes."""
    planned = planned_boot()
    if planned:
        if planned.get("tree_on"):
            tree_on_after_boot()
        return  # the owner scheduled that shutdown or restart, so it isn't news
    try:
        if float(Path("/proc/uptime").read_text().split()[0]) > 300:
            return  # only the app was restarted (an update), not the Pi
    except (OSError, ValueError):
        return
    for _ in range(10):
        n = load()["settings"].get("notify") or {}
        if not (n.get("enabled") and n.get("topic") and (n.get("events") or {}).get("pi_restarted")):
            return
        if not _notify_post(n, "Tree lights: Pi restarted",
                            "The Pi has just started up again, probably after a power cut. Schedules and timers are running again.",
                            3, "electric_plug"):
            return
        time.sleep(30)


def watch_loop():
    """Once a minute: tell the owner if the Pi is running hot."""
    while True:
        time.sleep(60)
        try:
            t = cpu_temp()
            if t is not None and t >= 75:
                notify("pi_hot", "Tree lights: Pi is hot", f"The Pi is at {t} \u00b0C. It slows itself down around 80 \u00b0C. Check that it has some air.",
                       4, "thermometer")
        except Exception as e:
            print(f"watch loop: {e}", flush=True)


# ---------- sending ----------
tx_until = 0.0  # the remote listener ignores what it hears until then (it would hear our own LEDs)


def err_text(e):
    return (getattr(e, "stderr", b"") or b"").decode(errors="replace").strip() or str(e)[:100]


def _send_now(steps, source, detail):
    global tx_until
    with ir_lock:
        try:
            for step in steps:
                try:
                    for code in expand(step):
                        subprocess.run(
                            ["ir-ctl", "-d", TX, "--carrier", "38000", "--send", str(CODES / f"{code}.txt")],
                            check=True, capture_output=True)
                        tx_until = time.monotonic() + 0.35
                        time.sleep(GAP)
                except Exception as e:
                    log_event(source, label(step), ok=False, detail=err_text(e))
                    notify("send_failed", "Tree lights: send failed",
                           f"{label(step)} ({source}) could not be sent: {err_text(e)}", 4, "warning")
                    raise
                log_event(source, label(step), detail=detail)
                note_step(step, source)
        finally:
            tx_until = time.monotonic() + 0.35


def send(steps, source="app", detail=""):
    """Send a list of steps. A wait step pauses without holding the IR lock, so other buttons still work."""
    batch = []
    for step in steps:
        secs = wait_seconds(step)
        if secs is None:
            batch.append(step)
            continue
        if batch:
            _send_now(batch, source, detail)
            batch = []
        time.sleep(secs)
    if batch:
        _send_now(batch, source, detail)


def safe_send(steps, source, detail=""):
    """For background jobs: never raises (send has already logged the failure)."""
    try:
        send(steps, source, detail)
    except Exception as e:
        print(f"{source} {detail!r} failed: {e}", flush=True)


def run(steps, source="app", detail=""):
    if any(wait_seconds(x) is not None for x in steps):  # may take minutes: answer now, finish in the background
        threading.Thread(target=safe_send, args=(steps, source, detail), daemon=True, name="steps-with-waits").start()
        return jsonify(ok=True, running=True)
    try:
        send(steps, source, detail)
        return jsonify(ok=True, device=current_device())
    except subprocess.CalledProcessError as e:
        return jsonify(error=(e.stderr or b"").decode().strip() or "ir-ctl failed"), 500
    except FileNotFoundError:
        return jsonify(error="ir-ctl not found (install v4l-utils)"), 500


# ---------- schedules ----------
sched = BackgroundScheduler()


TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def location():
    st = load()["settings"]
    return (st["lat"], st["lon"]) if "lat" in st and "lon" in st else None


def valid_spec(sp):
    """A moment of the day: a clock time, or a sun event with an offset in minutes (negative = before)."""
    if not isinstance(sp, dict):
        return None
    if sp.get("type") == "clock":
        t = str(sp.get("time", ""))
        return {"type": "clock", "time": t} if TIME_RE.fullmatch(t) else None
    if sp.get("type") == "sun" and sp.get("event") in sun.EVENTS:
        try:
            off = int(sp.get("offset", 0))
        except (TypeError, ValueError):
            return None
        return {"type": "sun", "event": sp["event"], "offset": off} if abs(off) <= 720 else None
    return None


def spec_of(s):
    return s.get("when") or {"type": "clock", "time": s["time"]}  # older schedules only have "time"


def resolve(spec, day):
    """What a spec means on a local date, or None (no location set, or no sunset at the Arctic in June)."""
    if spec["type"] == "clock":
        h, m = map(int, spec["time"].split(":"))
        return datetime(day.year, day.month, day.day, h, m).astimezone()
    loc = location()
    if not loc:
        return None
    t = sun.event_time(spec["event"], day, *loc)
    return t + timedelta(minutes=spec.get("offset", 0)) if t else None


def valid_season(sn):
    """A yearly date range like Dec 1 to Jan 6, as {"from": "12-01", "to": "01-06"}."""
    if not isinstance(sn, dict):
        return None
    out = {}
    for k in ("from", "to"):
        v = str(sn.get(k, ""))
        m = re.fullmatch(r"(\d\d)-(\d\d)", v)
        if not m:
            return None
        try:
            date(2000, int(m[1]), int(m[2]))  # 2000 was a leap year, so Feb 29 is allowed
        except ValueError:
            return None
        out[k] = v
    return out


def in_season(s, day):
    sn = s.get("season")
    if not sn:
        return True
    cur = (day.month, day.day)
    a = tuple(map(int, sn["from"].split("-")))
    b = tuple(map(int, sn["to"].split("-")))
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)  # a range like Dec 1 to Jan 6 wraps the new year


def is_dynamic(s):
    """True when the run time has to be worked out each day (sun-based, or a random time in a window)."""
    return bool(s.get("until")) or spec_of(s)["type"] == "sun"


def plan_job_id(sid):
    return "plan-" + sid


def pick_run(s, day, now):
    if DAYS[day.weekday()] not in s["days"] or not in_season(s, day):
        return None
    a = resolve(spec_of(s), day)
    if a is None or not s.get("until"):
        return a
    b = resolve(s["until"], day)
    if b is None:
        return None
    if b <= a:
        b += timedelta(days=1)  # a window that runs past midnight
    lo = max(a, now + timedelta(seconds=5))  # if the window has already started, pick from what is left
    if lo >= b:
        return None
    return (lo + timedelta(seconds=random.uniform(0, (b - lo).total_seconds()))).replace(microsecond=0)


def plan_one(s):
    """Work out today's run time for one sun-based or random schedule, and set it up."""
    now = datetime.now().astimezone()
    day = now.date()
    with data_lock:
        d = load()
        plan = d["plans"].get(s["id"])
        if not plan or plan["date"] != day.isoformat():  # keep today's choice across restarts
            run = pick_run(s, day, now)
            plan = {"date": day.isoformat(), "run_at": run.isoformat(timespec="seconds") if run else None}
            d["plans"][s["id"]] = plan
            save(d)
    if plan["run_at"]:
        t = datetime.fromisoformat(plan["run_at"])
        if t > now - timedelta(minutes=15):
            sched.add_job(run_planned, DateTrigger(run_date=t), args=[s["id"]], id=plan_job_id(s["id"]),
                          replace_existing=True, misfire_grace_time=900)


def vacation_state(d=None):
    """(active, until) for vacation mode. It ends by itself on the return date."""
    v = (d or load())["settings"].get("vacation") or {}
    if not v.get("on"):
        return False, None
    until = v.get("until")
    if until and datetime.now().astimezone().date().isoformat() >= until:
        return False, None
    return True, until


def held_back(s):
    """True (and logged) if this run should not happen: vacation mode, or the user chose to skip it."""
    today = datetime.now().astimezone().date().isoformat()
    if vacation_state()[0]:
        log_event("schedule", f'{s["name"]} skipped', detail="Vacation mode")
        return True
    with data_lock:
        d = load()
        skip = d["skips"].get(s["id"])
        if skip is None:
            return False
        if skip < today:
            d["skips"].pop(s["id"], None)  # an old skip that never applied
            save(d)
            return False
        if skip > today:
            return False
        d["skips"].pop(s["id"], None)
        save(d)
    log_event("schedule", f'{s["name"]} skipped', detail="You skipped this run")
    return True


# ---------- vacation: pretend someone is home ----------
SIM_DEFAULT = {"on": True, "from": {"type": "sun", "event": "sunset", "offset": 0},
               "to": {"type": "clock", "time": "22:30"}, "modes": [1, 2, 3, 4, 5, 6]}
SIM_FALLBACK_START = {"type": "clock", "time": "17:30"}  # when the start is "sunset" but no location is set
SIM_STALE = timedelta(minutes=10)  # an event this late (the Pi was off) is dropped rather than run


def sim_config(d=None):
    v = ((d or load())["settings"].get("vacation") or {}).get("sim") or {}
    cfg = dict(SIM_DEFAULT)
    cfg.update({k: v[k] for k in ("on", "from", "to", "modes") if k in v})
    return cfg


def make_sim_events(cfg, day, now):
    """One evening of someone being home: lights on, a few mode changes, maybe stepping out, lights off."""
    a = resolve(cfg["from"], day) or resolve(SIM_FALLBACK_START, day)
    b = resolve(cfg["to"], day)
    if a is None or b is None:
        return []
    if b <= a:
        b += timedelta(days=1)  # an end after midnight
    if b <= now:
        return []
    start = a + timedelta(minutes=random.uniform(0, 20))
    if start < now:  # vacation began part-way through the window
        start = now + timedelta(seconds=random.uniform(30, 300))
    end = b - timedelta(minutes=random.uniform(0, 25))
    if end - start < timedelta(minutes=20):
        return []
    modes = [f"mode{n}" for n in cfg["modes"]]
    last = [None]

    def pick():
        m = random.choice([x for x in modes if x != last[0]] or modes) if modes else None
        last[0] = m
        return m

    def turn_on():
        m = pick()
        return ["on", m] if m else ["on"]

    ev = [(start, turn_on())]
    t = start
    while True:
        t += timedelta(minutes=random.uniform(15, 50))
        if t > end - timedelta(minutes=10):
            break
        if random.random() < 0.25:  # step out for a bit
            back = t + timedelta(minutes=random.uniform(8, 25))
            if back > end - timedelta(minutes=10):
                break
            ev += [(t, ["off"]), (back, turn_on())]
            t = back
        elif modes:
            ev.append((t, [pick()]))
    ev.append((end, ["off"]))
    return [{"t": x.isoformat(timespec="seconds"), "steps": st, "done": False} for x, st in ev]


def ensure_sim_plan():
    """Today's pretend-someone-is-home plan. Kept across restarts; leftovers past midnight are kept too."""
    now = datetime.now().astimezone()
    today = now.date().isoformat()
    with data_lock:
        d = load()
        plan = d.get("sim")
        if plan and plan.get("date") == today:
            return
        cfg = sim_config(d)
        keep = [e for e in (plan or {}).get("events", []) if not e["done"] and datetime.fromisoformat(e["t"]) > now]
        d["sim"] = {"date": today, "events": sorted(keep + make_sim_events(cfg, now.date(), now), key=lambda e: e["t"])}
        save(d)


def sim_tick():
    if not vacation_state()[0] or not sim_config()["on"]:
        return
    ensure_sim_plan()
    now = datetime.now().astimezone()
    due = []
    with data_lock:
        d = load()
        for e in (d.get("sim") or {}).get("events", []):
            t = datetime.fromisoformat(e["t"])
            if not e["done"] and t <= now:
                e["done"] = True
                if now - t <= SIM_STALE:
                    due.append(e)
        if due or any(e["done"] for e in (d.get("sim") or {}).get("events", [])):
            save(d)
    for e in due:
        safe_send(e["steps"], "vacation", "Pretending someone is home")


def sim_loop():
    while True:
        try:
            sim_tick()
        except Exception as e:
            print(f"vacation simulation failed: {e}", flush=True)
        time.sleep(20)


def run_planned(sid):
    s = next((x for x in load()["schedules"] if x["id"] == sid and x.get("enabled", True)), None)
    if s and not held_back(s):
        safe_send(s["steps"], "schedule", s["name"])


def run_scheduled(sid):
    """Fixed clock-time schedules: runs from cron, unless today is outside the schedule's season."""
    s = next((x for x in load()["schedules"] if x["id"] == sid and x.get("enabled", True)), None)
    if s and in_season(s, datetime.now().astimezone().date()) and not held_back(s):
        safe_send(s["steps"], "schedule", s["name"])


def plan_all():
    for s in load()["schedules"]:
        if s.get("enabled", True) and is_dynamic(s):
            plan_one(s)


def drop_plan(sid):
    with data_lock:
        d = load()
        if d["plans"].pop(sid, None) is not None:
            save(d)


def register(s, keep_plan=False):
    for jid in (s["id"], plan_job_id(s["id"])):
        if sched.get_job(jid):
            sched.remove_job(jid)
    if not keep_plan:
        drop_plan(s["id"])  # a new or edited schedule gets a fresh choice
    if not s.get("enabled", True):
        return
    if is_dynamic(s):
        plan_one(s)
        return
    h, m = map(int, spec_of(s)["time"].split(":"))
    sched.add_job(run_scheduled, CronTrigger(day_of_week=",".join(s["days"]), hour=h, minute=m),
                  args=[s["id"]], id=s["id"], misfire_grace_time=900, coalesce=True)


def clean(b):
    """Returns (schedule, None) or (None, error message)."""
    if not isinstance(b, dict):
        return None, "Invalid request"
    steps, err = clean_steps(b.get("steps"))
    if err:
        return None, err
    when = valid_spec(b.get("when")) if b.get("when") else valid_spec({"type": "clock", "time": b.get("time", "")})
    if not when:
        return None, "That time isn't valid"
    until = None
    if b.get("until"):
        until = valid_spec(b["until"])
        if not until:
            return None, "The end time isn't valid"
        if until == when:
            return None, "The two times can't be the same"
    if (when["type"] == "sun" or (until and until["type"] == "sun")) and not location():
        return None, "Set your location first (More tab, Location)"
    out = {"name": str(b.get("name") or "Schedule")[:60], "when": when,
           "days": [d for d in DAYS if d in b.get("days", [])] or DAYS,
           "steps": steps, "enabled": bool(b.get("enabled", True))}
    if b.get("season"):
        season = valid_season(b["season"])
        if not season:
            return None, "The season dates aren't valid"
        out["season"] = season
    if until:
        out["until"] = until
    if when["type"] == "clock":
        out["time"] = when["time"]
    return out, None


def _next_run(s, skip=None):
    """The next run of a schedule as {'at_ms' | 'start_ms','end_ms', 'date'}; a run on the day `skip` is passed over."""
    now = datetime.now().astimezone()
    today = now.date()
    spec = spec_of(s)
    plan = load()["plans"].get(s["id"]) if s.get("until") else None
    if plan and plan["date"] == today.isoformat() and plan.get("run_at") and today.isoformat() != skip:
        t = datetime.fromisoformat(plan["run_at"])
        if t > now:
            return {"at_ms": int(t.timestamp() * 1000), "chosen": True, "date": today.isoformat()}
    for i in range(400):
        day = today + timedelta(days=i)
        if DAYS[day.weekday()] not in s["days"] or not in_season(s, day) or day.isoformat() == skip:
            continue
        if i == 0 and plan and plan["date"] == today.isoformat():
            continue  # today's random time is already decided and gone
        a = resolve(spec, day)
        if a is None:
            continue
        if not s.get("until"):
            if a > now:
                return {"at_ms": int(a.timestamp() * 1000), "date": day.isoformat()}
            continue
        b = resolve(s["until"], day)
        if b is None:
            continue
        if b <= a:
            b += timedelta(days=1)
        if b > now:
            return {"start_ms": int(a.timestamp() * 1000), "end_ms": int(b.timestamp() * 1000), "date": day.isoformat()}
    return None


def next_info(s):
    """When a schedule will next run, for the page. If the next run is being skipped, 'skipping' says which one. Never raises."""
    try:
        if not s.get("enabled", True):
            return None
        first = _next_run(s)
        skip = load()["skips"].get(s["id"])
        if skip and first and first["date"] == skip:
            after = _next_run(s, skip) or {}
            after["skipping"] = first
            return after
        return first
    except Exception as e:
        print(f"next_info failed: {e}", flush=True)
    return None


# ---------- timers (one-time, by duration or by date and time) ----------
MAX_TIMERS = 20
MAX_AHEAD = timedelta(days=366)
LATE_GRACE = timedelta(minutes=15)  # a timer missed by a reboot still runs if it is this late or less


def timer_job_id(tid):
    return "timer-" + tid


def register_timer(t):
    sched.add_job(run_timer, DateTrigger(run_date=datetime.fromisoformat(t["run_at"])), args=[t["id"]],
                  id=timer_job_id(t["id"]), replace_existing=True, misfire_grace_time=int(LATE_GRACE.total_seconds()))


def run_timer(tid):
    with data_lock:
        d = load()
        t = next((x for x in d["timers"] if x["id"] == tid), None)
        d["timers"] = [x for x in d["timers"] if x["id"] != tid]
        save(d)
    if not t:
        return
    if vacation_state()[0]:
        log_event("timer", "Timer skipped", detail="Vacation mode")
        return
    safe_send(t["steps"], "timer", t.get("name", ""))  # the timer is already removed, so it can't repeat


def restore_timers():
    """Re-arm saved timers at startup. Drop any that are more than LATE_GRACE overdue."""
    now = datetime.now().astimezone()
    with data_lock:
        d = load()
        d["timers"] = [t for t in d["timers"] if datetime.fromisoformat(t["run_at"]) + LATE_GRACE >= now]
        save(d)
    for t in d["timers"]:
        register_timer(t)


def with_ms(t):
    return dict(t, run_at_ms=int(datetime.fromisoformat(t["run_at"]).timestamp() * 1000))


# ---------- logging the real remote (the Pi's receiver only listens; it never acts on what it hears) ----------
LIRC_SPACE, LIRC_PULSE, LIRC_TIMEOUT, LIRC_OVERFLOW = 0x00000000, 0x01000000, 0x03000000, 0x04000000
FRAME_GAP = 15000        # a space this long (microseconds) ends one remote message
REPEAT_WINDOW = 0.3      # seconds: holding a button, or a repeat of the same code, counts once
remote_status = {"state": "unavailable", "why": "No IR receiver found" if not RX else ""}
_last_heard = {"name": None, "t": 0.0}


def read_code(path):
    try:
        nums = [abs(int(x)) for x in re.findall(r"[+-]?\d+", path.read_text())]
    except OSError:
        return []
    while nums and nums[-1] >= FRAME_GAP:  # recordings can end with the long gap
        nums.pop()
    return nums


def match_frame(frame):
    """Which recorded button does a heard message match? Returns its name, or None."""
    heard = list(frame)
    while heard and heard[-1] >= FRAME_GAP:
        heard.pop()
    if len(heard) < 10:  # noise, or the short 'repeat' message sent while a button is held
        return None
    best, best_err = None, None
    for name in sorted(VALID - set(LEVELS)):
        code = read_code(CODES / f"{name}.txt")
        if not code or abs(len(code) - len(heard)) > 2:
            continue
        err, ok = 0.0, True
        n = min(len(code), len(heard))
        for x, y in zip(heard[:n], code[:n]):
            if abs(x - y) > max(250, 0.3 * y):
                ok = False
                break
            err += abs(x - y) / max(y, 1)
        if ok and (best_err is None or err / n < best_err):
            best, best_err = name, err / n
    return best


def handle_frame(frame):
    if not load()["settings"].get("log_remote", True):
        return
    now = time.monotonic()
    if ir_lock.locked() or now < tx_until:  # that was our own LEDs
        return
    name = match_frame(frame)
    if not name:
        return
    repeat = name == _last_heard["name"] and now - _last_heard["t"] < REPEAT_WINDOW
    _last_heard.update(name=name, t=now)
    if not repeat:
        log_event("remote", label(name))
        note_step(name, "remote")
        if vacation_state()[0]:
            notify("remote_away", "Tree lights: remote used",
                   f"{label(name)} was pressed on the real remote while vacation mode is on.", 4, "eyes")


def listen_remote(fd=None):
    """Read raw IR from the receiver. Runs in the background and only ever logs."""
    try:
        if fd is None:
            fd = os.open(RX, os.O_RDONLY)
        remote_status.update(state="running", why="")
        frame = []
        while True:
            data = os.read(fd, 256)
            if not data:
                break
            for (v,) in struct.iter_unpack("=I", data[: len(data) // 4 * 4]):
                kind, dur = v & 0xFF000000, v & 0x00FFFFFF
                if kind == LIRC_PULSE:
                    frame.append(dur)
                elif kind == LIRC_SPACE:
                    if dur >= FRAME_GAP:
                        handle_frame(frame)
                        frame = []
                    elif frame:
                        frame.append(dur)
                elif kind == LIRC_TIMEOUT:
                    handle_frame(frame)
                    frame = []
                elif kind == LIRC_OVERFLOW:
                    frame = []
    except Exception as e:
        remote_status.update(state="unavailable", why=str(e)[:100])
        print(f"Remote listener stopped: {e}", flush=True)


# ---------- PIN (optional) ----------
PIN_ROUNDS = 100_000
SESSION_COOKIE = "treelights_session"
SESSION_SECONDS = 90 * 86400
FAIL_LIMIT, FAIL_WINDOW = 5, 600
auth_lock = threading.Lock()
auth_fails = []


def sha(x):
    return hashlib.sha256(x.encode()).hexdigest()


def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, PIN_ROUNDS)


def pin_is_set():
    return bool(load()["security"].get("hash"))


def from_this_pi():
    """The Google bridge calls from this Pi and is trusted. Anything that arrived through a proxy is not."""
    return request.remote_addr in ("127.0.0.1", "::1") and "X-Forwarded-For" not in request.headers


def session_ok():
    tok = request.cookies.get(SESSION_COOKIE)
    return bool(tok) and load()["sessions"].get(sha(tok), 0) > time.time()


def wait_minutes():
    """0 if sign-in attempts are allowed, otherwise how many minutes to wait."""
    now = time.time()
    with auth_lock:
        auth_fails[:] = [t for t in auth_fails if now - t < FAIL_WINDOW]
        return 0 if len(auth_fails) < FAIL_LIMIT else int((auth_fails[0] + FAIL_WINDOW - now) // 60) + 1


def pin_matches(pin):
    sec = load()["security"]
    ok = bool(sec) and hmac_equal(hash_pin(pin, bytes.fromhex(sec["salt"])).hex(), sec["hash"])
    if not ok:
        with auth_lock:
            auth_fails.append(time.time())
    return ok


def hmac_equal(a, b):
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())


def start_session(resp):
    tok = secrets.token_urlsafe(32)
    with data_lock:
        d = load()
        now = time.time()
        d["sessions"] = {k: v for k, v in d["sessions"].items() if v > now}
        d["sessions"][sha(tok)] = now + SESSION_SECONDS
        save(d)
    resp.set_cookie(SESSION_COOKIE, tok, max_age=SESSION_SECONDS, httponly=True, samesite="Lax")
    return resp


# ---------- routes ----------
@app.before_request
def require_pin():
    p = request.path
    if not p.startswith("/api/") or p in ("/api/auth/status", "/api/auth/login"):
        return None
    if not pin_is_set() or from_this_pi() or session_ok():
        return None
    return jsonify(error="PIN required", pin_required=True), 401


@app.after_request
def revalidate_pages(resp):
    """Make phones re-check the page and icons each time, so updates show up right away."""
    if request.path in ("/", "/manifest.json") or request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/manifest.json")
def manifest():
    return jsonify(name="Tree lights", short_name="Lights", start_url="/", display="standalone",
                   background_color="#0d1b17", theme_color="#0d1b17",
                   icons=[{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                          {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                          {"src": "/static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}])


@app.get("/api/state")
def state():
    d = load()
    d["timers"] = sorted((with_ms(t) for t in d["timers"]), key=lambda t: t["run_at_ms"])
    d["schedules"] = [dict(x, next=next_info(x)) for x in d["schedules"]]
    loc = location()
    if loc:
        today = sun.events_for(datetime.now().astimezone().date(), *loc)
        d["sun_today"] = {k: (int(v.timestamp() * 1000) if v else None) for k, v in today.items()}
    d.pop("plans", None)
    d.pop("security", None)
    d.pop("sessions", None)
    d["pin_set"] = pin_is_set()
    on, until = vacation_state(d)
    stored = (d["settings"].get("vacation") or {}).get("until")
    d["vacation"] = {"on": on, "until": stored if stored and stored > datetime.now().astimezone().date().isoformat() else None,
                     "sim": sim_config(d)}
    d.pop("sim", None)
    d.pop("skips", None)
    d.pop("planned_power", None)
    d["power"] = [dict(x, next_ms=power_next(x)) for x in sorted(d["power"], key=lambda x: x["time"])]
    d["power_allowed"] = power_allowed()
    d["settings"] = public_settings(d["settings"])
    d["device"] = current_device()
    d["remote"] = {"available": bool(RX), "enabled": d["settings"].get("log_remote", True),
                   "state": remote_status["state"], "why": remote_status["why"]}
    d["now_ms"] = int(time.time() * 1000)
    return jsonify(d)


@app.post("/api/press/<step>")
def press(step):
    if step not in VALID:
        return jsonify(error="Unknown button"), 404
    source = "google" if request.headers.get("X-Tree-Source") == "google" else "app"
    return run([step], source)


@app.post("/api/hidden")
def hidden():
    with data_lock:
        d = load()
        d["hidden"] = [x for x in request.get_json() if x in VALID or x == "last"]
        save(d)
    return jsonify(ok=True)


@app.post("/api/schedules")
def create_schedule():
    s, err = clean(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    s["id"] = uuid.uuid4().hex[:8]
    with data_lock:
        d = load()
        d["schedules"].append(s)
        save(d)
    register(s)
    return jsonify(s)


@app.put("/api/schedules/<sid>")
def update_schedule(sid):
    s, err = clean(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    s["id"] = sid
    with data_lock:
        d = load()
        d["schedules"] = [s if x["id"] == sid else x for x in d["schedules"]]
        save(d)
    register(s)
    return jsonify(s)


@app.delete("/api/schedules/<sid>")
def delete_schedule(sid):
    with data_lock:
        d = load()
        d["schedules"] = [x for x in d["schedules"] if x["id"] != sid]
        save(d)
    for jid in (sid, plan_job_id(sid)):
        if sched.get_job(jid):
            sched.remove_job(jid)
    drop_plan(sid)
    with data_lock:
        d = load()
        if d["skips"].pop(sid, None) is not None:
            save(d)
    return jsonify(ok=True)


@app.post("/api/schedules/<sid>/run")
def run_schedule(sid):
    s = next((x for x in load()["schedules"] if x["id"] == sid), None)
    return run(s["steps"], "schedule", f'{s["name"]} (run now)') if s else (jsonify(error="Not found"), 404)


@app.post("/api/schedules/<sid>/skip")
def skip_schedule(sid):
    """Skip the next run of one schedule (once), or take the skip back."""
    b = request.get_json(silent=True) or {}
    s = next((x for x in load()["schedules"] if x["id"] == sid), None)
    if not s:
        return jsonify(error="Not found"), 404
    with data_lock:
        d = load()
        if b.get("skip"):
            first = _next_run(s)
            if not first:
                return jsonify(error="There is no upcoming run to skip"), 400
            d["skips"][sid] = first["date"]
        else:
            d["skips"].pop(sid, None)
        save(d)
    return jsonify(ok=True, next=next_info(s))


@app.post("/api/vacation")
def set_vacation():
    """Vacation mode: schedules and timers are held back, and the lights imitate someone being home."""
    b = request.get_json(silent=True) or {}
    until = b.get("until") or None
    if until:
        try:
            day = datetime.strptime(str(until), "%Y-%m-%d").date()
        except ValueError:
            return jsonify(error="That return date isn't valid"), 400
        today = datetime.now().astimezone().date()
        if day <= today:
            return jsonify(error="The return date has to be after today"), 400
        if day > today + timedelta(days=366):
            return jsonify(error="The return date can be up to a year away"), 400
        until = day.isoformat()
    on = bool(b.get("on"))
    sim = None
    if isinstance(b.get("sim"), dict):
        sb = b["sim"]
        frm, to = valid_spec(sb.get("from")), valid_spec(sb.get("to"))
        if not frm or not to:
            return jsonify(error="Those times aren't valid"), 400
        if (frm["type"] == "sun" or to["type"] == "sun") and not location():
            return jsonify(error="Set your location first (More tab, Location)"), 400
        try:
            modes = sorted({int(x) for x in sb.get("modes", [])})
        except (TypeError, ValueError):
            return jsonify(error="Those modes aren't valid"), 400
        if any(not 1 <= m <= 11 for m in modes):
            return jsonify(error="Those modes aren't valid"), 400
        sim = {"on": bool(sb.get("on", True)), "from": frm, "to": to, "modes": modes}
    with data_lock:
        d = load()
        v = d["settings"].get("vacation") or {}
        d["settings"]["vacation"] = {"on": on, "until": until, "sim": sim or v.get("sim") or SIM_DEFAULT}
        d["sim"] = None  # a fresh plan for today, with whatever was just chosen
        save(d)
    log_event("system", "Vacation mode " + ("on" + (f", back {until}" if until else "") if on else "off"))
    if on:
        sim_tick()
    return jsonify(ok=True, vacation={"on": vacation_state()[0], "until": until, "sim": sim_config()})


@app.post("/api/settings")
def save_settings():
    b = request.get_json(silent=True) or {}
    try:
        lat, lon = float(b["lat"]), float(b["lon"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Enter a latitude and a longitude"), 400
    if not (-89.9 <= lat <= 89.9 and -180 <= lon <= 180):
        return jsonify(error="Latitude is -90 to 90 and longitude is -180 to 180"), 400
    with data_lock:
        d = load()
        d["settings"].update(lat=round(lat, 5), lon=round(lon, 5), place=str(b.get("place", ""))[:60])
        save(d)
        settings = public_settings(d["settings"])
    for s in load()["schedules"]:  # the sun moved: pick today's times again
        if is_dynamic(s):
            register(s)
    return jsonify(settings)


@app.post("/api/notify")
def save_notify():
    b = request.get_json(silent=True) or {}
    server = str(b.get("server") or NOTIFY_DEFAULT_SERVER).strip().rstrip("/")
    topic = str(b.get("topic") or "").strip()
    if not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", server) or len(server) > 200:
        return jsonify(error="The server must be a web address starting with https://"), 400
    if topic and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        return jsonify(error="The topic can only use letters, numbers, - and _ (up to 64)"), 400
    if b.get("enabled") and not topic:
        return jsonify(error="Enter a topic first"), 400
    ev = b.get("events") if isinstance(b.get("events"), dict) else {}
    with data_lock:
        d = load()
        old = d["settings"].get("notify") or {}
        token = old.get("token", "")
        if isinstance(b.get("token"), str):  # leaving it out keeps the saved one, an empty text removes it
            token = b["token"].strip()[:200]
        d["settings"]["notify"] = {"enabled": bool(b.get("enabled")), "server": server, "topic": topic, "token": token,
                                   "events": {k: bool(ev.get(k, (old.get("events") or {}).get(k))) for k in NOTIFY_EVENTS}}
        save(d)
        out = notify_public(d["settings"]["notify"])
    return jsonify(out)


@app.post("/api/notify/test")
def test_notify():
    n = load()["settings"].get("notify") or {}
    if not n.get("topic"):
        return jsonify(error="Save a topic first"), 400
    err = _notify_post(n, "Tree lights: test", "It works. Alerts from your tree lights controller will show up here.", 3, "christmas_tree")
    if err:
        return jsonify(error=f"Couldn't send: {err}"), 502
    return jsonify(ok=True)


@app.get("/api/auth/status")
def auth_status():
    pin = pin_is_set()
    return jsonify(pin_set=pin, authed=(not pin) or from_this_pi() or session_ok())


@app.post("/api/auth/login")
def auth_login():
    if not pin_is_set():
        return jsonify(ok=True)
    wait = wait_minutes()
    if wait:
        return jsonify(error=f"Too many tries. Wait {wait} minute{'s' if wait != 1 else ''}."), 429
    if not pin_matches(str((request.get_json(silent=True) or {}).get("pin", ""))):
        return jsonify(error="Wrong PIN"), 401
    return start_session(jsonify(ok=True))


@app.post("/api/auth/logout")
def auth_logout():
    tok = request.cookies.get(SESSION_COOKIE)
    if tok:
        with data_lock:
            d = load()
            if d["sessions"].pop(sha(tok), None) is not None:
                save(d)
    resp = jsonify(ok=True)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@app.post("/api/auth/pin")
def auth_set_pin():
    """Set, change or remove (empty pin) the PIN. Changing or removing needs the current one."""
    b = request.get_json(silent=True) or {}
    new = str(b.get("pin", ""))
    if pin_is_set():
        wait = wait_minutes()
        if wait:
            return jsonify(error=f"Too many tries. Wait {wait} minute{'s' if wait != 1 else ''}."), 429
        if not pin_matches(str(b.get("current", ""))):
            return jsonify(error="The current PIN is wrong"), 401
    if new and not re.fullmatch(r"\d{4,12}", new):
        return jsonify(error="Use 4 to 12 digits"), 400
    with data_lock:
        d = load()
        d["sessions"] = {}  # everyone signs in again with the new PIN
        if new:
            salt = secrets.token_bytes(16)
            d["security"] = {"salt": salt.hex(), "hash": hash_pin(new, salt).hex()}
        else:
            d["security"] = {}
        save(d)
    if not new:
        resp = jsonify(ok=True, pin_set=False)
        resp.delete_cookie(SESSION_COOKIE)
        return resp
    return start_session(jsonify(ok=True, pin_set=True))


MAX_PRESETS = 24


def clean_preset(b):
    if not isinstance(b, dict):
        return None, "Invalid request"
    steps, err = clean_steps(b.get("steps"))
    if err:
        return None, err
    return {"name": (str(b.get("name") or "").strip()[:40] or "Preset"), "steps": steps}, None


@app.post("/api/presets")
def create_preset():
    pr, err = clean_preset(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    with data_lock:
        d = load()
        if len(d["presets"]) >= MAX_PRESETS:
            return jsonify(error=f"You can have up to {MAX_PRESETS} presets"), 400
        pr["id"] = uuid.uuid4().hex[:8]
        d["presets"].append(pr)
        save(d)
    return jsonify(pr)


@app.put("/api/presets/<pid>")
def update_preset(pid):
    pr, err = clean_preset(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    pr["id"] = pid
    with data_lock:
        d = load()
        if not any(x["id"] == pid for x in d["presets"]):
            return jsonify(error="Not found"), 404
        d["presets"] = [pr if x["id"] == pid else x for x in d["presets"]]
        save(d)
    return jsonify(pr)


@app.delete("/api/presets/<pid>")
def delete_preset(pid):
    with data_lock:
        d = load()
        d["presets"] = [x for x in d["presets"] if x["id"] != pid]
        save(d)
    return jsonify(ok=True)


@app.post("/api/presets/<pid>/run")
def run_preset(pid):
    pr = next((x for x in load()["presets"] if x["id"] == pid), None)
    return run(pr["steps"], "preset", pr["name"]) if pr else (jsonify(error="Not found"), 404)


@app.get("/api/device")
def get_device():
    return jsonify(current_device())


@app.post("/api/last-state")
def last_state():
    """Go back to the previous mode and brightness (On and Off presses are skipped over)."""
    global _recalling
    with device_lock:
        h = device.get("history") or []
        if len(h) < 2:
            return jsonify(error="Nothing to go back to yet"), 400
        target = dict(h[-2])
        old = (device.get("mode"), device.get("level"))
        was_on = device.get("on")
    steps = (["on"] if was_on is not True else []) + ([target["mode"]] if target["mode"] else []) \
        + ([f"level{target['level']}"] if target["level"] else [])
    if not steps:
        return jsonify(error="Nothing to go back to yet"), 400
    with device_lock:
        _recalling += 1
    try:
        resp = run(steps, "app", "Last state")
    finally:
        with device_lock:
            _recalling -= 1
    if isinstance(resp, tuple):  # it failed; leave the history alone
        return resp
    with device_lock:
        new = (device.get("mode"), device.get("level"))
        h = device.setdefault("history", [])
        if new != old and len(h) >= 2:
            t = int(time.time() * 1000)
            h[-2:] = [_entry(old, t), _entry(new, t)]  # swap, so pressing it again goes back to where you were
            save_device()
    return jsonify(ok=True, device=current_device())


STARTED_AT = time.time()


def _run_text(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=4).stdout.strip()
    except Exception:
        return ""


def wifi_info():
    """Signal in dBm from /proc/net/wireless, network name from nmcli when it is there."""
    out = {"connected": False}
    try:
        for ln in Path("/proc/net/wireless").read_text().splitlines()[2:]:
            parts = ln.split()
            if len(parts) >= 4 and parts[0].endswith(":"):
                out.update(connected=True, iface=parts[0][:-1], dbm=int(float(parts[3].rstrip("."))))
                break
    except (OSError, ValueError):
        pass
    for ln in _run_text(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]).splitlines():
        if ln.startswith("yes:"):
            out["ssid"] = ln[4:].replace("\\:", ":")
            break
    return out


def cpu_temp():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


@app.get("/api/status")
def status():
    try:
        uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError):
        uptime = None
    ntp = _run_text(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
    log = read_log(LOG_KEEP)  # newest first
    fails = [e for e in log if not e.get("ok", True) and e.get("source") != "system"]
    last_fail = fails[0] if fails else None
    last_ok = next((e for e in log if e.get("ok", True) and e.get("source") not in ("system", "vacation")), None)
    return jsonify(
        now_ms=int(time.time() * 1000), tz=datetime.now().astimezone().tzname(),
        ntp=None if not ntp else ntp == "yes",
        uptime=uptime, app_uptime=int(time.time() - STARTED_AT),
        wifi=wifi_info(), cpu_temp=cpu_temp(),
        tx=TX if Path(TX).exists() else None, rx=RX,
        last_fail=last_fail, last_ok_ms=last_ok["t"] if last_ok else None,
        fails_24h=sum(1 for e in fails if e["t"] > time.time() * 1000 - 86400000))


@app.get("/api/log")
def get_log():
    try:
        limit = max(1, min(500, int(request.args.get("limit", 100))))
    except ValueError:
        limit = 100
    return jsonify(entries=read_log(limit))


@app.delete("/api/log")
def delete_log():
    clear_log()
    return jsonify(ok=True)


@app.post("/api/remote")
def set_remote():
    enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
    with data_lock:
        d = load()
        d["settings"]["log_remote"] = enabled
        save(d)
    return jsonify(enabled=enabled)


@app.post("/api/timers")
def create_timer():
    b = request.get_json(silent=True) or {}
    steps, err = clean_steps(b.get("steps"))
    if err:
        return jsonify(error=err), 400
    start = [x for x in b.get("start_steps", []) if x in VALID]
    now = datetime.now().astimezone()
    try:
        if b.get("in_seconds") is not None:
            run_at = now + timedelta(seconds=int(b["in_seconds"]))
        else:
            run_at = datetime.fromisoformat(str(b.get("at"))).astimezone()  # no zone means the Pi's local time
    except (ValueError, TypeError):
        return jsonify(error="That time isn't valid"), 400
    if run_at <= now + timedelta(seconds=2):
        return jsonify(error="That time has already passed"), 400
    if run_at > now + MAX_AHEAD:
        return jsonify(error="Timers can be at most a year ahead"), 400
    if len(load()["timers"]) >= MAX_TIMERS:
        return jsonify(error=f"You can have up to {MAX_TIMERS} timers"), 400
    if start:  # e.g. On now, then Off when the timer ends
        try:
            send(start, "timer", "started")
        except subprocess.CalledProcessError as e:
            return jsonify(error=(e.stderr or b"").decode().strip() or "ir-ctl failed"), 500
        except FileNotFoundError:
            return jsonify(error="ir-ctl not found (install v4l-utils)"), 500
    t = {"id": uuid.uuid4().hex[:8], "name": str(b.get("name") or "Timer")[:60],
         "steps": steps, "run_at": run_at.isoformat(timespec="seconds")}
    with data_lock:
        d = load()
        d["timers"].append(t)
        save(d)
    register_timer(t)
    return jsonify(with_ms(t))


@app.delete("/api/timers/<tid>")
def delete_timer(tid):
    with data_lock:
        d = load()
        d["timers"] = [x for x in d["timers"] if x["id"] != tid]
        save(d)
    if sched.get_job(timer_job_id(tid)):
        sched.remove_job(timer_job_id(tid))
    return jsonify(ok=True)


# ---------- Pi power: scheduled shutdowns and restarts ----------
# Needs the sudo rule from install_power_permission.sh.
SYSTEMCTL = "/usr/bin/systemctl"
POWER_ACTIONS = {"shutdown": ("poweroff", "shutdown"), "reboot": ("reboot", "restart")}  # (systemctl verb, word)
MAX_POWER = 20
# The Pi has no battery clock, so just after starting it can believe it is still the time it shut down.
# Ignoring power schedules for a while stops that turning into a shutdown loop.
POWER_MIN_UPTIME = 600


def boot_id():
    """Changes every time the Pi starts, so it tells a real boot from a restart of the app."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def pi_uptime():
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError):
        return None


def power_allowed():
    try:
        r = subprocess.run(["sudo", "-n", "-l"], capture_output=True, text=True, timeout=10)
    except Exception:
        return False
    rules = " ".join(r.stdout.split())
    return all(f"{SYSTEMCTL} {verb}" in rules for verb, _ in POWER_ACTIONS.values())


def set_planned_power(value):
    with data_lock:
        d = load()
        if value:
            d["planned_power"] = value
        else:
            d.pop("planned_power", None)
        save(d)


def planned_boot():
    """The scheduled shutdown or restart this boot follows (returned once), or None."""
    p = load().get("planned_power")
    if not p or p.get("boot") == boot_id():
        return None
    set_planned_power(None)
    log_event("system", f"Started up after a scheduled {POWER_ACTIONS.get(p.get('action'), ('', 'shutdown'))[1]}")
    return p


BOOT_ON_DELAY = 10  # seconds; the tree may be getting its power back at the same moment as the Pi


def tree_on_after_boot():
    time.sleep(BOOT_ON_DELAY)
    if vacation_state()[0]:
        log_event("system", "Tree not turned on at startup", detail="Vacation mode is on")
        return
    safe_send(["on"], "schedule", "Pi started up")


def run_power(pid):
    p = next((x for x in load()["power"] if x["id"] == pid), None)
    if not p or not p.get("enabled", True):
        return
    verb, word = POWER_ACTIONS[p["action"]]
    up = pi_uptime()
    if up is not None and up < POWER_MIN_UPTIME:
        log_event("system", f"Scheduled {word} skipped", detail="The Pi had only just started up")
        return
    set_planned_power({"boot": boot_id(), "action": p["action"], "tree_on": bool(p.get("tree_on"))})  # saved first: the Pi may go down at once
    log_event("system", f"Scheduled {word}")
    try:
        r = subprocess.run(["sudo", "-n", SYSTEMCTL, verb], capture_output=True, text=True, timeout=30)
        err = (r.stderr or r.stdout).strip() or f"exit code {r.returncode}" if r.returncode else None
    except Exception as e:
        err = str(e)
    if err:
        set_planned_power(None)
        log_event("system", f"Scheduled {word} failed", ok=False, detail=err[:150])


def power_job_id(pid):
    return f"power-{pid}"


def register_power(p):
    jid = power_job_id(p["id"])
    if sched.get_job(jid):
        sched.remove_job(jid)
    if not p.get("enabled", True):
        return
    h, m = map(int, p["time"].split(":"))
    sched.add_job(run_power, CronTrigger(day_of_week=",".join(p["days"]), hour=h, minute=m),
                  args=[p["id"]], id=jid, misfire_grace_time=60, coalesce=True)


def power_next(p):
    if not p.get("enabled", True):
        return None
    n = _next_run({"id": power_job_id(p["id"]), "days": p["days"], "when": {"type": "clock", "time": p["time"]}})
    return n["at_ms"] if n else None


def clean_power(b):
    """Returns (entry, None) or (None, error message)."""
    if not isinstance(b, dict) or b.get("action") not in POWER_ACTIONS:
        return None, "Choose shut down or restart"
    when = valid_spec({"type": "clock", "time": b.get("time", "")})
    if not when:
        return None, "That time isn't valid"
    days = b.get("days")
    days = [x for x in DAYS if x in days] if isinstance(days, list) else []
    if not days:
        return None, "Pick at least one day"
    return {"action": b["action"], "time": when["time"], "days": days, "enabled": bool(b.get("enabled", True)),
            "tree_on": bool(b.get("tree_on"))}, None


@app.post("/api/power")
def create_power():
    p, err = clean_power(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    p["id"] = uuid.uuid4().hex[:8]
    with data_lock:
        d = load()
        if len(d["power"]) >= MAX_POWER:
            return jsonify(error="That's the most power schedules you can have"), 400
        d["power"].append(p)
        save(d)
    register_power(p)
    return jsonify(p)


@app.put("/api/power/<pid>")
def update_power(pid):
    p, err = clean_power(request.get_json(silent=True))
    if err:
        return jsonify(error=err), 400
    p["id"] = pid
    with data_lock:
        d = load()
        if not any(x["id"] == pid for x in d["power"]):
            return jsonify(error="That schedule no longer exists"), 404
        d["power"] = [p if x["id"] == pid else x for x in d["power"]]
        save(d)
    register_power(p)
    return jsonify(p)


@app.delete("/api/power/<pid>")
def delete_power(pid):
    with data_lock:
        d = load()
        d["power"] = [x for x in d["power"] if x["id"] != pid]
        save(d)
    if sched.get_job(power_job_id(pid)):
        sched.remove_job(power_job_id(pid))
    return jsonify(ok=True)


if __name__ == "__main__":
    for p in load()["power"]:
        register_power(p)
    for s in load()["schedules"]:
        register(s, keep_plan=True)
    sched.add_job(plan_all, CronTrigger(hour=0, minute=1), id="planner", replace_existing=True,
                  misfire_grace_time=3600, coalesce=True)  # picks each day's sun-based and random times
    restore_timers()
    sched.start()
    log_event("system", "App started")
    threading.Thread(target=sim_loop, daemon=True, name="vacation-simulation").start()
    threading.Thread(target=watch_loop, daemon=True, name="pi-watch").start()
    threading.Thread(target=announce_boot, daemon=True, name="boot-notice").start()
    if RX:
        threading.Thread(target=listen_remote, daemon=True, name="remote-listener").start()
    # Keep this a single process, or schedules will fire twice.
    app.run(host="0.0.0.0", port=8000, threaded=True)

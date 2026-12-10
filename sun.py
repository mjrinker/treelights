"""Sunrise, sunset and twilight times for a place and a day (NOAA solar calculator).

No outside packages and no internet needed. Accurate to about a minute outside the polar circles.
Times come back as timezone-aware datetimes in the Pi's own time zone.

Events:
  sunrise, sunset   the sun's upper edge at the horizon
  dawn, dusk        civil twilight: sun 6 degrees below the horizon (enough light to see outdoors)
  nightfall         astronomical dusk: sun 18 degrees below the horizon (fully dark)
  noon              solar noon: the sun at its highest
"""
import math
from datetime import date, datetime, timedelta, timezone

EVENTS = ("sunrise", "sunset", "dawn", "dusk", "nightfall", "noon")
LABELS = {"sunrise": "Sunrise", "sunset": "Sunset", "dawn": "Dawn", "dusk": "Dusk",
          "nightfall": "Nightfall", "noon": "Solar noon"}
# (zenith angle in degrees, True if the sun is rising)
_DEF = {"sunrise": (90.833, True), "sunset": (90.833, False),
        "dawn": (96.0, True), "dusk": (96.0, False), "nightfall": (108.0, False)}


def _sun_position(jd):
    """Equation of time (minutes) and solar declination (degrees) at a Julian day."""
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    m = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    mr = math.radians(m)
    c = (math.sin(mr) * (1.914602 - t * (0.004817 + 0.000014 * t))
         + math.sin(2 * mr) * (0.019993 - 0.000101 * t) + math.sin(3 * mr) * 0.000289)
    true_long = l0 + c
    omega = 125.04 - 1934.136 * t
    lam = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    eps0 = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(math.radians(omega))
    decl = math.degrees(math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(lam))))
    y = math.tan(math.radians(eps / 2)) ** 2
    l0r = math.radians(l0)
    eq = 4 * math.degrees(y * math.sin(2 * l0r) - 2 * e * math.sin(mr)
                          + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
                          - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr))
    return eq, decl


def _hour_angle(lat, decl, zenith):
    la, de = math.radians(lat), math.radians(decl)
    denom = math.cos(la) * math.cos(de)
    if abs(denom) < 1e-9:
        return None
    c = (math.cos(math.radians(zenith)) - math.sin(la) * math.sin(de)) / denom
    if c < -1 or c > 1:  # the sun never gets that far up or down on this day
        return None
    return math.degrees(math.acos(c))


def _compute(day, lat, lon):
    jd0 = day.toordinal() + 1721424.5  # 0h UT on that date
    noon = 720 - 4 * lon
    for _ in range(2):
        eq, decl = _sun_position(jd0 + noon / 1440)
        noon = 720 - 4 * lon - eq
    minutes = {"noon": noon}
    for name, (zenith, rising) in _DEF.items():
        m = noon + (-360 if rising else 360)
        for _ in range(3):
            eq, decl = _sun_position(jd0 + m / 1440)
            ha = _hour_angle(lat, decl, zenith)
            if ha is None:
                m = None
                break
            m = 720 - 4 * (lon + (ha if rising else -ha)) - eq
        minutes[name] = m
    base = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return {k: (base + timedelta(minutes=v)).astimezone() if v is not None else None for k, v in minutes.items()}


def events_for(day, lat, lon):
    """Every event for one local calendar day, or None for events that don't happen that day."""
    out = _compute(day, lat, lon)
    for k, v in list(out.items()):  # far from the usual zones the UTC date can differ by a day
        if v is not None and v.date() != day:
            fixed = None
            for shift in (-1, 1):
                alt = _compute(day + timedelta(days=shift), lat, lon).get(k)
                if alt is not None and alt.date() == day:
                    fixed = alt
                    break
            out[k] = fixed
    return out


def event_time(event, day, lat, lon):
    return events_for(day, lat, lon).get(event)

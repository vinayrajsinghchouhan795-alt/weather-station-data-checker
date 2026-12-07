"""Small shared helpers: text reading, normalisation, time formatting."""
import hashlib
import re
from datetime import datetime, timedelta, timezone

TIME_FMT = "%Y-%m-%d %H:%M"


def norm(text):
    """Normalise a header or unit: lower case, % -> pct, ° -> deg, punctuation -> _."""
    s = str(text).strip().lower()
    s = s.replace("%", " pct ").replace("°", "deg").replace("²", "2").replace("^2", "2")
    s = s.replace("µ", "u")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def norm_station(text):
    """Station key used for matching: 'S-01', 's1', 'S01' -> 'S1'."""
    s = re.sub(r"[\s_\-]", "", str(text)).upper()
    m = re.match(r"^(.*?)(\d+)$", s)
    return m.group(1) + str(int(m.group(2))) if m else s


def read_text(path):
    """Read a text file without modifying it. Raises ValueError if unusable."""
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.strip():
        raise ValueError("file is empty")
    if b"\x00" in data[:4096]:
        raise ValueError("file looks binary (contains NUL bytes), not text")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def sniff_delimiter(first_line):
    counts = {d: first_line.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def fmt_utc(dt):
    return dt.strftime(TIME_FMT)


def parse_utc_text(text):
    """Parse 'YYYY-MM-DD HH:MM' (or with T / seconds). Returns naive UTC datetime or None."""
    s = str(text).strip().replace("T", " ")
    if s.endswith("Z"):
        s = s[:-1]
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def stable_id(*parts):
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def parse_offset(text):
    """'UTC', 'Z', '+02:00', 'UTC+2', '-0530' -> timezone, else None."""
    s = str(text).strip().upper().replace(" ", "")
    if s in ("UTC", "Z", "GMT", "+00:00", "UTC+0", "UTC+00:00", "0"):
        return timezone.utc
    m = re.match(r"^(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?$", s)
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    hours, minutes = int(m.group(2)), int(m.group(3) or 0)
    if hours > 14 or minutes >= 60:
        return None
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def resolve_timezone(text):
    """Return (tzinfo, None) or (None, reason). Never guesses."""
    if text is None or str(text).strip() == "":
        return None, "not set"
    tz = parse_offset(text)
    if tz is not None:
        return tz, None
    try:
        from zoneinfo import ZoneInfo  # Python 3.9+
        return ZoneInfo(str(text).strip()), None
    except Exception:  # unknown name or no tz database on this computer
        return None, ("time zone %r is not a fixed offset and this computer has no "
                      "time-zone database for it (install tzdata or use a fixed offset)" % text)


def human_duration(minutes):
    if minutes < 120:
        return "%d min" % round(minutes)
    hours = minutes / 60.0
    if hours < 48:
        return "%.0f h" % hours if hours >= 10 else "%.1f h" % hours
    return "%.1f days" % (hours / 24.0)


def fmt_num(v):
    if v is None:
        return "?"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.2f" % v).rstrip("0").rstrip(".")

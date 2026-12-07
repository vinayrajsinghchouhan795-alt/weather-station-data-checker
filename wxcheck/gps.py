"""GPS receiver logs (NMEA 0183). Only GPS quality is judged here - a bad GPS
sentence says nothing about the weather sensors. Raw sentences never leave
this module."""
import math
from collections import Counter
from datetime import datetime
from statistics import median

from .checks import Finding
from .load import station_from_path
from .util import fmt_num, norm_station, read_text


def checksum_status(sentence):
    """'ok', 'bad' or 'absent' for one sentence starting with $ or !."""
    body, star, given = sentence[1:].partition("*")
    if not star:
        return "absent"
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    return "ok" if given.strip()[:2].upper() == "%02X" % calc else "bad"


def _coord(value, hemi, degree_digits):
    try:
        deg = float(value[:degree_digits])
        minutes = float(value[degree_digits:])
    except ValueError:
        return None
    v = deg + minutes / 60.0
    return -v if hemi in ("S", "W") else v


def _distance_m(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((lat2 - lat1) / 2) ** 2 +
         math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371000 * math.asin(math.sqrt(min(1.0, h)))


def parse_nmea(text):
    s = {"lines": 0, "sentences": 0, "ok": 0, "bad": 0, "absent": 0, "not_nmea": 0,
         "types": Counter(), "fixes": [], "times": []}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        s["lines"] += 1
        pos = min([p for p in (line.find("$"), line.find("!")) if p >= 0], default=-1)
        if pos < 0:
            s["not_nmea"] += 1
            continue
        sentence = line[pos:]
        s["sentences"] += 1
        status = checksum_status(sentence)
        s[status] += 1
        fields = sentence[1:].split("*")[0].split(",")
        kind = fields[0][-3:] if fields and len(fields[0]) >= 5 else "?"
        s["types"][kind] += 1
        if status == "bad":
            continue  # never trust content of a corrupted sentence
        try:
            if kind == "RMC" and len(fields) > 9 and fields[2] == "A":
                p = (_coord(fields[3], fields[4], 2), _coord(fields[5], fields[6], 3))
                if None not in p:
                    s["fixes"].append(p)
                t, d = fields[1], fields[9]
                if len(t) >= 6 and len(d) == 6:
                    s["times"].append(datetime(2000 + int(d[4:6]), int(d[2:4]), int(d[0:2]),
                                               int(t[0:2]), int(t[2:4])))
            elif kind == "GGA" and len(fields) > 6 and fields[6] not in ("", "0"):
                p = (_coord(fields[2], fields[3], 2), _coord(fields[4], fields[5], 3))
                if None not in p:
                    s["fixes"].append(p)
        except (ValueError, IndexError):
            continue
    return s


def analyse_gps(pack, results, cfg):
    """Return (summaries, findings). Summaries hold counts only, no raw text."""
    by_key = {r.station.key: r for r in results}
    known = set(pack.stations) | set(pack.metadata)
    summaries, findings = [], []
    for rel, path in pack.nmea_files:
        sid, how = station_from_path(rel, cfg, known)
        key = norm_station(sid)
        entry = {"file": rel, "station": sid, "matched": key in known}
        try:
            text, _enc = read_text(path)
        except (OSError, ValueError) as exc:
            entry["error"] = str(exc)
            pack.problem(rel, "GPS log could not be read: %s." % exc, station=key)
            summaries.append(entry)
            continue
        s = parse_nmea(text)
        entry.update({k: s[k] for k in ("lines", "sentences", "ok", "bad", "absent", "not_nmea")})
        entry["types"] = dict(s["types"].most_common(6))
        entry["fixes"] = len(s["fixes"])
        summaries.append(entry)
        if not entry["matched"]:
            pack.problem(rel, "GPS log could not be matched to a station (guessed '%s')." % sid,
                         "Adjust STATION_ID_FROM_FILENAME in config.py.")
            continue
        if s["sentences"] == 0:
            pack.problem(rel, "GPS log contains no NMEA sentences.", station=key)
            continue
        r = by_key.get(key)
        # Period of the flag: the station's reading period (GPS times from valid
        # sentences only, as a fallback when the station has no readings).
        span = (r.first, r.last) if r is not None and r.first else \
            ((min(s["times"]), max(s["times"])) if s["times"] else (None, None))
        entry["span"] = span
        display = pack.stations[key].id if key in pack.stations else sid
        share = s["bad"] / float(s["sentences"])
        if share > cfg.GPS["max_bad_checksum_share"] and span[0]:
            findings.append(Finding(display, "metadata", span[0], span[1],
                                    "gps_checksum_failures", "keep",
                                    "%d of %d GPS sentences (%.1f%%) failed their NMEA checksum; "
                                    "this concerns the GPS log only, not the weather readings."
                                    % (s["bad"], s["sentences"], 100 * share), "candidate",
                                    "Corrupted GPS sentences were ignored for position checks."))
        if s["absent"]:
            entry["note"] = "%d sentences have no checksum and could not be validated" % s["absent"]
        meta = pack.metadata.get(key)
        if s["fixes"] and meta and meta["latitude"] is not None and meta["longitude"] is not None:
            med = (median(p[0] for p in s["fixes"]), median(p[1] for p in s["fixes"]))
            dist = _distance_m(med, (meta["latitude"], meta["longitude"]))
            entry["distance_m"] = dist
            if dist > cfg.GPS["position_mismatch_m"] and span[0]:
                findings.append(Finding(display, "metadata", span[0], span[1],
                                        "gps_position_differs", "keep",
                                        "Median GPS position from %d valid fixes is %s m from the "
                                        "metadata coordinates." % (len(s["fixes"]), fmt_num(round(dist))),
                                        "candidate", "Either the metadata or the station location "
                                        "may be wrong; this does not by itself affect readings."))
        elif s["fixes"]:
            entry["note"] = (entry.get("note", "") + "; " if entry.get("note") else "") + \
                "no metadata coordinates to compare with"
    return summaries, findings

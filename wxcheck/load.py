"""Discover and parse the data pack. Files are only ever opened for reading."""
import csv
import io
import json
import os
import re
from datetime import datetime, timezone

from .util import (norm, norm_station, read_text, resolve_timezone,
                   sniff_delimiter)

MEASUREMENTS = ["temperature", "humidity", "pressure", "wind_speed",
                "wind_gust", "wind_direction", "rain", "sunlight"]
LABELS = {"temperature": "temperature", "humidity": "humidity",
          "pressure": "pressure", "wind_speed": "wind speed",
          "wind_gust": "wind gust", "wind_direction": "wind direction",
          "rain": "rain", "sunlight": "sunlight"}
_HINTS = {"utc": "utc", "gmt": "utc", "local": "local",
          "cumulative": "cumulative", "accum": "cumulative",
          "accumulated": "cumulative", "counter": "cumulative",
          "interval": "interval", "10min": "interval", "increment": "interval",
          "incremental": "interval", "epoch": "epoch", "unix": "epoch"}


class Problem:
    """Something the checker could not do or had to skip. Shown to the user."""

    def __init__(self, where, message, fix="", station=None):
        self.where, self.message, self.fix, self.station = where, message, fix, station


class Station:
    def __init__(self, sid):
        self.id = sid                 # display id (as found in the data)
        self.key = norm_station(sid)
        self.files = []
        self.channels = {}            # channel -> {"column", "unit", "unit_source"}
        self.raw = []                 # (datetime, aware, header_utc, {channel: text})
        self.rows = []                # (utc datetime, {channel: text}) after finalize
        self.meta = None
        self.tz_label = ""
        self.rain_mode = None
        self.rain_mode_source = ""
        self.assessable = False
        self.not_assessable_reason = ""
        self.bad_time_rows = 0
        self.unusable_channels = {}   # channel -> reason (set by checks)


class Pack:
    def __init__(self, root):
        self.root = root
        self.files = []               # dicts describing every file found
        self.problems = []
        self.metadata = {}            # station key -> dict
        self.metadata_files = []
        self.stations = {}            # station key -> Station
        self.nmea_files = []          # (rel, path)
        self.maintenance_files = []   # (rel, path)
        self.unreadable = []          # (rel, reason)

    def problem(self, where, message, fix="", station=None):
        self.problems.append(Problem(where, message, fix, station))


# ---------------------------------------------------------------- headers
def _alias_lookup(aliases):
    return {norm(a): ch for ch, names in aliases.items() for a in names}


def map_header(header, cfg, aliases):
    """Return (channel or None, unit or None, hints). Never guesses a unit:
    the unit must be written in the header (or set in config.py later)."""
    raw = header.strip()
    hints = set()
    bracket = None
    m = re.search(r"[\(\[]([^\)\]]*)[\)\]]", raw)
    name = raw
    if m:
        bracket = m.group(1)
        name = raw[:m.start()] + " " + raw[m.end():]
    tokens = [t for t in norm(name).split("_") if t]
    for t in tokens + norm(bracket or "").split("_"):
        if t in _HINTS:
            hints.add(_HINTS[t])
    unit = cfg.UNIT_ALIASES.get(norm(bracket)) if bracket else None

    explicit = None
    for key, ch in cfg.COLUMN_MAP.items():
        if key.strip() == raw or norm(key) == norm(raw):
            explicit = (ch,)
    if explicit is not None:
        return explicit[0], unit, hints | {"explicit"}

    lookup = _alias_lookup(aliases)
    core = [t for t in tokens if t not in ("utc", "gmt", "local")]
    ch = lookup.get("_".join(core))
    if ch is None:
        for k in (2, 1):
            if len(core) > k:
                u = cfg.UNIT_ALIASES.get("_".join(core[-k:]))
                rest = "_".join(core[:-k])
                if u and rest in lookup:
                    ch, unit = lookup[rest], unit or u
                    break
    return ch, unit, hints


# ---------------------------------------------------------------- discovery
def discover(root, cfg):
    """Walk the pack folder, classify every file and parse what we support."""
    pack = Pack(root)
    csv_like = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root)
            ext = os.path.splitext(fn)[1].lower()
            if ext in (".csv", ".tsv"):
                csv_like.append((rel, path))
            elif ext == ".json":
                csv_like.append((rel, path))
            elif ext == ".nmea":
                pack.nmea_files.append((rel, path))
                pack.files.append({"rel": rel, "kind": "gps log"})
            elif ext == ".md" and re.search(cfg.MAINTENANCE_FILE_PATTERN, fn, re.I):
                pack.maintenance_files.append((rel, path))
                pack.files.append({"rel": rel, "kind": "maintenance log"})
            else:
                pack.files.append({"rel": rel, "kind": "not used",
                                   "note": "not a supported input; read it yourself "
                                           "(it may document units or time zones)"})

    parsed, unreadable_csv = [], []
    for rel, path in csv_like:
        try:
            text, enc = read_text(path)
        except (OSError, ValueError) as exc:
            _unreadable(pack, rel, str(exc))
            if not rel.lower().endswith(".json") and not re.search(cfg.METADATA_FILE_PATTERN, rel, re.I):
                unreadable_csv.append(rel)  # may hold a station's readings
            continue
        if rel.lower().endswith(".json"):
            if not _parse_metadata_json(pack, rel, text, cfg):
                pack.files.append({"rel": rel, "kind": "not used",
                                   "note": "JSON not recognised as station metadata"})
            continue
        first = text.splitlines()[0] if text.splitlines() else ""
        delim = "\t" if rel.lower().endswith(".tsv") else sniff_delimiter(first)
        try:
            rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        except csv.Error as exc:
            _unreadable(pack, rel, "CSV could not be parsed: %s" % exc)
            continue
        rows = [r for r in rows if any(c.strip() for c in r)]
        if not rows:
            _unreadable(pack, rel, "no rows")
            continue
        header = [h.strip() for h in rows[0]]
        kind = _classify(header, rel, cfg)
        parsed.append((rel, path, enc, delim, header, rows[1:], kind))

    for rel, path, enc, delim, header, body, kind in parsed:
        if kind == "metadata":
            _parse_metadata_rows(pack, rel, header, body, cfg)
            pack.files.append({"rel": rel, "kind": "station metadata",
                               "encoding": enc, "delimiter": delim, "header": header})
    for rel, path, enc, delim, header, body, kind in parsed:
        if kind == "weather":
            info = _parse_weather(pack, rel, header, body, cfg)
            info.update({"encoding": enc, "delimiter": delim})
            pack.files.append(info)
        elif kind == "unknown":
            pack.files.append({"rel": rel, "kind": "UNRECOGNISED", "header": header})
            pack.problem(rel, "CSV not recognised as weather readings or station "
                         "metadata (headers: %s)." % ", ".join(header[:12]),
                         "If it holds readings, add its timestamp and measurement "
                         "headers to COLUMN_MAP in config.py.")
    if not pack.metadata_files:
        pack.problem("pack", "No station metadata file was found; metadata and "
                     "GPS-position checks are skipped.",
                     "If the pack has station metadata under another name, add its "
                     "column names to METADATA_ALIASES (or a word from its file "
                     "name to METADATA_FILE_PATTERN) in config.py.")
    for st in pack.stations.values():
        _finalize_station(pack, st, cfg)
    for rel in unreadable_csv:
        sid, _how = station_from_path(rel, cfg, set(pack.metadata))
        st = pack.stations.get(norm_station(sid))
        if st is None:
            st = pack.stations[norm_station(sid)] = Station(sid)
            st.meta = pack.metadata.get(st.key)
        st.files.append(rel)
        st.not_assessable_reason = "file could not be read: %s" % rel
        st.assessable = False  # never report a station as healthy with an unreadable file
        st.rows = []
    for key, meta in pack.metadata.items():
        if key not in pack.stations:
            st = Station(meta["id"])
            st.meta = meta
            st.not_assessable_reason = "listed in metadata but no readable weather readings found"
            pack.stations[key] = st
    return pack


def _unreadable(pack, rel, reason):
    pack.unreadable.append((rel, reason))
    pack.files.append({"rel": rel, "kind": "UNREADABLE", "note": reason})
    pack.problem(rel, "File could not be read: %s." % reason,
                 "Check the file opens in a text editor; the checker will not "
                 "treat its station as healthy until it can be read.")


def _classify(header, rel, cfg):
    weather = [map_header(h, cfg, cfg.HEADER_ALIASES)[0] for h in header]
    has_time = "timestamp" in weather or "date" in weather
    if has_time and any(c in MEASUREMENTS for c in weather):
        return "weather"
    meta = [map_header(h, cfg, cfg.METADATA_ALIASES)[0] for h in header]
    if "station_id" in meta and (set(meta) & {"latitude", "longitude", "elevation",
                                              "timezone", "name"}
                                 or re.search(cfg.METADATA_FILE_PATTERN, rel, re.I)):
        return "metadata"
    return "unknown"


# ---------------------------------------------------------------- metadata
def _meta_record(pack, raw_id, fields, rel):
    def num(v):
        try:
            return float(str(v).strip())
        except (TypeError, ValueError):
            return None
    rec = {"id": str(raw_id).strip(), "file": rel,
           "latitude": num(fields.get("latitude")),
           "longitude": num(fields.get("longitude")),
           "elevation": num(fields.get("elevation")),
           "timezone": (str(fields.get("timezone") or "").strip() or None),
           "rain_mode": (str(fields.get("rain_mode") or "").strip().lower() or None),
           "name": (str(fields.get("name") or "").strip() or None)}
    key = norm_station(rec["id"])
    if key in pack.metadata:
        pack.problem(rel, "Station %s appears more than once in the metadata; the "
                     "first entry is used." % rec["id"])
        return
    pack.metadata[key] = rec


def _parse_metadata_rows(pack, rel, header, body, cfg):
    mapped = [map_header(h, cfg, cfg.METADATA_ALIASES)[0] for h in header]
    pack.metadata_files.append(rel)
    sid_idx = mapped.index("station_id")
    for row in body:
        if sid_idx >= len(row) or not row[sid_idx].strip():
            continue
        fields = {mapped[i]: row[i] for i in range(min(len(row), len(mapped))) if mapped[i]}
        _meta_record(pack, row[sid_idx], fields, rel)


def _parse_metadata_json(pack, rel, text, cfg):
    try:
        data = json.loads(text)
    except ValueError as exc:
        _unreadable(pack, rel, "invalid JSON: %s" % exc)
        return True
    items = data.get("stations", data) if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = [dict(v, station_id=k) if isinstance(v, dict) else None for k, v in items.items()]
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items) or not items:
        return False
    found = False
    for item in items:
        fields = {}
        for k, v in item.items():
            ch = map_header(str(k), cfg, cfg.METADATA_ALIASES)[0]
            if ch and ch not in fields:
                fields[ch] = v
        if fields.get("station_id") not in (None, ""):
            _meta_record(pack, fields["station_id"], fields, rel)
            found = True
    if found:
        pack.metadata_files.append(rel)
        pack.files.append({"rel": rel, "kind": "station metadata"})
    return found


# ---------------------------------------------------------------- weather
def station_from_path(rel, cfg, meta_keys):
    """Station id for a file without a station column. Returns (id, how)."""
    parts = re.split(r"[\\/]", os.path.splitext(rel)[0])
    found = []
    for part in reversed(parts):  # file name first, then folders
        found += [m.group(1) for m in re.finditer(cfg.STATION_ID_FROM_FILENAME, part)]
    for cand in found:
        if norm_station(cand) in meta_keys:
            return cand, "file name (matches metadata)"
    if found:
        return found[0], "file name pattern"
    return parts[-1], "whole file name (no station id pattern found)"


def parse_timestamp(text, cfg, epoch=False):
    """Return datetime (aware if the text carries an offset) or None."""
    s = text.strip()
    if not s:
        return None
    if epoch:
        try:
            return datetime.fromtimestamp(float(s), timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    if cfg.TIME_FORMAT:
        try:
            return datetime.strptime(s, cfg.TIME_FORMAT)
        except ValueError:
            return None
    if re.match(r"^\d{4}/\d{2}/\d{2}", s):
        s = s.replace("/", "-", 2)
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s) if re.search(r"[T ]\d", s) else s
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _parse_weather(pack, rel, header, body, cfg):
    cols = [map_header(h, cfg, cfg.HEADER_ALIASES) for h in header]
    info = {"rel": rel, "kind": "weather readings", "header": header,
            "mapping": [], "unmapped": []}
    ts_idx = date_idx = sid_idx = None
    epoch = header_utc = False
    channel_idx = {}
    for i, (ch, unit, hints) in enumerate(cols):
        if ch == "timestamp" and ts_idx is None:
            ts_idx, epoch, header_utc = i, "epoch" in hints, "utc" in hints
        elif ch == "date" and date_idx is None:
            date_idx = i
            header_utc = header_utc or "utc" in hints
        elif ch == "station_id" and sid_idx is None:
            sid_idx = i
        elif ch in MEASUREMENTS:
            if ch in channel_idx:
                pack.problem(rel, "Column '%s' also looks like %s; only '%s' is used."
                             % (header[i], LABELS[ch], header[channel_idx[ch][0]]),
                             "Map the right one in COLUMN_MAP in config.py "
                             "(map the other to None).")
                continue
            channel_idx[ch] = (i, unit, hints)
        elif ch is None and "explicit" not in hints:
            info["unmapped"].append(header[i])
        info["mapping"].append((header[i], ch, unit))
    if ts_idx is None:
        ts_idx, date_idx = date_idx, None
    combine = date_idx is not None and norm(header[ts_idx]).startswith("time")

    meta_keys = set(pack.metadata)
    file_sid, how = (None, "station column '%s'" % header[sid_idx]) if sid_idx is not None \
        else station_from_path(rel, cfg, meta_keys)
    info["station_from"] = how if sid_idx is not None else "%s -> %s" % (how, file_sid)
    if sid_idx is None and how.startswith("whole"):
        pack.problem(rel, "No station column and no station id in the file name; "
                     "using '%s' as the station id." % file_sid,
                     "Rename nothing in the pack; instead adjust "
                     "STATION_ID_FROM_FILENAME in config.py.")
    bad_time = malformed = 0
    seen = []
    for row in body:
        if len(row) != len(header):
            malformed += 1
        get = (lambda i: row[i] if i is not None and i < len(row) else "")
        sid = get(sid_idx).strip() if sid_idx is not None else file_sid
        if not sid:
            bad_time += 1
            continue
        key = norm_station(sid)
        st = pack.stations.get(key)
        if st is None:
            st = pack.stations[key] = Station(sid)
            st.meta = pack.metadata.get(key)
        if rel not in st.files:
            st.files.append(rel)
            seen.append(st)
            for ch, (i, unit, hints) in channel_idx.items():
                prev = st.channels.get(ch)
                if prev is None:
                    st.channels[ch] = {"column": header[i], "unit": unit,
                                       "unit_source": "header" if unit else "",
                                       "hints": hints}
                elif unit and prev["unit"] and unit != prev["unit"]:
                    pack.problem(rel, "Station %s: %s unit '%s' differs from '%s' in "
                                 "another file." % (sid, LABELS[ch], unit, prev["unit"]),
                                 "Split the station with STATION_OVERRIDES or check the files.",
                                 station=key)
        ts_text = get(ts_idx)
        if combine:
            ts_text = get(date_idx).strip() + " " + ts_text.strip()
        dt = parse_timestamp(ts_text, cfg, epoch)
        if dt is None:
            st.bad_time_rows += 1
            bad_time += 1
            continue
        values = {ch: get(i) for ch, (i, _u, _h) in channel_idx.items()}
        st.raw.append((dt, dt.tzinfo is not None, header_utc, values))
    info["rows"] = len(body)
    info["bad_time_rows"] = bad_time
    info["stations"] = sorted({s.id for s in seen})
    if malformed:
        pack.problem(rel, "%d rows have a different number of fields from the header."
                     % malformed, "Open the file in a text editor and check its delimiter.")
    if bad_time:
        pack.problem(rel, "%d of %d rows have an unreadable timestamp and were not used."
                     % (bad_time, len(body)),
                     "Set TIME_FORMAT in config.py to the timestamp format of this file.")
    if not channel_idx:
        pack.problem(rel, "No measurement columns recognised.",
                     "Add the headers to COLUMN_MAP in config.py.")
    return info


def _override(cfg, st):
    for k, v in cfg.STATION_OVERRIDES.items():
        if norm_station(k) == st.key:
            return v
    return {}


def _finalize_station(pack, st, cfg):
    ov = _override(cfg, st)
    meta = st.meta or {}
    # --- time zone: only explicit sources, never a guess
    need = [r for r in st.raw if not r[1] and not r[2]]
    tz = None
    labels = set()
    if any(r[1] for r in st.raw):
        labels.add("UTC offset written in timestamps")
    if any(r[2] and not r[1] for r in st.raw):
        labels.add("UTC (stated in column header)")
    if need:
        for text, src in ((ov.get("TIMEZONE"), "config STATION_OVERRIDES"),
                          (meta.get("timezone"), "metadata"),
                          (cfg.TIMEZONE, "config TIMEZONE")):
            if text:
                tz, why = resolve_timezone(text)
                if tz is None:
                    pack.problem(st.id, "Time zone from %s cannot be used: %s." % (src, why),
                                 "Use a fixed offset such as \"+00:00\" in config.py.",
                                 station=st.key)
                else:
                    labels.add("%s (%s)" % (text, src))
                break
        if tz is None:
            pack.problem(st.id, "%d readings have timestamps without a time zone and no "
                         "time zone is confirmed, so they cannot be placed in UTC."
                         % len(need),
                         "Find the time zone in the pack's documentation, then set "
                         "TIMEZONE in config.py (or STATION_OVERRIDES for this station).",
                         station=st.key)
            st.not_assessable_reason = "time zone of the readings not confirmed"
            st.tz_label = "NOT CONFIRMED"
            st.raw = []
            return
    st.tz_label = "; ".join(sorted(labels)) or "-"
    for dt, aware, header_utc, values in st.raw:
        if aware:
            utc = dt.astimezone(timezone.utc).replace(tzinfo=None)
        elif header_utc:
            utc = dt
        else:
            utc = dt.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
        st.rows.append((utc, values))
    st.raw = []
    st.rows.sort(key=lambda r: r[0])
    st.assessable = bool(st.rows)
    if not st.rows:
        st.not_assessable_reason = "no readings with a readable timestamp"

    # --- units: header first, then config; never guessed
    for ch, info in st.channels.items():
        if not info["unit"]:
            unit = ov.get("UNITS", {}).get(ch) or cfg.UNITS.get(ch)
            if unit:
                info["unit"], info["unit_source"] = unit, "config.py"
        if info["unit"] and info["unit"] not in cfg.ALLOWED_UNITS.get(ch, []):
            pack.problem(st.id, "Unit '%s' is not a known unit for %s ('%s')."
                         % (info["unit"], LABELS[ch], info["column"]),
                         "Use one of %s in UNITS in config.py." % cfg.ALLOWED_UNITS.get(ch),
                         station=st.key)
            info["unit"], info["unit_source"] = None, ""
        if not info["unit"]:
            pack.problem(st.id, "Unit of %s ('%s') is not stated; range, spike and "
                         "cross-station checks for it are skipped."
                         % (LABELS[ch], info["column"]),
                         "If the pack documents it, set UNITS = {\"%s\": \"...\"} in config.py."
                         % ch, station=st.key)

    # --- rain mode
    if "rain" in st.channels:
        hints = st.channels["rain"]["hints"]
        for value, src in (("cumulative" if "cumulative" in hints else
                            "interval" if "interval" in hints else None, "column header"),
                           (ov.get("RAIN_MODE"), "config STATION_OVERRIDES"),
                           (meta.get("rain_mode"), "metadata"),
                           (cfg.RAIN_MODE, "config RAIN_MODE")):
            if value:
                value = str(value).strip().lower()  # "Interval" and "interval" both work
                if value in ("interval", "cumulative"):
                    st.rain_mode, st.rain_mode_source = value, src
                else:
                    pack.problem(st.id, "Rain mode '%s' from %s is not 'interval' or "
                                 "'cumulative'." % (value, src), station=st.key)
                break
        if not st.rain_mode:
            pack.problem(st.id, "Not confirmed whether rain ('%s') is an interval amount "
                         "or a cumulative counter; rain checks are skipped."
                         % st.channels["rain"]["column"],
                         "Set RAIN_MODE = \"interval\" or \"cumulative\" in config.py "
                         "once the pack's documentation confirms it.", station=st.key)

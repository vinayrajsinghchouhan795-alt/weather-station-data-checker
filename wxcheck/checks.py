"""Data checks. Rule findings are clear-cut; candidates are leads that need a human.

Every finding is one incident: consecutive affected readings are grouped.
Nothing here modifies the input data.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import mean, median

from .load import LABELS, MEASUREMENTS
from .util import fmt_num, fmt_utc, human_duration, stable_id

BASE_UNIT = {"temperature": "degC", "humidity": "%", "pressure": "hPa",
             "wind_speed": "m/s", "wind_gust": "m/s", "wind_direction": "deg",
             "rain": "mm", "sunlight": "W/m2"}
UNIT_TEXT = {"degC": "°C", "degF": "°F", "%": "%", "deg": "°"}
_CONVERT = {
    "degF": lambda v: (v - 32.0) * 5.0 / 9.0, "K": lambda v: v - 273.15,
    "kPa": lambda v: v * 10.0, "Pa": lambda v: v / 100.0,
    "inHg": lambda v: v * 33.8639, "mmHg": lambda v: v * 1.33322,
    "km/h": lambda v: v / 3.6, "mph": lambda v: v * 0.44704,
    "kt": lambda v: v * 0.514444, "in": lambda v: v * 25.4,
}


def to_base(channel, unit, v):
    """Convert to the channel's base unit; None if not convertible (or unknown unit)."""
    if unit is None:
        return None
    if unit == BASE_UNIT.get(channel):
        return v
    if channel == "sunlight":
        return None  # lux cannot be converted to W/m2
    fn = _CONVERT.get(unit)
    return fn(v) if fn else None


def u(unit):
    return UNIT_TEXT.get(unit, unit or "")


class Finding:
    def __init__(self, station, channel, start, end, issue, action, note, kind,
                 evidence=""):
        self.station_id, self.channel = station, channel
        self.start, self.end = start, end
        self.issue, self.action, self.note = issue, action, note
        self.kind = kind            # "rule" or "candidate"
        self.evidence = evidence    # extra detail for the local review page
        self.id = stable_id(kind, station, channel, issue, fmt_utc(start), fmt_utc(end))


class StationResult:
    def __init__(self, st):
        self.station = st
        self.findings = []
        self.skipped = []            # (what, why)
        self.interval = None         # timedelta
        self.expected = self.present = 0
        self.first = self.last = None
        self.daily = defaultdict(lambda: defaultdict(list))  # channel -> date -> [base values]
        self.channel_status = {}     # channel -> "checked" | "partly checked: ..." | "not assessed: ..."


def _parse_num(text, cfg):
    s = (text or "").strip()
    if s.lower() in cfg._missing or s in cfg.MISSING_SENTINELS:
        return "missing", None
    if cfg.DECIMAL_COMMA:
        s = s.replace(".", "").replace(",", ".") if s.count(",") == 1 else s
    try:
        v = float(s)
    except ValueError:
        return "bad", None
    if v != v or v in (float("inf"), float("-inf")):
        return "bad", None
    return "ok", v


def group_indices(idxs, ts, interval, merge_within):
    """Group sorted reading positions into incidents."""
    groups = []
    for i in sorted(idxs):
        if groups:
            j = groups[-1][-1]
            close = i - j <= merge_within + 1
            if interval is not None:
                close = close and (ts[i] - ts[j]) <= interval * (merge_within + 1) * 1.5
            if close:
                groups[-1].append(i)
                continue
        groups.append([i])
    return groups


def _detect_interval(ts, cfg):
    diffs = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    if not diffs:
        return None
    step, count = Counter(diffs).most_common(1)[0]
    return step if count / len(diffs) >= cfg.REGULAR_INTERVAL_MIN_SHARE else None


def analyse_station(st, cfg):
    res = StationResult(st)
    if not st.assessable:
        return res
    sid = st.id
    add = res.findings.append
    by_ts = defaultdict(list)
    for t, values in st.rows:
        by_ts[t].append(values)
    ts = sorted(by_ts)
    res.first, res.last = ts[0], ts[-1]
    res.interval = iv = _detect_interval(ts, cfg)
    if iv is None:
        res.skipped.append(("gap check", "readings are not at a regular interval"))
        res.expected = res.present = len(ts)
    else:
        res.expected = int((ts[-1] - ts[0]) / iv) + 1
        res.present = len(ts)
    ivmin = iv.total_seconds() / 60 if iv else None
    merge = cfg.MERGE_WITHIN_READINGS

    # ---- gaps (rule): missing stretches in a regular series
    if iv is not None:
        for a, b in zip(ts, ts[1:]):
            missing = int(round((b - a) / iv)) - 1
            if (b - a) > iv * 1.5 and missing >= cfg.GAP_MIN_MISSING_READINGS:
                add(Finding(sid, "all", a + iv, b - iv, "missing_readings", "exclude",
                            "No readings for %d expected %g-minute intervals between %s "
                            "and %s UTC (%s)." % (missing, ivmin, fmt_utc(a), fmt_utc(b),
                                                 human_duration(missing * ivmin)), "rule"))

    # ---- per channel status arrays
    series = {}
    identical_dups, conflicts = [], defaultdict(list)
    for ch in st.channels:
        series[ch] = []
    for i, t in enumerate(ts):
        rows = by_ts[t]
        if len(rows) > 1 and all(r == rows[0] for r in rows[1:]):
            identical_dups.append(i)
        for ch in st.channels:
            parsed = [_parse_num(r.get(ch, ""), cfg) for r in rows]
            oks = sorted({v for s, v in parsed if s == "ok"})
            if len(oks) > 1:
                series[ch].append(("conflict", None, oks))
                conflicts[ch].append(i)
            elif oks:
                series[ch].append(("ok", oks[0], None))
            elif any(s == "bad" for s, _ in parsed):
                series[ch].append(("bad", None, [r.get(ch, "") for r in rows]))
            else:
                series[ch].append(("missing", None, None))

    # ---- duplicates (rule)
    for g in group_indices(identical_dups, ts, iv, merge):
        copies = len(by_ts[ts[g[0]]])
        add(Finding(sid, "all", ts[g[0]], ts[g[-1]], "duplicate_timestamps", "correct",
                    "%d timestamp(s) appear %d times with identical values; correction: "
                    "keep one copy of each duplicated reading and drop the others."
                    % (len(g), copies), "rule"))
    for ch, idxs in conflicts.items():
        col = st.channels[ch]["column"]
        for g in group_indices(idxs, ts, iv, merge):
            vals = series[ch][g[0]][2]
            add(Finding(sid, col, ts[g[0]], ts[g[-1]], "conflicting_readings", "exclude",
                        "%d timestamp(s) carry different %s values for the same time "
                        "(e.g. %s at %s UTC)." % (len(g), col, " vs ".join(fmt_num(v) for v in vals[:3]),
                                                 fmt_utc(ts[g[0]])), "rule"))

    for ch, info in st.channels.items():
        col, unit = info["column"], info["unit"]
        s = series[ch]
        n_ok = sum(1 for x in s if x[0] == "ok")
        n_bad = sum(1 for x in s if x[0] == "bad")
        if n_ok + n_bad == 0:
            st.unusable_channels[ch] = "column is empty"
        elif n_bad / float(n_ok + n_bad) > cfg.NON_NUMERIC_COLUMN_SHARE:
            st.unusable_channels[ch] = "most values are not numbers (check COLUMN_MAP / DECIMAL_COMMA)"
        if ch in st.unusable_channels:
            res.channel_status[ch] = "not assessed: " + st.unusable_channels[ch]
            continue
        notes = []
        # missing cells (rule)
        miss = [i for i, x in enumerate(s) if x[0] == "missing"]
        for g in group_indices(miss, ts, iv, merge):
            span = g[-1] - g[0] + 1
            add(Finding(sid, col, ts[g[0]], ts[g[-1]], "missing_values", "exclude",
                        "%s is blank in %d of %d readings from %s to %s UTC."
                        % (col, len(g), span, fmt_utc(ts[g[0]]), fmt_utc(ts[g[-1]])), "rule"))
        bad = [i for i, x in enumerate(s) if x[0] == "bad"]
        for g in group_indices(bad, ts, iv, merge):
            sample = (s[g[0]][2] or [""])[0]
            add(Finding(sid, col, ts[g[0]], ts[g[-1]], "unreadable_values", "exclude",
                        "%d reading(s) of %s are not numbers (first: %r at %s UTC)."
                        % (len(g), col, sample[:20], fmt_utc(ts[g[0]])), "rule"))
        base = [to_base(ch, unit, x[1]) if x[0] == "ok" else None for x in s]

        # plausible range (rule) - only with a confirmed unit
        if unit is None:
            notes.append("range not checked (unit not confirmed)")
            res.skipped.append(("%s range/spike/network checks" % col, "unit not confirmed"))
        elif not (ch == "rain" and st.rain_mode is None):
            lo, hi = cfg.SUNLIGHT_LUX_RANGE if (ch == "sunlight" and unit == "lux") \
                else cfg.PLAUSIBLE_RANGE[ch]
            vals = [x[1] if unit == "lux" else b for x, b in zip(s, base)]
            out = [i for i, v in enumerate(vals) if v is not None and
                   ((lo is not None and v < lo) or (hi is not None and v > hi))]
            shown_unit = "lux" if unit == "lux" else BASE_UNIT[ch]
            for g in group_indices(out, ts, iv, merge):
                raw = [s[i][1] for i in g]
                limit = "%s to %s %s" % (fmt_num(lo) if lo is not None else "-inf",
                                         fmt_num(hi) if hi is not None else "+inf", u(shown_unit))
                add(Finding(sid, col, ts[g[0]], ts[g[-1]], "out_of_range", "exclude",
                            "%s read %s to %s %s in %d of %d readings, outside the plausible "
                            "range %s." % (col, fmt_num(min(raw)), fmt_num(max(raw)), u(unit),
                                          len(g), g[-1] - g[0] + 1, limit), "rule"))

        # rain (needs confirmed mode)
        if ch == "rain":
            if st.rain_mode is None:
                notes.append("rain not assessed (interval vs cumulative not confirmed)")
                res.skipped.append(("rain checks", "interval/cumulative not confirmed"))
            elif st.rain_mode == "cumulative":
                drops = [i for i in range(1, len(s)) if base[i] is not None and
                         base[i - 1] is not None and base[i] < base[i - 1]]
                for g in group_indices(drops, ts, iv, 0):
                    i = g[0]
                    add(Finding(sid, col, ts[i], ts[g[-1]], "rain_counter_decrease", "exclude",
                                "Cumulative %s fell from %s to %s at %s UTC (counter reset or "
                                "fault)." % (col, fmt_num(s[i - 1][1]), fmt_num(s[i][1]),
                                             fmt_utc(ts[i])), "candidate",
                                "A reset can be normal after emptying/maintenance; check the log."))
            elif unit is not None:
                big = [i for i, b in enumerate(base) if b is not None and b > cfg.RAIN_INTERVAL_MAX_MM]
                for g in group_indices(big, ts, iv, merge):
                    add(Finding(sid, col, ts[g[0]], ts[g[-1]], "rain_implausibly_heavy",
                                "exclude", "%s exceeded %s mm in a single reading %d time(s), "
                                "max %s %s." % (col, fmt_num(cfg.RAIN_INTERVAL_MAX_MM), len(g),
                                                fmt_num(max(s[i][1] for i in g)), u(unit)),
                                "candidate", "Compare with neighbouring stations."))

        # stuck values (candidate) - equality only, no unit needed
        rule = cfg.STUCK.get(ch)
        if rule and iv is not None:
            need = timedelta(hours=rule["hours"])
            ignore = rule.get("ignore_abs_below")
            run = []
            for i in range(len(s) + 1):
                cont = (i < len(s) and s[i][0] == "ok" and run and s[i][1] == s[run[-1]][1]
                        and ts[i] - ts[run[-1]] <= iv * 1.5)
                if cont:
                    run.append(i)
                    continue
                if run and (ts[run[-1]] - ts[run[0]] + iv) >= need and \
                        not (ignore is not None and abs(s[run[0]][1]) < ignore):
                    add(Finding(sid, col, ts[run[0]], ts[run[-1]], "repeated_value", "exclude",
                                "%s stayed at exactly %s %s for %d consecutive readings (%s)."
                                % (col, fmt_num(s[run[0]][1]), u(unit), len(run),
                                   human_duration(len(run) * ivmin)), "candidate",
                                "A frozen sensor or logger repeats its last value; calm, fog or "
                                "steady weather can also do this."))
                run = [i] if i < len(s) and s[i][0] == "ok" else []

        # spikes (candidate) - needs base units
        thr = cfg.SPIKE.get(ch)
        if thr and unit is not None and iv is not None:
            spikes = []
            for i in range(1, len(s) - 1):
                a, b, c = base[i - 1], base[i], base[i + 1]
                if None in (a, b, c) or ts[i + 1] - ts[i - 1] > iv * 2.5:
                    continue
                if abs(b - a) > thr and abs(c - b) > thr and (b - a) * (c - b) < 0:
                    spikes.append(i)
            for g in group_indices(spikes, ts, iv, merge):
                i = g[0]
                add(Finding(sid, col, ts[g[0]], ts[g[-1]], "spike", "exclude",
                            "%s jumped to %s %s at %s UTC and straight back (neighbours %s and "
                            "%s)." % (col, fmt_num(s[i][1]), u(unit), fmt_utc(ts[i]),
                                      fmt_num(s[i - 1][1]), fmt_num(s[i + 1][1])), "candidate"))

        # daily values for cross-station comparison
        if unit is not None and not (ch == "rain" and st.rain_mode is None):
            prev = None
            for i, x in enumerate(s):
                b = base[i] if unit != "lux" else x[1]
                if ch == "rain" and st.rain_mode == "cumulative":
                    amount = None
                    if b is not None and prev is not None and b >= prev[1] and \
                            iv is not None and ts[i] - ts[prev[0]] <= iv * 1.5:
                        amount = b - prev[1]
                    prev = (i, b) if b is not None else None
                    b = amount
                if b is not None:
                    res.daily[ch][ts[i].date()].append(b)
        res.channel_status[ch] = "checked" if not notes else "partly checked: " + "; ".join(notes)
    return res


def network_checks(results, pack, cfg):
    """Cross-station leads, start/end coverage, metadata consistency."""
    out = []
    cs = cfg.CROSS_STATION
    ok = [r for r in results if r.station.assessable and r.interval is not None]
    # ---- coverage at the start/end of the network period (candidate)
    if len(ok) >= 2:
        net_start = min(r.first for r in ok)
        net_end = max(r.last for r in ok)
        for r in ok:
            sid, iv = r.station.id, r.interval
            if r.first - net_start >= iv:
                out.append(Finding(sid, "all", net_start, r.first - iv, "no_readings_at_start",
                                   "exclude", "No readings before %s UTC although other stations "
                                   "report from %s UTC." % (fmt_utc(r.first), fmt_utc(net_start)),
                                   "candidate", "May simply be a later installation date."))
            if net_end - r.last >= iv:
                out.append(Finding(sid, "all", r.last + iv, net_end, "no_readings_at_end",
                                   "exclude", "No readings after %s UTC although other stations "
                                   "report until %s UTC." % (fmt_utc(r.last), fmt_utc(net_end)),
                                   "candidate"))
    # ---- cross-station daily comparison (candidates)
    def day_stat(r, ch, day, fn):
        vals = r.daily[ch].get(day, [])
        expected = timedelta(days=1) / r.interval
        if len(vals) < cs["min_day_coverage"] * expected:
            return None
        return fn(vals)

    rules = [
        ("temperature", mean, "daily_mean_differs_from_network",
         lambda v, o: abs(v - o) > cs["temperature_mean_diff"], cs["min_consecutive_days"],
         "Daily mean %s differed from the median of %d other stations by %s %s."),
        ("humidity", mean, "daily_mean_differs_from_network",
         lambda v, o: abs(v - o) > cs["humidity_mean_diff"], cs["min_consecutive_days"],
         "Daily mean %s differed from the median of %d other stations by %s %s."),
        ("rain", sum, "dry_while_network_wet",
         lambda v, o: v <= cs["rain_dry_max_mm"] and o >= cs["rain_network_wet_mm"], 1,
         "%s total was at most %s mm while the median of %d other stations was %s mm."),
        ("sunlight", max, "low_sunlight_vs_network",
         lambda v, o: o >= cs["sunlight_network_min_wm2"] and v < cs["sunlight_max_ratio"] * o,
         cs["min_consecutive_days"],
         "Daily peak %s was %s of the median peak of %d other stations."),
    ]
    for ch, fn, issue, test, min_days, template in rules:
        members = [r for r in ok if ch in r.daily and
                   (ch != "sunlight" or r.station.channels[ch]["unit"] == "W/m2")]
        if len(members) < cs["min_other_stations"] + 1:
            continue
        days = sorted({d for r in members for d in r.daily[ch]})
        for r in members:
            hits = []
            for day in days:
                v = day_stat(r, ch, day, fn)
                others = [x for x in (day_stat(o, ch, day, fn) for o in members if o is not r)
                          if x is not None]
                if v is None or len(others) < cs["min_other_stations"]:
                    continue
                med = median(others)
                if test(v, med):
                    hits.append((day, v, med, len(others)))
            groups = []
            for h in hits:
                if groups and (h[0] - groups[-1][-1][0]).days == 1:
                    groups[-1].append(h)
                else:
                    groups.append([h])
            col = r.station.channels[ch]["column"]
            for g in groups:
                if len(g) < min_days:
                    continue
                start = _day_start(g[0][0])
                end = _day_start(g[-1][0]) + timedelta(days=1) - r.interval
                n_other = min(h[3] for h in g)
                if ch == "rain":
                    note = template % (col, fmt_num(cs["rain_dry_max_mm"]), n_other,
                                       "/".join(fmt_num(round(h[2], 1)) for h in g[:4]))
                elif ch == "sunlight":
                    note = template % (col, "%d%%-%d%%" % (min(100 * h[1] / h[2] for h in g),
                                                         max(100 * h[1] / h[2] for h in g)), n_other)
                else:
                    diffs = [h[1] - h[2] for h in g]
                    note = template % (col, n_other, "%+.1f to %+.1f" % (min(diffs), max(diffs)),
                                       u(BASE_UNIT[ch]))
                note = note[:-1] + " on %d day(s)." % len(g)
                out.append(Finding(r.station.id, col, start, end, issue, "exclude", note,
                                   "candidate", "A lead only: siting, elevation, shade or local "
                                   "showers can explain differences."))
    # ---- metadata consistency
    if pack.metadata_files and ok:
        net_start, net_end = min(r.first for r in ok), max(r.last for r in ok)
        for r in results:
            st = r.station
            if st.assessable and st.meta is None:
                out.append(Finding(st.id, "metadata", r.first, r.last, "not_in_metadata", "keep",
                                   "Station %s has readings but no entry in the station metadata."
                                   % st.id, "candidate"))
            if not st.assessable and st.meta is not None and not st.files:
                out.append(Finding(st.id, "all", net_start, net_end, "no_readings", "exclude",
                                   "Station %s is listed in the metadata but no weather readings "
                                   "file was found for it." % st.id, "rule"))
    return out


def _day_start(d):
    from datetime import datetime
    return datetime(d.year, d.month, d.day)


def prepare(cfg):
    cfg._missing = {t.lower() for t in cfg.MISSING_TOKENS}
    return cfg

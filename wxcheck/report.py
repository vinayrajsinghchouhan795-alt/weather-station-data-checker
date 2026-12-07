"""report.html (for the coordinator, A4) and review/review.html (local, for the analyst).

Every piece of text inserted into HTML goes through esc(). No raw GPS
sentences and no raw weather tables are ever written to report.html.
"""
from collections import defaultdict
from datetime import datetime
from html import escape

from .load import LABELS
from .util import norm_station, parse_utc_text

MAX_PERIODS_LISTED = 3


def esc(x):
    return escape("" if x is None else str(x), quote=True)


def _d(dt, with_time=True):
    return dt.strftime("%d %b %H:%M" if with_time else "%d %b").lstrip("0")


def _period(a, b):
    if a == b:
        return _d(a)
    if a.date() == b.date():
        return "%s–%s" % (_d(a), b.strftime("%H:%M"))
    return "%s – %s" % (_d(a), _d(b))


def _channel_label(st, channel):
    if channel == "all":
        return "all measurements"
    if channel == "metadata":
        return "station details"
    for ch, info in st.channels.items():
        if info["column"] == channel:
            return "%s (%s)" % (LABELS[ch], channel) if LABELS[ch] != channel else channel
    return channel


def station_rows(ctx):
    """Plain-language status per station, derived only from final flags and coverage."""
    by_station = defaultdict(list)
    for f in ctx["flags"]:
        by_station[norm_station(f["station_id"])].append(f)
    rows = []
    for res in ctx["results"]:
        st = res.station
        flags = by_station.get(st.key, [])
        item = {"id": st.id, "station": st, "res": res, "leave_out": [], "fix": [],
                "keep": [], "limits": []}
        if not st.assessable:
            item["status"], item["level"] = "Insufficient data to assess", "none"
            item["limits"].append(st.not_assessable_reason or "no readable readings")
            rows.append(item)
            continue
        for ch, why in st.unusable_channels.items():
            item["limits"].append("%s not assessed: %s" % (LABELS[ch], why))
        for what, why in res.skipped:
            item["limits"].append("%s not done: %s" % (what, why))
        groups = defaultdict(list)
        for f in flags:
            groups[(f["action"], f["channel"])].append(f)
        for (action, channel), fs in sorted(groups.items(), key=lambda kv: kv[0][1] != "all"):
            periods = sorted((parse_utc_text(f["start_utc"]), parse_utc_text(f["end_utc"])) for f in fs)
            label = _channel_label(st, channel)
            if len(periods) <= MAX_PERIODS_LISTED:
                text = "; ".join(_period(a, b) for a, b in periods)
            else:
                hours = sum((b - a).total_seconds() / 3600.0 for a, b in periods)
                text = "%d periods between %s and %s (about %.0f h in total) – all listed in flags.csv" % (
                    len(periods), _d(periods[0][0], False), _d(periods[-1][1], False), hours)
            target = {"exclude": "leave_out", "correct": "fix", "keep": "keep"}[action]
            item[target].append((label, text))
        if item["leave_out"] or item["fix"]:
            item["status"], item["level"] = "Use, leaving out the listed periods", "partial"
        elif item["limits"]:
            item["status"], item["level"] = "No issue found by the checks performed (not all checks possible)", "limited"
        else:
            item["status"], item["level"] = "No issue found by the checks performed", "ok"
        rows.append(item)
    rows.sort(key=lambda r: r["id"])
    return rows


def draft_reasons(ctx):
    reasons = []
    rec = ctx["recommendation"]
    if not (rec["station"] and rec["first_check"] and rec["reason"]):
        reasons.append("technician recommendation not entered (review/recommendation.ini)")
    if ctx["review"]["pending"]:
        reasons.append("%d possible issue(s) not yet reviewed" % len(ctx["review"]["pending"]))
    if ctx["review"]["invalid"]:
        reasons.append("%d review row(s) invalid" % len(ctx["review"]["invalid"]))
    if ctx["rec_error"]:
        reasons.append("recommendation file could not be read")
    return reasons


CSS = """
:root{--ink:#1b1f24;--muted:#555d66;--line:#c9ced4;--ok:#1e6b3a;--warn:#8a5a00;--bad:#a1261b;--bg:#ffffff;--soft:#f3f5f7}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:10.5pt/1.4 Georgia,"Times New Roman",serif;font-variant-numeric:lining-nums tabular-nums}
main{max-width:190mm;margin:0 auto;padding:10mm 8mm}
h1{font:600 16pt/1.2 Arial,Helvetica,sans-serif;margin:0 0 2mm}
h2{font:600 11.5pt/1.25 Arial,Helvetica,sans-serif;margin:4mm 0 1.5mm}
p{margin:0 0 1.5mm}
.meta{color:var(--muted);font-size:9pt}
.draft{border:2px solid var(--bad);color:var(--bad);font:700 10pt Arial,sans-serif;padding:2mm 3mm;margin-bottom:3mm}
.answer{border-left:3px solid var(--ink);padding:0 0 0 3mm;margin:2mm 0 3mm}
.answer ul{margin:0;padding-left:5mm}
.rec dt{font:600 9.5pt Arial,sans-serif;float:left;width:28mm;clear:left}
.rec dd{margin:0 0 1mm 30mm}
.missing{color:var(--bad);font-style:italic}
table{width:100%;border-collapse:collapse;font-size:9.5pt;margin-top:1mm}
th,td{border-bottom:1px solid var(--line);padding:1.2mm 1.5mm;text-align:left;vertical-align:top}
th{font:600 9pt Arial,sans-serif;background:var(--soft)}
tr{break-inside:avoid;page-break-inside:avoid}
.lvl{font:600 9pt Arial,sans-serif;white-space:nowrap}
.ok{color:var(--ok)}.limited{color:var(--warn)}.partial{color:var(--warn)}.none{color:var(--bad)}
.small{font-size:9pt;color:var(--muted)}
ul.tight{margin:0;padding-left:4.5mm}
footer{margin-top:3mm;font-size:9pt;color:var(--muted)}
@page{size:A4;margin:11mm 12mm}
@media print{main{max-width:none;padding:0}body{font-size:10pt}.draft{-webkit-print-color-adjust:exact;print-color-adjust:exact}h2{break-after:avoid}}
"""


def render_report(ctx):
    rows = station_rows(ctx)
    reasons = draft_reasons(ctx)
    rec = ctx["recommendation"]
    out = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>Weather station data check</title><style>%s</style></head><body><main>' % CSS]
    if reasons:
        out.append('<div class="draft">DRAFT – not final: %s.</div>' % esc("; ".join(reasons)))
    starts = [r.first for r in ctx["results"] if r.first]
    ends = [r.last for r in ctx["results"] if r.last]
    period = ("%s to %s UTC" % (starts and min(starts).strftime("%d %b %Y"),
                                ends and max(ends).strftime("%d %b %Y"))) if starts else "no readable period"
    out.append("<h1>Weather station network – data check</h1>")
    out.append('<p class="meta">Readings %s · %d station(s) · generated %s · full detail in '
               'flags.csv (%d row(s)). All times are UTC.</p>'
               % (esc(period), len(rows), esc(ctx["generated"]), len(ctx["flags"])))

    # ---- Q1
    ok = [r["id"] for r in rows if r["level"] == "ok"]
    limited = [r for r in rows if r["level"] == "limited"]
    partial = [r for r in rows if r["level"] == "partial"]
    none = [r for r in rows if r["level"] == "none"]
    out.append('<h2>1. Which data can you use for the spring climate summary?</h2><div class="answer"><ul>')
    if ok:
        out.append("<li><b>Use as they are:</b> %s – no issue found by the checks performed.</li>"
                   % esc(", ".join(ok)))
    if limited:
        out.append("<li><b>Use, but some checks were not possible:</b> %s – see the last column.</li>"
                   % esc(", ".join(r["id"] for r in limited)))
    if partial:
        parts = ["%s (%s)" % (r["id"], ", ".join(sorted({lab for lab, _ in r["leave_out"] + r["fix"]})))
                 for r in partial]
        out.append("<li><b>Use after leaving out the periods in the table:</b> %s. "
                   "Everything not listed for these stations can be used.</li>" % esc("; ".join(parts)))
    if none:
        out.append("<li><b>Insufficient data to assess – do not use yet:</b> %s.</li>"
                   % esc("; ".join("%s (%s)" % (r["id"], r["limits"][0]) for r in none)))
    if not rows:
        out.append("<li><b>No station data could be read.</b> Nothing can be recommended for use.</li>")
    if ctx["pack"].unreadable:
        out.append("<li><b>%d input file(s) could not be read</b>, so the affected stations are not "
                   "shown as healthy.</li>" % len(ctx["pack"].unreadable))
    if ctx["review"]["pending"]:
        out.append('<li class="missing">%d possible issue(s) still await the analyst\'s review and '
                   'are not included above.</li>' % len(ctx["review"]["pending"]))
    out.append("</ul></div>")

    # ---- Q2
    out.append('<h2>2. Where should the volunteer technician spend one hour next week?</h2>'
               '<div class="answer"><dl class="rec">')
    for key, label in (("station", "Station"), ("first_check", "Check first"),
                       ("reason", "Why"), ("runner_up", "Runner-up")):
        val = rec.get(key, "")
        if val:
            out.append("<dt>%s</dt><dd>%s</dd>" % (label, esc(val)))
        elif key != "runner_up":
            out.append('<dt>%s</dt><dd class="missing">To be completed by the analyst.</dd>' % label)
    out.append("</dl></div>")

    # ---- station table
    out.append("<h2>Station by station</h2><table><thead><tr><th>Station</th><th>Can I use it?</th>"
               "<th>Leave out / fix (UTC)</th><th>Readings present</th></tr></thead><tbody>")
    for r in rows:
        res = r["res"]
        cells = []
        for label, text in r["leave_out"]:
            cells.append("<li><b>%s:</b> %s</li>" % (esc(label), esc(text)))
        for label, text in r["fix"]:
            cells.append("<li><b>%s – correct before use:</b> %s (correction in flags.csv)</li>"
                         % (esc(label), esc(text)))
        for label, text in r["keep"]:
            cells.append('<li class="small">%s: checked, judged genuine (%s)</li>' % (esc(label), esc(text)))
        for lim in r["limits"][:4]:
            cells.append('<li class="small">%s</li>' % esc(lim))
        if len(r["limits"]) > 4:
            cells.append('<li class="small">+%d more limitation(s) – see review/review.html</li>'
                         % (len(r["limits"]) - 4))
        cov = ("%d%%" % round(100.0 * res.present / res.expected)) if res.expected else "–"
        out.append('<tr><td><b>%s</b></td><td class="lvl %s">%s</td><td><ul class="tight">%s</ul></td>'
                   '<td>%s</td></tr>' % (esc(r["id"]), r["level"], esc(r["status"]),
                                         "".join(cells) or "–", esc(cov)))
    out.append("</tbody></table>")

    # ---- method
    rv = ctx["review"]
    out.append('<footer><b>How this was checked.</b> Rule checks: gaps in the 10-minute record '
               '(or whatever regular interval each station uses), repeated or conflicting readings at '
               'the same time, blank or non-numeric values, and physically impossible values (only where '
               'the unit is stated). Possible issues reviewed by the analyst: values stuck for hours, '
               'one-reading spikes, large differences from the other stations, and GPS log quality. '
               'Zero rain on dry days and zero sunlight at night are normal and are not flagged. '
               '“No issue found by the checks performed” is not a guarantee; “insufficient data to assess” '
               'means the checks could not run. Review: %d finding(s) in flags.csv, %d dismissed, %d '
               'awaiting review.' % (len(ctx["flags"]), len(rv["dismissed"]), len(rv["pending"])))
    if rv["stale"]:
        out.append(" %d reviewed finding(s) were not re-detected on this run." % len(rv["stale"]))
    out.append("</footer></main></body></html>")
    return "".join(out)


# ----------------------------------------------------------------- local review page
def render_review(ctx):
    from .maintenance import related
    pack, rows = ctx["pack"], ctx["decision_rows"]
    days = ctx["cfg"].MAINTENANCE_CONTEXT_DAYS
    out = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Local review page</title>',
           '<style>body{font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif;margin:20px;color:#1b1f24;'
           'background:#fff}table{border-collapse:collapse;width:100%;margin:6px 0 18px}td,th{border:1px solid '
           '#ccd;padding:4px 6px;text-align:left;vertical-align:top}th{background:#eef1f4}.p{background:#fff7e0}'
           '.bad{color:#a1261b}pre{white-space:pre-wrap;margin:0;font:13px Consolas,monospace}'
           'h2{margin-top:28px}.note{color:#555}</style></head><body>',
           '<h1>Local review page – private, do not submit</h1>',
           '<p class="note">Generated %s from %s. Decide each finding in <code>review/decisions.csv</code> '
           '(or run the checker with <code>--review</code>), then rerun. Maintenance notes are context only: '
           'a note never proves or disproves a fault.</p>' % (esc(ctx["generated"]), esc(pack.root))]
    rv = ctx["review"]
    out.append("<h2>Review status</h2><ul><li>%d pending</li><li>%d in flags.csv</li><li>%d dismissed</li>"
               "<li>%d invalid</li><li>%d decided but no longer detected</li></ul>"
               % (len(rv["pending"]), len(rv["flags"]), len(rv["dismissed"]), len(rv["invalid"]),
                  len(rv["stale"])))
    if rv["invalid"]:
        out.append('<table><tr><th>id</th><th>problem</th></tr>%s</table>' % "".join(
            '<tr><td>%s</td><td class="bad">%s</td></tr>' % (esc(r["id"]), esc(e)) for r, e in rv["invalid"]))

    evidence = {f.id: f.evidence for f in ctx["findings"]}
    out.append("<h2>All findings</h2><table><tr><th>id</th><th>kind</th><th>decision</th><th>station</th>"
               "<th>channel</th><th>start → end UTC</th><th>issue</th><th>action</th><th>evidence</th>"
               "<th>maintenance notes nearby</th></tr>")
    for r in rows:
        a, b = parse_utc_text(r["start_utc"]), parse_utc_text(r["end_utc"])
        notes = []
        if a and b:
            for e in related(ctx["maintenance"], norm_station(r["station_id"]), a, b, days):
                notes.append("<li>%s</li>" % esc(e["text"][:300]))
        pend = r["kind"] in ("candidate", "manual") and not r["decision"]
        out.append('<tr class="%s"><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s → %s</td>'
                   '<td>%s</td><td>%s</td><td>%s<br><span class="note">%s</span></td><td><ul>%s</ul></td></tr>'
                   % ("p" if pend else "", esc(r["id"]), esc(r["kind"]), esc(r["decision"] or
                      ("PENDING" if pend else "auto")), esc(r["station_id"]), esc(r["channel"]),
                      esc(r["start_utc"]), esc(r["end_utc"]), esc(r["issue"]), esc(r["action"]),
                      esc(r["note"]), esc(evidence.get(r["id"], "")), "".join(notes)))
    out.append("</table>")

    out.append("<h2>Station facts (to inform YOUR technician choice – the tool does not choose)</h2>"
               "<table><tr><th>station</th><th>time zone source</th><th>rain mode</th><th>interval</th>"
               "<th>readings present / expected</th><th>exclude rows</th><th>candidates pending</th>"
               "<th>maintenance entries</th></tr>")
    for res in sorted(ctx["results"], key=lambda r: r.station.id):
        st = res.station
        excl = sum(1 for f in rv["flags"] if norm_station(f["station_id"]) == st.key and f["action"] == "exclude")
        pend = sum(1 for r in rv["pending"] if norm_station(r["station_id"]) == st.key)
        maint = sum(1 for e in ctx["maintenance"] if st.key in e["stations"])
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s / %s</td><td>%d</td><td>%d</td>"
                   "<td>%d</td></tr>" % (esc(st.id), esc(st.tz_label or st.not_assessable_reason),
                                         esc("%s (%s)" % (st.rain_mode, st.rain_mode_source) if st.rain_mode
                                             else "not confirmed" if "rain" in st.channels else "–"),
                                         esc(res.interval or "–"), res.present, res.expected, excl, pend, maint))
    out.append("</table>")

    out.append("<h2>Problems and skipped checks</h2><table><tr><th>where</th><th>problem</th><th>how to fix</th></tr>")
    for p in pack.problems:
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (esc(p.where), esc(p.message), esc(p.fix)))
    out.append("</table>")

    out.append("<h2>GPS logs (counts only)</h2><table><tr><th>file</th><th>station</th><th>sentences</th>"
               "<th>checksum ok</th><th>checksum failed</th><th>no checksum</th><th>valid fixes</th>"
               "<th>distance to metadata</th><th>note</th></tr>")
    for g in ctx["gps"]:
        dist = g.get("distance_m")
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                   "<td>%s</td><td>%s</td></tr>" % tuple(esc(x) for x in (
                       g["file"], g["station"] if g.get("matched") else g["station"] + " (unmatched)",
                       g.get("sentences", "–"), g.get("ok", "–"), g.get("bad", "–"), g.get("absent", "–"),
                       g.get("fixes", "–"), "%.0f m" % dist if dist is not None else "–",
                       g.get("error") or g.get("note", ""))))
    out.append("</table>")

    out.append("<h2>Maintenance log, by station</h2>")
    names = {k: s.id for k, s in pack.stations.items()}
    groups = defaultdict(list)
    for e in ctx["maintenance"]:
        for k in (sorted(e["stations"]) or ["(no station named)"]):
            groups[k].append(e)
    if not pack.maintenance_files:
        out.append("<p class='bad'>No maintenance log found.</p>")
    for k in sorted(groups):
        out.append("<h3>%s</h3><table><tr><th>dates found</th><th>entry</th></tr>" % esc(names.get(k, k)))
        for e in groups[k]:
            out.append("<tr><td>%s</td><td><pre>%s</pre></td></tr>" % (
                esc(", ".join(d.isoformat() for d in e["dates"]) or "undated"), esc(e["text"])))
        out.append("</table>")
    out.append("</body></html>")
    return "".join(out)


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M")

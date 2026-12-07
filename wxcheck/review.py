"""Human review: decisions file, recommendation file, final flags.

review/decisions.csv   one row per finding; you fill in the `decision` column
review/recommendation.ini   your technician choice (never filled in by the tool)

decision values
  rule findings:      blank = included,  dismiss = left out,  revise = use your edited row
  candidate findings: blank = PENDING (not in flags.csv), accept, revise, dismiss
  manual rows:        add (row you verified by hand; leave id blank)
"""
import configparser
import csv
import os
import re
import shutil

from .util import fmt_utc, parse_utc_text, stable_id

FLAG_COLUMNS = ["station_id", "channel", "start_utc", "end_utc", "issue", "action", "note"]
DECISION_COLUMNS = ["id", "kind", "decision", "station_id", "channel", "start_utc",
                    "end_utc", "issue", "action", "note", "still_detected"]
ACTIONS = ("exclude", "correct", "keep")
RECOMMENDATION_TEMPLATE = """\
# YOUR technician recommendation. The checker never fills this in.
# Write each answer on one line after the = sign, save, and rerun the checker.
# The report stays marked DRAFT until station, first_check and reason are
# filled in AND no candidate in review/decisions.csv is still undecided.
[recommendation]
station =
first_check =
reason =
runner_up =
"""


def finding_row(f):
    return {"id": f.id, "kind": f.kind, "decision": "", "station_id": f.station_id,
            "channel": f.channel, "start_utc": fmt_utc(f.start), "end_utc": fmt_utc(f.end),
            "issue": f.issue, "action": f.action, "note": f.note, "still_detected": "yes"}


def load_decisions(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = []
        for r in csv.DictReader(fh):
            rows.append({c: (r.get(c) or "").strip() for c in DECISION_COLUMNS})
        return rows


def merge(findings, old_rows):
    """Keep every human decision; refresh undecided rows; drop undecided stale rows."""
    old = {r["id"]: r for r in old_rows if r["id"]}
    out, seen = [], set()
    for f in findings:
        if f.id in seen:
            continue
        seen.add(f.id)
        r = old.get(f.id)
        if r and r["decision"]:
            r = dict(r, kind=f.kind, still_detected="yes")
        else:
            r = finding_row(f)
        out.append(r)
    for r in old_rows:
        if r["id"] in seen:
            continue
        if r["kind"].lower() == "manual" or not r["id"]:
            r = dict(r, kind="manual", still_detected="-")
            if not r["id"]:
                r["id"] = "m-" + stable_id(r["station_id"], r["channel"], r["start_utc"],
                                           r["end_utc"], r["issue"], r["note"])
            out.append(r)
        elif r["decision"]:
            out.append(dict(r, still_detected="no"))
    return out


def write_decisions(path, rows):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=DECISION_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in DECISION_COLUMNS})


def _clean_note(text):
    return re.sub(r"\s+", " ", text or "").strip()


def validate(r, stations):
    """Return (flag_row, error). stations: key -> allowed channel names or None."""
    from .util import norm_station
    sid = r["station_id"].strip()
    if not sid:
        return None, "station_id is empty"
    key = norm_station(sid)
    if key not in stations:
        return None, "station '%s' is not in the data pack" % sid
    allowed = stations[key]
    ch = r["channel"].strip()
    if ch not in allowed:
        return None, "channel '%s' is not a column of %s (use one of: %s)" % (
            ch, sid, ", ".join(sorted(allowed)))
    a, b = parse_utc_text(r["start_utc"]), parse_utc_text(r["end_utc"])
    if a is None or b is None:
        return None, "times must look like YYYY-MM-DD HH:MM (Excel may have changed them)"
    if b < a:
        return None, "end_utc is before start_utc"
    action = r["action"].strip().lower()
    if action not in ACTIONS:
        return None, "action must be exclude, correct or keep"
    note = _clean_note(r["note"])
    if not note:
        return None, "note is empty"
    return {"station_id": sid, "channel": ch, "start_utc": fmt_utc(a), "end_utc": fmt_utc(b),
            "issue": r["issue"].strip() or "manual_finding", "action": action,
            "note": note}, None


def resolve(rows, stations):
    """Decide what goes into flags.csv. Returns a dict with flags and review status."""
    flags, pending, invalid, stale, dismissed = [], [], [], [], []
    for r in rows:
        d, kind = r["decision"].strip().lower(), r["kind"].strip().lower()
        if d == "dismiss":
            dismissed.append(r)
            continue
        if kind == "rule":
            include = d in ("", "accept", "revise")
        elif kind in ("candidate", "manual"):
            if d == "":
                pending.append(r)
                continue
            include = d in ("accept", "revise", "add")
        else:
            invalid.append((r, "kind must be rule, candidate or manual"))
            continue
        if not include:
            invalid.append((r, "decision must be blank, accept, revise, dismiss or add"))
            continue
        flag, err = validate(r, stations)
        if err:
            invalid.append((r, err))
            continue
        if r.get("still_detected") == "no":
            stale.append(r)
        flags.append(flag)
    flags.sort(key=lambda f: (f["station_id"], f["start_utc"], f["channel"], f["issue"]))
    return {"flags": flags, "pending": pending, "invalid": invalid, "stale": stale,
            "dismissed": dismissed}


def write_flags(path, flags):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(FLAG_COLUMNS)
        for f in flags:
            w.writerow([f[c] for c in FLAG_COLUMNS])


def load_recommendation(path):
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(RECOMMENDATION_TEMPLATE)
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(path, encoding="utf-8-sig")
        sec = cp["recommendation"] if cp.has_section("recommendation") else {}
        return {k: _clean_note(sec.get(k, "")) for k in
                ("station", "first_check", "reason", "runner_up")}, None
    except configparser.Error as exc:
        return {k: "" for k in ("station", "first_check", "reason", "runner_up")}, str(exc)


# ------------------------------------------------------------ interactive
def interactive(rows, context, ask=input, say=print):
    """Walk through undecided candidates. `context(row)` returns lines to show."""
    pending = [r for r in rows if r["kind"] in ("candidate", "manual") and not r["decision"]]
    say("\n%d finding(s) need your decision. Nothing is final until you rerun." % len(pending))
    for n, r in enumerate(pending, 1):
        say("\n[%d/%d] %s | %s | %s -> %s UTC | %s" % (n, len(pending), r["station_id"],
            r["channel"], r["start_utc"], r["end_utc"], r["issue"]))
        say("  evidence: " + r["note"])
        say("  suggested action: " + r["action"])
        for line in context(r):
            say("  " + line)
        while True:
            ans = ask("  [a]ccept / [r]evise / [d]ismiss / [s]kip / [q]uit: ").strip().lower()
            if ans in ("a", "r", "d", "s", "q"):
                break
        if ans == "q":
            break
        if ans == "a":
            r["decision"] = "accept"
        elif ans == "d":
            r["decision"] = "dismiss"
        elif ans == "r":
            _edit(r, ask, say)
            r["decision"] = "revise"
    while ask("\nAdd a finding you verified by hand? [y/N]: ").strip().lower() == "y":
        r = {c: "" for c in DECISION_COLUMNS}
        r.update(kind="manual", decision="add", still_detected="-")
        for field in ("station_id", "channel", "start_utc", "end_utc", "issue"):
            r[field] = ask("  %s: " % field).strip()
        _edit(r, ask, say, fields=("action", "note"))
        r["id"] = "m-" + stable_id(r["station_id"], r["channel"], r["start_utc"],
                                   r["end_utc"], r["issue"], r["note"])
        rows.append(r)
    return rows


def _edit(r, ask, say, fields=("action", "start_utc", "end_utc", "note")):
    for field in fields:
        while True:
            val = ask("  %s [%s]: " % (field, r[field])).strip()
            val = val or r[field]
            if field == "action" and val.lower() not in ACTIONS:
                say("  action must be exclude, correct or keep")
                continue
            if field.endswith("_utc") and parse_utc_text(val) is None:
                say("  use YYYY-MM-DD HH:MM (UTC)")
                continue
            if field == "note" and not val:
                say("  a one-sentence note with concrete evidence is required")
                continue
            r[field] = val.lower() if field == "action" else val
            break

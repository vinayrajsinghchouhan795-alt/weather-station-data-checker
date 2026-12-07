"""Weather-station data checker (offline, standard library only).

    py checker.py "C:\\path\\to\\data_pack"            check, write flags.csv + report.html
    py checker.py "C:\\path\\to\\data_pack" --inspect  show files/headers/mapping; writes nothing
    py checker.py "C:\\path\\to\\data_pack" --review   decide pending findings interactively

`python checker.py ...` works the same. Input files are only read, never written.
Outputs go to the current folder: flags.csv, report.html and review/ (local, private).
"""
import argparse
import os
import sys
import types

import config as user_config
from wxcheck import checks, gps, load, maintenance, report, review
from wxcheck.util import norm_station


def load_config(overrides=None):
    """Copy config.py settings into a fresh namespace (tests pass overrides)."""
    cfg = types.SimpleNamespace(**{k: v for k, v in vars(user_config).items() if k.isupper()})
    for k, v in (overrides or {}).items():
        setattr(cfg, k, v)
    return checks.prepare(cfg)


def analyse(pack_dir, cfg):
    pack = load.discover(pack_dir, cfg)
    results = [checks.analyse_station(st, cfg) for st in pack.stations.values()]
    findings = [f for r in results for f in r.findings]
    findings += checks.network_checks(results, pack, cfg)
    gps_summary, gps_findings = gps.analyse_gps(pack, results, cfg)
    findings += gps_findings
    entries = maintenance.parse_maintenance(pack)
    return pack, results, findings, gps_summary, entries


def allowed_channels(pack):
    return {k: {c["column"] for c in st.channels.values()} | {"all", "metadata"}
            for k, st in pack.stations.items()}


def run(pack_dir, out_dir=".", cfg=None, interactive=False, ask=input, say=print):
    """Full run. Returns the context dict (used by tests)."""
    cfg = cfg or load_config()
    pack, results, findings, gps_summary, entries = analyse(pack_dir, cfg)
    review_dir = os.path.join(out_dir, "review")
    os.makedirs(review_dir, exist_ok=True)
    dec_path = os.path.join(review_dir, "decisions.csv")
    rows = review.merge(findings, review.load_decisions(dec_path))
    if interactive:
        def context(r):
            from wxcheck.util import parse_utc_text
            a, b = parse_utc_text(r["start_utc"]), parse_utc_text(r["end_utc"])
            if not (a and b):
                return []
            rel = maintenance.related(entries, norm_station(r["station_id"]), a, b,
                                      cfg.MAINTENANCE_CONTEXT_DAYS)
            return ["maintenance note (context only): " + e["text"][:200] for e in rel[:5]]
        rows = review.interactive(rows, context, ask, say)
    review.write_decisions(dec_path, rows)
    resolved = review.resolve(rows, allowed_channels(pack))
    rec, rec_err = review.load_recommendation(os.path.join(review_dir, "recommendation.ini"))
    ctx = {"pack": pack, "results": results, "findings": findings, "gps": gps_summary,
           "maintenance": entries, "decision_rows": rows, "review": resolved,
           "flags": resolved["flags"], "recommendation": rec, "rec_error": rec_err,
           "generated": report.now_text(), "cfg": cfg}
    review.write_flags(os.path.join(out_dir, "flags.csv"), resolved["flags"])
    with open(os.path.join(out_dir, "report.html"), "w", encoding="utf-8") as fh:
        fh.write(report.render_report(ctx))
    with open(os.path.join(review_dir, "review.html"), "w", encoding="utf-8") as fh:
        fh.write(report.render_review(ctx))
    return ctx


def inspect(pack_dir, cfg, say=print):
    """Print what was found and every mapping problem. Writes nothing."""
    pack, results, findings, gps_summary, entries = analyse(pack_dir, cfg)
    say("Data pack: %s  (read-only; nothing is written in --inspect mode)\n" % pack_dir)
    say("FILES")
    for f in pack.files:
        say("  [%s] %s%s" % (f["kind"], f["rel"], ("  - " + f["note"]) if f.get("note") else ""))
        if f.get("header") and f["kind"] != "weather readings":
            say("      headers: %s" % ", ".join(f["header"]))
        if f["kind"] == "weather readings":
            say("      encoding %s, delimiter %r, %d rows, station from %s"
                % (f["encoding"], f["delimiter"], f["rows"], f["station_from"]))
            for header, ch, unit in f["mapping"]:
                say("      %-28s -> %-15s unit: %s" % (header, ch or "(ignored)",
                                                       unit or ("-" if ch in (None, "timestamp", "date", "station_id") else "NOT STATED")))
            if f["unmapped"]:
                say("      not recognised (ignored): %s" % ", ".join(f["unmapped"]))
    say("\nSTATIONS")
    for r in sorted(results, key=lambda r: r.station.id):
        st = r.station
        if not st.assessable:
            say("  %s: NOT ASSESSABLE - %s" % (st.id, st.not_assessable_reason))
            continue
        say("  %s: %d readings %s -> %s UTC, interval %s, time zone: %s"
            % (st.id, len(st.rows), r.first, r.last, r.interval or "IRREGULAR", st.tz_label))
        for ch, info in st.channels.items():
            say("      %-15s column '%s', unit %s%s" % (ch, info["column"], info["unit"] or "NOT CONFIRMED",
                                                   " (%s)" % info["unit_source"] if info["unit"] else ""))
        if "rain" in st.channels:
            drops = 0
            vals = [checks._parse_num(v.get("rain", ""), cfg) for _t, v in st.rows]
            nums = [v for s, v in vals if s == "ok"]
            drops = sum(1 for a, b in zip(nums, nums[1:]) if b < a)
            say("      rain mode: %s  (hint only: value decreased %d times between readings;"
                " a cumulative counter rarely decreases)"
                % ("%s from %s" % (st.rain_mode, st.rain_mode_source) if st.rain_mode else "NOT CONFIRMED",
                   drops))
        if st.meta is None and pack.metadata_files:
            say("      not found in metadata")
    say("\nGPS LOGS")
    for g in gps_summary:
        say("  %s -> %s: %s sentences, %s checksum failures, %s without checksum, %s valid fixes"
            % (g["file"], g["station"] if g["matched"] else g["station"] + " (UNMATCHED)",
               g.get("sentences", "?"), g.get("bad", "?"), g.get("absent", "?"), g.get("fixes", "?")))
    say("\nMAINTENANCE LOG: %d entries from %d file(s)" % (len(entries), len(pack.maintenance_files)))
    say("\nMAPPING PROBLEMS (%d)" % len(pack.problems))
    for p in pack.problems:
        say("  - %s: %s" % (p.where, p.message))
        if p.fix:
            say("      fix: %s" % p.fix)
    if not pack.problems:
        say("  none")
    say("\nTo fix a mapping, edit config.py (one place for aliases, units, time zone, rain mode,\n"
        "thresholds) and run --inspect again. Never edit the files in the data pack.")
    return pack


def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline weather-station data checker.")
    ap.add_argument("pack", help="folder containing the data pack")
    ap.add_argument("--inspect", action="store_true", help="show discovered files and mapping; write nothing")
    ap.add_argument("--review", action="store_true", help="decide pending findings interactively")
    ap.add_argument("--out", default=".", help="output folder (default: current folder)")
    args = ap.parse_args(argv)
    pack_dir = os.path.abspath(args.pack)
    if not os.path.isdir(pack_dir):
        print("Data pack folder not found: %s" % pack_dir, file=sys.stderr)
        return 2
    out_dir = os.path.abspath(args.out)
    try:
        inside = os.path.commonpath([pack_dir, out_dir]) == pack_dir
    except ValueError:  # different drives
        inside = False
    if inside:
        print("Refusing to write outputs inside the data pack. Run from the project folder.",
              file=sys.stderr)
        return 2
    cfg = load_config()
    if args.inspect:
        inspect(pack_dir, cfg)
        return 0
    ctx = run(pack_dir, out_dir, cfg, interactive=args.review)
    rv = ctx["review"]
    print("Stations: %d   flags.csv rows: %d   pending review: %d   invalid review rows: %d"
          % (len(ctx["results"]), len(rv["flags"]), len(rv["pending"]), len(rv["invalid"])))
    for r, err in rv["invalid"]:
        print("  invalid review row %s: %s" % (r["id"] or "(no id)", err))
    if ctx["pack"].unreadable:
        print("WARNING: %d input file(s) could not be read - see report.html and --inspect."
              % len(ctx["pack"].unreadable))
    if ctx["pack"].problems:
        print("%d mapping problem(s)/skipped check(s): run with --inspect to see them." % len(ctx["pack"].problems))
    reasons = report.draft_reasons(ctx)
    print("Report: %s" % ("DRAFT (%s)" % "; ".join(reasons) if reasons else "final"))
    print("Wrote: %s, %s, %s" % (os.path.join(out_dir, "flags.csv"), os.path.join(out_dir, "report.html"),
                                os.path.join(out_dir, "review", "review.html")))
    return 0


if __name__ == "__main__":
    sys.exit(main())

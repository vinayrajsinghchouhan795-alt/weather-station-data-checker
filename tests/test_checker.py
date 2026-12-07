"""Tests on synthetic data only, built in temporary folders (nothing left in the repo).

Run from the project folder:  py -m unittest discover -s tests -v
"""
import csv
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import checker  # noqa: E402
from synthetic import make_pack  # noqa: E402
from wxcheck.gps import checksum_status  # noqa: E402

HEADER = "station_id,channel,start_utc,end_utc,issue,action,note"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="wx test ")
        self.pack = os.path.join(self.tmp.name, "data pack with spaces")
        self.out = os.path.join(self.tmp.name, "output folder")
        os.makedirs(self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def run_checker(self, **cfg):
        overrides = {"RAIN_MODE": "interval"}
        overrides.update(cfg)
        return checker.run(self.pack, self.out, checker.load_config(overrides))

    def flags(self):
        with open(os.path.join(self.out, "flags.csv"), newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def report(self):
        with open(os.path.join(self.out, "report.html"), encoding="utf-8") as fh:
            return fh.read()

    def decisions(self):
        path = os.path.join(self.out, "review", "decisions.csv")
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh)), path

    def write_decisions(self, rows, path):
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


class TestContract(Base):
    def test_exact_header_and_clean_pack_has_no_rows(self):
        make_pack(self.pack)
        ctx = self.run_checker()
        with open(os.path.join(self.out, "flags.csv"), encoding="utf-8") as fh:
            self.assertEqual(fh.readline().strip(), HEADER)
        self.assertEqual(self.flags(), [])
        self.assertEqual(ctx["review"]["pending"], [])
        self.assertEqual(self.report().count('class="lvl ok"'), 5)

    def test_dry_days_and_night_zero_sunlight_not_flagged(self):
        # Synthetic data has multi-day dry spells and 12 h of zero sunlight every night.
        make_pack(self.pack, days=10)
        ctx = self.run_checker()
        issues = [(f.channel, f.issue) for f in ctx["findings"]]
        self.assertFalse([i for i in issues if i[0] in ("rain_mm", "solar_wm2")], issues)

    def test_inputs_are_not_modified(self):
        make_pack(self.pack, faults={1: [("gap", (10, 2))]})
        def digest():
            h = hashlib.sha256()
            for d, _, files in sorted(os.walk(self.pack)):
                for f in sorted(files):
                    with open(os.path.join(d, f), "rb") as fh:
                        h.update(f.encode() + fh.read())
            return h.hexdigest(), sorted(f for _, _, fs in os.walk(self.pack) for f in fs)
        before = digest()
        self.run_checker()
        checker.inspect(self.pack, checker.load_config(), say=lambda *a: None)
        self.assertEqual(before, digest())


class TestDetection(Base):
    def test_gap_is_one_grouped_incident(self):
        make_pack(self.pack, faults={1: [("gap", (30, 3))]})
        self.run_checker()
        rows = self.flags()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["station_id"], r["channel"], r["issue"], r["action"]),
                         ("S02", "all", "missing_readings", "exclude"))
        self.assertEqual((r["start_utc"], r["end_utc"]), ("2030-03-21 06:00", "2030-03-21 08:50"))
        self.assertIn("18 expected", r["note"])

    def test_humidity_out_of_range_grouped_and_other_channels_preserved(self):
        make_pack(self.pack, faults={0: [("humid_high", (50, 4))]})
        self.run_checker()
        rows = self.flags()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["channel"], "humidity_pct")
        self.assertEqual((rows[0]["start_utc"], rows[0]["end_utc"]),
                         ("2030-03-22 02:00", "2030-03-22 02:30"))
        self.assertIn("4 of 4 readings", rows[0]["note"])

    def test_humidity_without_confirmed_unit_is_skipped_not_flagged(self):
        header = ["timestamp_utc", "temperature_c", "humidity", "pressure_hpa",
                  "wind_speed_ms", "wind_dir_deg", "rain_mm", "solar_wm2"]
        make_pack(self.pack, header=header, faults={0: [("humid_high", (50, 4))]})
        ctx = self.run_checker()
        self.assertEqual(self.flags(), [])
        msgs = " ".join(p.message for p in ctx["pack"].problems)
        self.assertIn("Unit of humidity ('humidity') is not stated", msgs)
        self.assertIn("not all checks possible", self.report())
        # ...and confirming the unit in config enables the check
        self.run_checker(UNITS={"humidity": "%"})
        self.assertEqual([r["channel"] for r in self.flags()], ["humidity"])

    def test_identical_duplicate_is_correct_conflict_is_exclude(self):
        make_pack(self.pack, faults={2: [("dup", (20,))], 3: [("conflict", (100,))]})
        self.run_checker()
        rows = {r["station_id"]: r for r in self.flags()}
        self.assertEqual(rows["S03"]["action"], "correct")
        self.assertIn("correction:", rows["S03"]["note"])
        self.assertEqual((rows["S04"]["channel"], rows["S04"]["issue"], rows["S04"]["action"]),
                         ("temperature_c", "conflicting_readings", "exclude"))

    def test_blank_and_text_values(self):
        make_pack(self.pack, faults={0: [("blank_hum", (10, 6)), ("text_temp", (40,))]})
        self.run_checker()
        issues = sorted((r["channel"], r["issue"]) for r in self.flags())
        self.assertEqual(issues, [("humidity_pct", "missing_values"),
                                  ("temperature_c", "unreadable_values")])

    def test_candidates_stay_out_of_flags_until_reviewed(self):
        make_pack(self.pack, faults={2: [("stuck_temp", (70, 5))], 1: [("spike_temp", (40,))]})
        ctx = self.run_checker()
        kinds = sorted(f.issue for f in ctx["findings"] if f.kind == "candidate")
        self.assertEqual(kinds, ["repeated_value", "spike"])
        self.assertEqual(self.flags(), [])
        self.assertIn("not yet reviewed", self.report())

    def test_dry_gauge_while_network_wet_is_candidate(self):
        make_pack(self.pack, faults={3: [("dry_rain", ())]})
        ctx = self.run_checker()
        hits = [f for f in ctx["findings"] if f.issue == "dry_while_network_wet"]
        self.assertEqual(len(hits), 2)  # two separate wet days in 8 days
        self.assertTrue(all(f.station_id == "S04" and f.kind == "candidate" for f in hits))

    def test_rain_mode_unconfirmed_skips_rain_checks(self):
        make_pack(self.pack, faults={3: [("dry_rain", ())]})
        ctx = self.run_checker(RAIN_MODE=None)
        self.assertFalse([f for f in ctx["findings"] if f.channel == "rain_mm"])
        self.assertTrue(any("interval amount or a cumulative" in p.message for p in ctx["pack"].problems))

    def test_cumulative_counter_decrease(self):
        make_pack(self.pack)
        path = os.path.join(self.pack, "weather", "S01_weather.csv")
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        total, out = 50.0, [lines[0].replace("rain_mm", "rain_cumulative_mm")]
        for i, line in enumerate(lines[1:]):
            parts = line.split(",")
            total = 0.0 if i == 300 else total + float(parts[6])
            parts[6] = "%.1f" % total
            out.append(",".join(parts))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        ctx = self.run_checker()
        hits = [f for f in ctx["findings"] if f.issue == "rain_counter_decrease"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(ctx["pack"].stations["S1"].rain_mode_source, "column header")

    def test_missing_timezone_is_never_guessed(self):
        header = ["timestamp", "temperature_c", "humidity_pct", "pressure_hpa",
                  "wind_speed_ms", "wind_dir_deg", "rain_mm", "solar_wm2"]
        make_pack(self.pack, header=header, faults={0: [("gap", (10, 2))]})
        ctx = self.run_checker()
        self.assertEqual(self.flags(), [])
        self.assertIn("Insufficient data to assess", self.report())
        self.assertNotIn('class="lvl ok"', self.report())
        self.assertTrue(all(not r.station.assessable for r in ctx["results"]))
        # confirming the zone makes it work, with conversion to UTC
        self.run_checker(TIMEZONE="+02:00")
        rows = self.flags()
        self.assertEqual((rows[0]["start_utc"], rows[0]["end_utc"]), ("2030-03-20 08:00", "2030-03-20 09:50"))

    def test_ambiguous_dates_and_unknown_columns_are_reported(self):
        header = ["timestamp_utc", "temperature_c", "humidity_pct", "pressure_hpa",
                  "wind_speed_ms", "wind_dir_deg", "rain_mm", "mystery_value"]
        make_pack(self.pack, header=header, ts_format="%d/%m/%Y %H:%M")
        ctx = self.run_checker()
        msgs = " ".join(p.message + p.fix for p in ctx["pack"].problems)
        self.assertIn("unreadable timestamp", msgs)
        self.assertIn("TIME_FORMAT", msgs)
        self.assertTrue(all(not r.station.assessable for r in ctx["results"]))
        lines = []
        checker.inspect(self.pack, checker.load_config(), say=lines.append)
        self.assertIn("not recognised (ignored): mystery_value", "\n".join(lines))
        # with the format confirmed, the stations become assessable
        ctx = self.run_checker(TIME_FORMAT="%d/%m/%Y %H:%M")
        self.assertTrue(all(r.station.assessable for r in ctx["results"]))

    def test_long_incident_list_is_summarised_not_hidden(self):
        make_pack(self.pack, faults={0: [("gap", (h, 0.5)) for h in range(5, 150, 12)]})
        self.run_checker()
        self.assertEqual(len(self.flags()), 13)
        html = self.report()
        self.assertIn("13 periods between", html)
        self.assertIn("all listed in flags.csv", html)

    def test_unreadable_file_is_never_clean(self):
        make_pack(self.pack, n_stations=1, metadata=False, gps=False)
        with open(os.path.join(self.pack, "weather", "S01_weather.csv"), "wb") as fh:
            fh.write(b"\x00\x01\x02garbage")
        ctx = self.run_checker()
        html = self.report()
        self.assertNotIn('class="lvl ok"', html)
        self.assertIn("could not be read", html)
        self.assertIn("S01 (file could not be read", html)
        self.assertTrue(ctx["pack"].unreadable)

    def test_unreadable_station_in_metadata_is_insufficient(self):
        make_pack(self.pack, gps=False)
        os.remove(os.path.join(self.pack, "weather", "S05_weather.csv"))
        self.run_checker()
        rows = [r for r in self.flags() if r["station_id"] == "S05"]
        self.assertEqual(rows[0]["issue"], "no_readings")
        self.assertIn("S05 (listed in metadata but no readable weather readings found)", self.report())

    def test_gps_checksum(self):
        self.assertEqual(checksum_status("$GPGGA,1*%02X" % (ord("G") ^ ord("P") ^ ord("G") ^ ord("G") ^ ord("A") ^ ord(",") ^ ord("1"))), "ok")
        self.assertEqual(checksum_status("$GPGGA,1*00"), "bad")
        self.assertEqual(checksum_status("$GPGGA,1"), "absent")

    def test_bad_gps_does_not_touch_weather_channels(self):
        make_pack(self.pack, faults={4: [("bad_gps", (30,))]})
        ctx = self.run_checker()
        gps = [f for f in ctx["findings"] if f.issue == "gps_checksum_failures"]
        self.assertEqual(len(gps), 1)
        self.assertEqual(gps[0].channel, "metadata")
        self.assertEqual([f for f in ctx["findings"] if f.station_id == "S05" and f is not gps[0]], [])
        self.assertNotIn("$GPRMC", self.report())
        with open(os.path.join(self.out, "review", "review.html"), encoding="utf-8") as fh:
            self.assertNotIn("GPRMC", fh.read())


class TestReview(Base):
    def test_decisions_survive_rerun_and_affect_both_outputs(self):
        make_pack(self.pack, faults={1: [("gap", (30, 3))], 2: [("stuck_temp", (70, 5))]})
        self.run_checker()
        rows, path = self.decisions()
        for r in rows:
            if r["issue"] == "repeated_value":
                r["decision"] = "revise"
                r["note"] = "Temperature frozen at 7.3 C for five hours while neighbours varied."
            if r["issue"] == "missing_readings":
                r["decision"] = "dismiss"
        rows.append({"id": "", "kind": "manual", "decision": "add", "station_id": "S01",
                     "channel": "pressure_hpa", "start_utc": "2030-03-21 00:00",
                     "end_utc": "2030-03-21 01:00", "issue": "manual_<check>",
                     "action": "keep", "note": "Checked by hand <script>alert(1)</script>.",
                     "still_detected": ""})
        self.write_decisions(rows, path)
        self.run_checker()
        ctx = self.run_checker()  # second rerun: decisions must still hold
        flags = self.flags()
        self.assertEqual(sorted(f["issue"] for f in flags), ["manual_<check>", "repeated_value"])
        self.assertIn("frozen at 7.3", [f["note"] for f in flags if f["issue"] == "repeated_value"][0])
        html = self.report()
        self.assertNotIn("<script>alert", html)
        self.assertIn("1 dismissed", html)
        self.assertIn("temperature (temperature_c)", html)
        self.assertNotIn("21 Mar 06:00", html)       # dismissed gap is gone from the report
        self.assertEqual(ctx["review"]["pending"], [])
        rows, _ = self.decisions()
        self.assertTrue([r for r in rows if r["kind"] == "manual" and r["id"].startswith("m-")])

    def test_draft_marker_until_recommendation_and_review_done(self):
        make_pack(self.pack, faults={2: [("stuck_temp", (70, 5))]})
        self.run_checker()
        self.assertIn("DRAFT", self.report())
        rows, path = self.decisions()
        for r in rows:
            r["decision"] = "accept"
        self.write_decisions(rows, path)
        self.run_checker()
        self.assertIn("DRAFT", self.report())         # still no recommendation
        with open(os.path.join(self.out, "review", "recommendation.ini"), "w", encoding="utf-8") as fh:
            fh.write("[recommendation]\nstation = S03\nfirst_check = Sensor & <shield>\n"
                     "reason = Test reason.\n")
        self.run_checker()
        html = self.report()
        self.assertNotIn("DRAFT", html)
        self.assertIn("Sensor &amp; &lt;shield&gt;", html)

    def test_invalid_review_row_is_reported_not_silently_used(self):
        make_pack(self.pack, faults={2: [("stuck_temp", (70, 5))]})
        self.run_checker()
        rows, path = self.decisions()
        rows[0]["decision"] = "accept"
        rows[0]["start_utc"] = "22/03/2030 22:00"   # what Excel might do
        self.write_decisions(rows, path)
        ctx = self.run_checker()
        self.assertEqual(self.flags(), [])
        self.assertEqual(len(ctx["review"]["invalid"]), 1)
        self.assertIn("DRAFT", self.report())

    def test_interactive_review(self):
        make_pack(self.pack, faults={2: [("stuck_temp", (70, 5))], 1: [("spike_temp", (40,))]})
        answers = iter(["a", "d", "n"])
        ctx = checker.run(self.pack, self.out, checker.load_config({"RAIN_MODE": "interval"}),
                          interactive=True, ask=lambda _p: next(answers), say=lambda *_: None)
        self.assertEqual(len(ctx["review"]["flags"]), 1)
        self.assertEqual(len(ctx["review"]["dismissed"]), 1)


class TestCommandLine(Base):
    def test_cli_with_spaces_and_inspect_writes_nothing(self):
        make_pack(self.pack, faults={1: [("gap", (30, 3))]})
        res = subprocess.run([sys.executable, os.path.join(ROOT, "checker.py"), self.pack, "--inspect"],
                             cwd=self.out, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("MAPPING PROBLEMS", res.stdout)
        self.assertEqual(os.listdir(self.out), [])
        res = subprocess.run([sys.executable, os.path.join(ROOT, "checker.py"), self.pack],
                             cwd=self.out, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.out, "flags.csv")))
        self.assertTrue(os.path.exists(os.path.join(self.out, "report.html")))

    def test_refuses_to_write_inside_pack(self):
        make_pack(self.pack, n_stations=1)
        res = subprocess.run([sys.executable, os.path.join(ROOT, "checker.py"), self.pack],
                             cwd=self.pack, capture_output=True, text=True)
        self.assertEqual(res.returncode, 2)


if __name__ == "__main__":
    unittest.main()

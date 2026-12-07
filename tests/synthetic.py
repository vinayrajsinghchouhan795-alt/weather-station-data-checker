"""Entirely synthetic data packs for tests and demos. No real data involved.

    py tests/synthetic.py "C:\\some\\temp folder\\demo_pack"   writes a demo pack with faults
"""
import math
import os
import random
import sys
from datetime import datetime, timedelta

START = datetime(2030, 3, 20)       # deliberately fictional dates
STEP = timedelta(minutes=10)
HEADER = ["timestamp_utc", "temperature_c", "humidity_pct", "pressure_hpa",
          "wind_speed_ms", "wind_dir_deg", "rain_mm", "solar_wm2"]


def _nmea(body):
    cs = 0
    for ch in body:
        cs ^= ord(ch)
    return "$%s*%02X" % (body, cs)


def make_pack(root, n_stations=5, days=8, header=None, faults=None, seed=1,
              metadata=True, gps=True, maintenance=True, ts_format="%Y-%m-%d %H:%M"):
    """faults: dict of station index -> list of (kind, params). Kinds:
    gap (start_h, hours) | humid_high (start_h, n) | dup (at_h,) | conflict (at_h,)
    stuck_temp (start_h, hours) | dry_rain () | blank_hum (start_h, n) | text_temp (at_h,)
    spike_temp (at_h,) | bad_gps (n_corrupt,)
    """
    faults = faults or {}
    header = header or HEADER
    rng = random.Random(seed)
    os.makedirs(os.path.join(root, "weather"), exist_ok=True)
    ids = ["S%02d" % (i + 1) for i in range(n_stations)]
    n = int(timedelta(days=days) / STEP)
    for s, sid in enumerate(ids):
        fl = faults.get(s, [])
        skip = set()
        for kind, p in fl:
            if kind == "gap":
                a = int(p[0] * 6)
                skip.update(range(a, a + int(p[1] * 6)))
        rows = []
        for i in range(n):
            if i in skip:
                continue
            t = START + i * STEP
            h = t.hour + t.minute / 60.0
            day = (t - START).days
            temp = 10 + 6 * math.sin(2 * math.pi * (h - 9) / 24) + 0.3 * s + rng.gauss(0, 0.3)
            hum = max(20, min(98, 70 - 20 * math.sin(2 * math.pi * (h - 9) / 24) + rng.gauss(0, 2)))
            pres = 1013 + 5 * math.sin(2 * math.pi * day / 7.0) + rng.gauss(0, 0.3)
            wind = abs(rng.gauss(3, 1.5))
            wdir = rng.randint(0, 359)
            rain = 0.4 if (day % 4 == 1 and 6 <= h < 12) else 0.0
            sun = max(0.0, 800 * math.sin(math.pi * (h - 6) / 12)) if 6 < h < 18 else 0.0
            row = [t.strftime(ts_format), "%.1f" % temp, "%.1f" % hum, "%.1f" % pres,
                   "%.1f" % wind, str(wdir), "%.1f" % rain, "%.0f" % sun]
            for kind, p in fl:
                if kind == "humid_high" and p[0] * 6 <= i < p[0] * 6 + p[1]:
                    row[2] = "%.1f" % (101 + (i % 5))
                if kind == "stuck_temp" and p[0] * 6 <= i < (p[0] + p[1]) * 6:
                    row[1] = "7.3"
                if kind == "dry_rain":
                    row[6] = "0.0"
                if kind == "blank_hum" and p[0] * 6 <= i < p[0] * 6 + p[1]:
                    row[2] = ""
                if kind == "text_temp" and i == p[0] * 6:
                    row[1] = "ERR"
                if kind == "spike_temp" and i == p[0] * 6:
                    row[1] = "%.1f" % (temp + 15)
            rows.append(row)
            for kind, p in fl:
                if kind == "dup" and i == p[0] * 6:
                    rows.append(list(row))
                if kind == "conflict" and i == p[0] * 6:
                    other = list(row)
                    other[1] = "%.1f" % (temp + 4)
                    rows.append(other)
        with open(os.path.join(root, "weather", "%s_weather.csv" % sid), "w",
                  newline="", encoding="utf-8") as fh:
            fh.write(",".join(header) + "\n")
            for r in rows:
                fh.write(",".join(r) + "\n")
    if metadata:
        with open(os.path.join(root, "stations.csv"), "w", encoding="utf-8") as fh:
            fh.write("station_id,name,latitude,longitude,elevation_m\n")
            for s, sid in enumerate(ids):
                fh.write("%s,Test site %d,%.4f,%.4f,%d\n" % (sid, s + 1, 50.0 + s * 0.01, 8.0 + s * 0.01, 100 + 10 * s))
    if gps:
        os.makedirs(os.path.join(root, "gps"), exist_ok=True)
        for s, sid in enumerate(ids):
            lat, lon = 50.0 + s * 0.01, 8.0 + s * 0.01
            lat_s = "%02d%07.4f" % (int(lat), (lat - int(lat)) * 60)
            lon_s = "%03d%07.4f" % (int(lon), (lon - int(lon)) * 60)
            corrupt = sum(p[0] for k, p in faults.get(s, []) if k == "bad_gps")
            with open(os.path.join(root, "gps", "%s.nmea" % sid), "w", encoding="utf-8") as fh:
                for i in range(0, n, 6):
                    t = START + i * STEP
                    body = "GPRMC,%s,A,%s,N,%s,E,0.0,0.0,%s,," % (
                        t.strftime("%H%M%S.00"), lat_s, lon_s, t.strftime("%d%m%y"))
                    line = _nmea(body)
                    if corrupt > 0:
                        line = line[:-2] + ("00" if line[-2:] != "00" else "11")
                        corrupt -= 1
                    fh.write(line + "\n")
                    fh.write(_nmea("GPGGA,%s,%s,N,%s,E,1,08,0.9,120.0,M,47.0,M,," % (
                        t.strftime("%H%M%S.00"), lat_s, lon_s)) + "\n")
    if maintenance:
        with open(os.path.join(root, "maintenance_log.md"), "w", encoding="utf-8") as fh:
            fh.write("# Maintenance log (synthetic)\n\n")
            fh.write("## 2030-03-22\n- S02: cleaned the solar sensor <b>dome</b>.\n\n")
            fh.write("| date | station | note |\n|---|---|---|\n| 2030-03-25 | S03 | checked logger |\n")
    return ids


if __name__ == "__main__":
    target = sys.argv[1]
    make_pack(target, faults={1: [("gap", (30, 3)), ("humid_high", (50, 4))],
                              2: [("stuck_temp", (70, 5)), ("dup", (20,))],
                              3: [("dry_rain", ()), ("conflict", (100, ))],
                              4: [("bad_gps", (20,))]})
    print("Synthetic demo pack written to", target)

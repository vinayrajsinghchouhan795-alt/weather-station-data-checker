"""
config.py - the ONE place to adapt the checker to a data pack.

Header aliases, units, time zone, rain recording mode and every threshold
live in this file. Edit it in Notepad or VS Code, save, then rerun

    py checker.py "<data-pack-folder>" --inspect

until the "Mapping problems" list is empty (or only lists things you accept).

Golden rule: a setting left as None is UNCONFIRMED. The checker never guesses
an unconfirmed time zone, unit or rain mode. It skips the checks that need it
and says so in --inspect, in report.html and in review/review.html.
"""

# ---------------------------------------------------------------------------
# 1. FACTS YOU HAVE CONFIRMED (from the pack's own documentation/metadata)
# ---------------------------------------------------------------------------

# Time zone of timestamps that carry no offset of their own.
#   "UTC", a fixed offset such as "+02:00", or an IANA name such as
#   "Europe/Berlin" (IANA names need the tzdata package on Windows).
# Not needed when timestamps end in "Z"/"+00:00", when the column name says
# UTC (e.g. "timestamp_utc" or "Time (UTC)"), or when the metadata has a
# timezone / utc_offset column for the station.
TIMEZONE = None

# How the rain column is recorded:
#   "interval"   = amount fallen since the previous reading
#   "cumulative" = running counter that only rises (until it is reset)
# Not needed when the header says so (e.g. "rain_cumulative", "rain_interval")
# or the metadata has a rain_mode column.
RAIN_MODE = "Interval"

# Units for measurement columns whose header does not state one.
# Keys: channel names from HEADER_ALIASES. Values: unit codes from
# ALLOWED_UNITS below, e.g. {"humidity": "%", "temperature": "degC"}.
UNITS = {}

# strptime format for timestamps that are not ISO 8601,
# e.g. "%d/%m/%Y %H:%M". ISO 8601 ("2026-04-01 13:20", "2026-04-01T13:20Z")
# and Unix epoch seconds (column named epoch/unix) are read automatically.
TIME_FORMAT = None

# True if numbers are written with a decimal comma, e.g. "12,5".
DECIMAL_COMMA = False

# Per-station exceptions. Keys are station ids exactly as --inspect shows them.
# Example:
#   STATION_OVERRIDES = {
#       "S03": {"TIMEZONE": "+01:00", "UNITS": {"temperature": "degF"},
#               "RAIN_MODE": "cumulative"},
#   }
STATION_OVERRIDES = {}

# ---------------------------------------------------------------------------
# 2. COLUMN MAPPING
# ---------------------------------------------------------------------------

# Exact header text -> channel, for headers the aliases do not recognise.
# Map a header to None to ignore that column on purpose.
# Example: COLUMN_MAP = {"Air T": "temperature", "Sol": "sunlight", "batt_v": None}
COLUMN_MAP = {}

# Accepted header names per channel. Matching ignores case, spaces and
# punctuation, and a unit in brackets or as a final token ("Temp (°C)",
# "temp_c", "rh_pct" all work). "channel" names are internal; flags.csv
# always uses the ORIGINAL column header.
HEADER_ALIASES = {
    "timestamp": ["timestamp", "time_stamp", "datetime", "date_time", "time",
                  "observation_time", "obs_time", "ts", "reading_time",
                  "epoch", "unix_time", "unix_timestamp", "epoch_time"],
    "date": ["date", "obs_date", "day"],
    "station_id": ["station_id", "station", "stationid", "site", "site_id",
                   "station_code", "stn", "stn_id"],
    "temperature": ["temperature", "temp", "air_temp", "air_temperature",
                    "t_air", "tair", "ta", "outdoor_temp"],
    "humidity": ["humidity", "relative_humidity", "rel_humidity", "rh", "hum"],
    "pressure": ["pressure", "air_pressure", "barometric_pressure", "baro",
                 "pres", "press", "station_pressure", "mslp",
                 "sea_level_pressure", "qnh"],
    "wind_speed": ["wind_speed", "windspeed", "wind_spd", "ws", "wind",
                   "wind_avg", "wind_speed_avg", "mean_wind"],
    "wind_gust": ["wind_gust", "gust", "gust_speed", "wind_max", "max_wind"],
    "wind_direction": ["wind_direction", "wind_dir", "winddir", "wd",
                       "wind_bearing", "direction"],
    "rain": ["rain", "rainfall", "precipitation", "precip", "prcp",
             "rain_total", "rain_accum", "rain_accumulated", "rain_cumulative",
             "rain_counter", "rain_interval", "rain_10min", "rain_amount"],
    "sunlight": ["sunlight", "solar", "solar_radiation", "solar_rad",
                 "irradiance", "solar_irradiance", "global_radiation",
                 "radiation", "sw_in", "light", "insolation", "ghi", "sun"],
}

# Metadata columns (station list). Only these fields are used.
METADATA_ALIASES = {
    "station_id": HEADER_ALIASES["station_id"],
    "latitude": ["latitude", "lat"],
    "longitude": ["longitude", "lon", "lng", "long"],
    "elevation": ["elevation", "altitude", "elev", "height", "alt"],
    "timezone": ["timezone", "time_zone", "tz", "utc_offset"],
    "rain_mode": ["rain_mode", "rain_type", "rain_recording"],
    "name": ["name", "station_name", "site_name", "location"],
}

# Unit spellings (normalised: lower case, "%" -> "pct", "°" -> "deg",
# punctuation -> "_") -> unit code.
UNIT_ALIASES = {
    "degc": "degC", "c": "degC", "celsius": "degC", "deg_c": "degC",
    "degf": "degF", "f": "degF", "fahrenheit": "degF", "deg_f": "degF",
    "k": "K", "kelvin": "K",
    "pct": "%", "percent": "%", "pctrh": "%", "pct_rh": "%", "rh_pct": "%",
    "hpa": "hPa", "mbar": "hPa", "mb": "hPa", "kpa": "kPa", "pa": "Pa",
    "inhg": "inHg", "mmhg": "mmHg",
    "m_s": "m/s", "ms": "m/s", "mps": "m/s", "km_h": "km/h", "kmh": "km/h",
    "kph": "km/h", "mph": "mph", "kt": "kt", "kts": "kt", "knots": "kt",
    "mm": "mm", "in": "in", "inch": "in", "inches": "in",
    "w_m2": "W/m2", "wm2": "W/m2", "w_m_2": "W/m2", "wm_2": "W/m2",
    "lux": "lux", "lx": "lux",
    "deg": "deg", "degrees": "deg", "degree": "deg",
}

# Units each channel may have; anything else is reported as a mapping problem.
ALLOWED_UNITS = {
    "temperature": ["degC", "degF", "K"],
    "humidity": ["%"],
    "pressure": ["hPa", "kPa", "Pa", "inHg", "mmHg"],
    "wind_speed": ["m/s", "km/h", "mph", "kt"],
    "wind_gust": ["m/s", "km/h", "mph", "kt"],
    "wind_direction": ["deg"],
    "rain": ["mm", "in"],
    "sunlight": ["W/m2", "lux"],
}

# ---------------------------------------------------------------------------
# 3. FILE DISCOVERY
# ---------------------------------------------------------------------------

# Station id taken from a file name when the file has no station column.
# Station ids listed in the metadata are tried first.
STATION_ID_FROM_FILENAME = r"(?<![A-Za-z])([A-Za-z]{1,6}[-_]?\d{1,4})(?!\d)"
MAINTENANCE_FILE_PATTERN = r"maint|service|repair|visit|log"
METADATA_FILE_PATTERN = r"meta|stations|site|info"

# Cell values treated as blank. MISSING_SENTINELS (e.g. ["-9999"]) are also
# treated as blank - only add them if the pack documents them.
MISSING_TOKENS = ["", "na", "n/a", "nan", "null", "none", "-", "--"]
MISSING_SENTINELS = []

# ---------------------------------------------------------------------------
# 4. THRESHOLDS (all in base units: degC, %, hPa, m/s, deg, mm, W/m2)
# ---------------------------------------------------------------------------

# Interval detection: the most common step must cover at least this share
# of all steps, otherwise the series is "irregular" and gaps are not checked.
REGULAR_INTERVAL_MIN_SHARE = 0.6
# A gap is reported when at least this many expected readings are absent.
GAP_MIN_MISSING_READINGS = 1
# Affected readings separated by at most this many healthy readings are
# grouped into one incident.
MERGE_WITHIN_READINGS = 3
# If more than this share of a column's non-blank cells are not numbers, the
# column is treated as mis-mapped ("insufficient data") instead of flagged.
NON_NUMERIC_COLUMN_SHARE = 0.5

# Physically plausible ranges (rule-based, action "exclude").
# None = no limit on that side. Small negative sunlight is normal sensor offset.
PLAUSIBLE_RANGE = {
    "temperature": (-60.0, 60.0),
    "humidity": (0.0, 100.0),
    "pressure": (500.0, 1100.0),
    "wind_speed": (0.0, 75.0),
    "wind_gust": (0.0, 100.0),
    "wind_direction": (0.0, 360.0),
    "rain": (0.0, None),
    "sunlight": (-5.0, 1500.0),
}
SUNLIGHT_LUX_RANGE = (0.0, 200000.0)

# Candidate: rain in one reading above this (interval mode only).
RAIN_INTERVAL_MAX_MM = 30.0

# Candidate: value repeated exactly for at least `hours`. Channels not listed
# are not checked (rain is deliberately absent: dry days are normal).
# `ignore_abs_below`: runs whose |value| is below this are ignored
# (sunlight is zero every night).
STUCK = {
    "temperature": {"hours": 3},
    "humidity": {"hours": 6},
    "pressure": {"hours": 3},
    "wind_speed": {"hours": 12},
    "wind_direction": {"hours": 12},
    "sunlight": {"hours": 3, "ignore_abs_below": 5.0},
}

# Candidate: one reading jumps away by more than this and straight back.
SPIKE = {"temperature": 8.0, "humidity": 35.0, "pressure": 4.0}

# Candidates from comparing each station with the other stations, per UTC day.
CROSS_STATION = {
    "min_other_stations": 3,       # need at least this many comparable stations
    "min_day_coverage": 0.8,       # share of the day's expected readings present
    "min_consecutive_days": 2,     # temperature/humidity/sunlight
    "temperature_mean_diff": 5.0,  # degC, daily mean vs median of the others
    "humidity_mean_diff": 25.0,    # %, daily mean vs median of the others
    "rain_dry_max_mm": 0.2,        # station "dry" if its day total <= this ...
    "rain_network_wet_mm": 5.0,    # ... while the others' median total >= this
    "sunlight_max_ratio": 0.5,     # daily peak below this x others' median peak
    "sunlight_network_min_wm2": 300.0,
}

# GPS (NMEA) receiver logs.
GPS = {
    "max_bad_checksum_share": 0.02,  # candidate above this share of sentences
    "position_mismatch_m": 200.0,    # candidate if median fix is further than this from metadata
}

# Maintenance notes are shown next to findings that fall within this many days.
MAINTENANCE_CONTEXT_DAYS = 3

"""Split a Markdown maintenance log into entries, tagged with dates and station
ids found in the text. Entries are context for a human only: a note never
creates or confirms a finding."""
import re
from datetime import date

from .util import norm_station, read_text

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_ISO = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_MDY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


def find_dates(text):
    out = []
    for y, m, d in _ISO.findall(text):
        out.append((int(y), int(m), int(d)))
    for d, mon, y in _DMY.findall(text):
        if mon[:3].lower() in _MONTHS:
            out.append((int(y), _MONTHS[mon[:3].lower()], int(d)))
    for mon, d, y in _MDY.findall(text):
        if mon[:3].lower() in _MONTHS:
            out.append((int(y), _MONTHS[mon[:3].lower()], int(d)))
    dates = []
    for y, m, d in out:
        try:
            dates.append(date(y, m, d))
        except ValueError:
            pass
    return sorted(set(dates))


def find_stations(text, station_ids):
    found = set()
    for token in re.findall(r"[A-Za-z]{1,6}[-_ ]?\d{1,4}", text):
        k = norm_station(token)
        if k in station_ids:
            found.add(k)
    return found


def _blocks(text):
    """Yield (heading_context, block_text) for headings, list items, table rows, paragraphs."""
    heading = ""
    para = []
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^\|?\s*:?-{3,}", s):        # table separator row
            continue
        if s.startswith("#"):
            if para:
                yield heading, " ".join(para)
                para = []
            heading = s.lstrip("#").strip()
            yield heading, heading
        elif s.startswith("|") or re.match(r"^([-*+]|\d+[.)])\s+", s):
            if para:
                yield heading, " ".join(para)
                para = []
            yield heading, s
        elif not s:
            if para:
                yield heading, " ".join(para)
                para = []
        else:
            para.append(s)
    if para:
        yield heading, " ".join(para)


def parse_maintenance(pack):
    """Return list of entries: {file, text, dates, stations (keys)}."""
    keys = set(pack.stations) | set(pack.metadata)
    entries = []
    for rel, path in pack.maintenance_files:
        try:
            text, _ = read_text(path)
        except (OSError, ValueError) as exc:
            pack.problem(rel, "Maintenance log could not be read: %s." % exc)
            continue
        for heading, block in _blocks(text):
            dates = find_dates(block) or find_dates(heading)
            stations = find_stations(block, keys) or (
                find_stations(heading, keys) if block != heading else set())
            entries.append({"file": rel, "text": block, "heading": heading,
                            "dates": dates, "stations": stations})
    return entries


def related(entries, station_key, start, end, days):
    """Entries for this station (or no station) dated within +/- days, plus undated ones."""
    out = []
    for e in entries:
        if e["stations"] and station_key not in e["stations"]:
            continue
        if not e["stations"] and not e["dates"]:
            continue
        if e["dates"]:
            if not any((start.date() - d).days <= days and (d - end.date()).days <= days
                       for d in e["dates"]):
                continue
        out.append(e)
    return out

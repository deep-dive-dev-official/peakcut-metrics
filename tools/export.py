"""Turn the private metrics.db into the public files in data/. Kept here to show exactly what was changed.

Usage: python tools/export.py /path/to/metrics.db

Changed on the way out:
  - time is seconds since the start of the data, not a clock time; a "day" is 24 hours from the start, not a date
  - streamers are "streamer_1", "streamer_2"... in order of first appearance
  - left out: stream titles (ai_calls.place), raw answers of the AI services (ai_calls.raw), battery level,
    free disk space
Everything else is copied as it was recorded, bad rows included.
"""
import csv
import gzip
import io
import sqlite3
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data"

con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
first = con.execute("SELECT min(t) FROM machine").fetchone()[0]
T0 = first // 300 * 300                     # on a 5-minute mark, so analyze.py cuts time into the same pieces

names = {}
for (who,) in con.execute("SELECT creator FROM ai_calls WHERE creator IS NOT NULL GROUP BY creator ORDER BY min(t)"):
    names[who] = f"streamer_{len(names) + 1}"


def when(t):
    return round(t - T0, 1), int((t - T0) // 86400) + 1


def save(name, head, rows):
    text = io.StringIO()
    w = csv.writer(text, lineterminator="\n")
    w.writerow(["t", "day", *head])
    n = 0
    for t, *rest in rows:
        w.writerow([*when(t), *rest])
        n += 1
    (OUT / name).write_bytes(gzip.compress(text.getvalue().encode(), 9, mtime=0))
    print(f"{name}: {n} rows")


def table(name, cols):
    save(f"{name}.csv.gz", cols, con.execute(f"SELECT t, {', '.join(cols)} FROM {name} ORDER BY t"))


table("machine", ["every_s", "cpu_pct", "ram_used_mb", "ram_total_mb", "swap_used_mb", "net_in_mb", "net_out_mb",
                  "disk_read_mb", "disk_write_mb", "cpu_temp_c", "power_pkg_w", "power_cores_w", "power_uncore_w",
                  "on_battery", "battery_w", "peakcut_cpu_s", "recordings", "jobs_running", "jobs_waiting"])
table("procs", ["kind", "count", "cpu_pct", "ram_mb", "read_mb", "write_mb"])
table("work", ["kind", "seconds", "media_s", "lang", "detail"])

ai = ["provider", "model", "purpose", "seconds", "input", "cache_read", "cache_write", "output", "thinking",
      "input_text", "input_audio", "input_image", "input_video", "total"]
save("ai_calls.csv.gz", ["streamer", *ai],
     ([r[0], names.get(r[1], ""), *r[2:]] for r in con.execute(f"SELECT t, creator, {', '.join(ai)} FROM ai_calls ORDER BY t")))


def folder(f):
    if f.startswith("creators/"):
        return "creators/" + names.get(f[9:], "other")
    return f


save("disk.csv.gz", ["folder", "gb"], ((t, folder(f), gb) for t, f, gb in con.execute("SELECT t, folder, gb FROM disk ORDER BY t")))

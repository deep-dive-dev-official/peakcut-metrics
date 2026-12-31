"""Work out every published number and chart from data/. Python 3.10+, no other packages needed.

  python analyze.py           write results/ and charts/
  python analyze.py --check   change nothing, only say whether results/ and charts/ match the data
"""
import csv
import gzip
import io
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUCKET = 300                     # streams are counted in pieces of 5 minutes
THREADS = 12                     # i5-1235U
LOW_SWAP = 500                   # MB: above this, part of PeakCut may be in swap and its memory reads too low
PRICE = {"input": 0.30, "cache_read": 0.03, "output": 2.50}      # Gemini 3.5 Flash-Lite, $ per 1M tokens, December 2026
made = {}                        # path -> text of every file this script makes


def load(name):
    with gzip.open(ROOT / "data" / f"{name}.csv.gz", "rt", encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f)


def num(x):
    return float(x) if x not in ("", None) else 0.0


def table(name, head, rows):
    s = io.StringIO()
    w = csv.writer(s, lineterminator="\n")
    w.writerow(head)
    w.writerows(rows)
    made[f"results/{name}.csv"] = s.getvalue()


def avg(pairs):
    pairs = list(pairs)
    hours = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / hours if hours else None


# ---------------------------------------------------------------- speech and clips
work = list(load("work"))
speech = [w for w in work if w["kind"] == "speech"]
live = [w for w in speech if num(w["media_s"]) < 60]          # live audio comes in pieces of seconds
files = [w for w in speech if num(w["media_s"]) >= 60]        # uploaded videos come in pieces of up to 10 minutes
renders = [w for w in work if w["kind"] == "render"]
awake = [w for w in live if num(w["seconds"]) <= 30]          # one piece "took" 50 minutes: the laptop was asleep

heard = Counter()
for w in live:
    heard[int(num(w["t"]) // BUCKET)] += num(w["media_s"])

# ---------------------------------------------------------------- load by the number of streams really being heard
ram, cpu = Counter(), Counter()
for p in load("procs"):
    ram[p["t"]] += num(p["ram_mb"])
    cpu[p["t"]] += num(p["cpu_pct"])

groups, days, before = defaultdict(list), defaultdict(Counter), None
silent = 0.0
for m in load("machine"):
    span, used = num(m["every_s"]), num(m["peakcut_cpu_s"])
    grew = used - before if before is not None else -1
    before = used
    if not 5 <= span <= 60:                                   # the first row after a start, or the laptop slept
        continue
    n = round(heard[int(num(m["t"]) // BUCKET)] / BUCKET)
    if num(m["recordings"]) > 0 and n == 0:
        silent += span / 3600
    d = days[int(m["day"])]
    d["hours"] += span / 3600
    d["counter"] += num(m["recordings"]) * span / 3600
    if num(m["jobs_running"]) > 0:                            # an uploaded video is being worked on: not a live load
        continue
    groups[n].append((span, num(m["cpu_pct"]), cpu[m["t"]], grew / span / THREADS * 100 if grew >= 0 else None,
                      ram[m["t"]] / 1000, num(m["swap_used_mb"]), num(m["cpu_temp_c"])))
for w in live:
    days[int(w["day"])]["heard"] += num(w["media_s"]) / 3600

load_rows = []
for n, g in sorted(groups.items()):
    calm = [r for r in g if r[5] <= LOW_SWAP]
    load_rows.append([n, round(sum(r[0] for r in g) / 3600, 1), round(avg((r[1], r[0]) for r in g), 1),
                      round(avg((r[2], r[0]) for r in g), 1), round(avg((r[3], r[0]) for r in g if r[3] is not None), 1),
                      round(avg((r[6], r[0]) for r in g), 0), round(sum(r[0] for r in calm) / 3600, 1),
                      round(avg((r[4], r[0]) for r in calm), 2), round(avg((r[4], r[0]) for r in g), 2)])
table("load_by_streams", ["streams", "hours", "cpu_laptop_pct", "cpu_peakcut_pct", "cpu_peakcut_pct_second_method",
                          "cpu_temp_c", "hours_low_swap", "ram_peakcut_gb_low_swap", "ram_peakcut_gb_all"], load_rows)
table("days", ["day", "hours_measured", "stream_hours_by_counter", "stream_hours_heard"],
      [[d, *(round(x[k], 1) for k in ("hours", "counter", "heard"))] for d, x in sorted(days.items())])

# ---------------------------------------------------------------- AI
calls = list(load("ai_calls"))


def sums(rows, *keys):
    out = defaultdict(Counter)
    for c in rows:
        o = out[tuple(c[k] for k in keys)]
        o["calls"] += 1
        for k in ("input", "cache_read", "output", "seconds"):
            o[k] += num(c[k])
    return out


ai_rows = []
for key, o in sorted(sums(calls, "model", "purpose").items(), key=lambda x: (x[0][0], -x[1]["calls"])):
    read = o["input"] + o["cache_read"]
    ai_rows.append([*key, o["calls"], int(read), int(o["cache_read"]), int(o["output"]), round(read / o["calls"]),
                    round(o["seconds"] / o["calls"], 2)])
table("ai_calls", ["model", "purpose", "calls", "tokens_read", "of_them_cached", "tokens_written",
                   "tokens_read_per_call", "seconds_per_call"], ai_rows)

gemini = [c for c in calls if c["provider"] == "gemini"]
dollars = sum(num(c[k]) * p for c in gemini for k, p in PRICE.items()) / 1e6
switch = min(num(c["t"]) for c in calls if c["provider"] == "codex")
gemini_hours = sum(num(w["media_s"]) for w in live if num(w["t"]) < switch) / 3600
read_all = sum(num(c["input"]) + num(c["cache_read"]) for c in calls)
words = {c: r[6] for r in ai_rows for c in [r[0]] if r[1] == "Live: words judge"}

table("summary", ["what", "value", "unit"], [
    ["measured", round(sum(d["hours"] for d in days.values()), 1), "hours"],
    ["live speech heard", round(sum(num(w["media_s"]) for w in live) / 3600, 1), "hours"],
    ["uploaded video speech", round(sum(num(w["media_s"]) for w in files) / 3600, 1), "hours"],
    ["live speech recognition speed", round(sum(num(w["media_s"]) for w in awake) / sum(num(w["seconds"]) for w in awake), 1), "times real time"],
    ["uploaded speech recognition speed", round(sum(num(w["media_s"]) for w in files) / sum(num(w["seconds"]) for w in files), 1), "times real time"],
    ["clip renders", len(renders), "renders"],
    ["average render", round(sum(num(w["seconds"]) for w in renders) / len(renders), 1), "seconds"],
    ["average clip", round(sum(num(w["media_s"]) for w in renders) / len(renders), 1), "seconds"],
    ["PeakCut memory peak", round(max(ram.values()) / 1000, 1), "GB"],
    ["AI calls", len(calls), "calls"],
    ["AI tokens read", round(read_all / 1e6, 1), "million"],
    ["share of tokens read by the live words check", round(sum(r[3] for r in ai_rows if r[1] == "Live: words judge") / read_all * 100), "%"],
    ["Gemini at list price", round(dollars, 2), "USD"],
    ["Gemini per hour of live speech", round(dollars / gemini_hours, 3), "USD"],
    ["recording counter on but no speech heard", round(silent, 1), "hours"],
])

# ---------------------------------------------------------------- charts
BLUE, ORANGE, GRAY, INK, SOFT = "#257de0", "#f47230", "#c2c2c2", "#191919", "#666666"
SAY = {
    "en": {"streams": ["No streams", "1 stream", "2 streams", "3 streams*"], "gb": " GB", "dot": ".",
           "cpu": ("Processor load by number of streams", "Average, % of all 12 threads of an i5-1235U. Number on the right: whole laptop"),
           "key": ("PeakCut", "everything else"),
           "note": "* under 5 hours of data, rough",
           "ram": ("PeakCut memory by number of streams", "Average, only while the laptop was not swapping. The laptop has 16 GB"),
           "tok": ("Tokens read per live check", "Average for one “is this a moment?” question about the last minutes of speech")},
    "ru": {"streams": ["Без стримов", "1 стрим", "2 стрима", "3 стрима*"], "gb": " ГБ", "dot": ",",
           "cpu": ("Загрузка процессора по числу стримов", "Среднее, % от всех 12 потоков i5-1235U. Число справа: весь ноутбук"),
           "key": ("PeakCut", "остальные программы"),
           "note": "* меньше 5 часов данных, примерно",
           "ram": ("Память PeakCut по числу стримов", "Среднее, только пока ноутбук не использовал swap. Всего в нём 16 ГБ"),
           "tok": ("Сколько токенов читает одна проверка стрима", "Среднее на один вопрос «есть ли тут момент?» о последних минутах речи")},
}


def chart(name, title, sub, rows, top, key=(), note=""):
    """rows: (label, [(value, color)...], text at the end)"""
    y = 74 + (26 if key else 0)
    h = y + len(rows) * 36 + (26 if note else 4)
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 760 {h}" width="760" height="{h}" role="img" '
         f'aria-label="{title}" font-family="system-ui,-apple-system,Segoe UI,sans-serif" font-size="14">',
         f'<rect width="760" height="{h}" rx="8" fill="#ffffff"/>',
         f'<text x="20" y="32" font-size="18" font-weight="600" fill="{INK}">{title}</text>',
         f'<text x="20" y="54" font-size="13" fill="{SOFT}">{sub}</text>']
    x = 20
    for text, color in key:
        o.append(f'<rect x="{x}" y="70" width="11" height="11" rx="2" fill="{color}"/><text x="{x + 17}" y="80" font-size="13" fill="{SOFT}">{text}</text>')
        x += 40 + len(text) * 8
    for label, parts, end in rows:
        o.append(f'<text x="20" y="{y + 16}" fill="{INK}">{label}</text>')
        x = 150.0
        for v, color in parts:
            w = v / top * 520
            o.append(f'<rect x="{x:.1f}" y="{y}" width="{max(w - 2, 1):.1f}" height="22" rx="2" fill="{color}"/>')
            x += w
        o.append(f'<text x="{x + 6:.1f}" y="{y + 16}" fill="{INK}">{end}</text>')
        y += 36
    if note:
        o.append(f'<text x="20" y="{y + 10}" font-size="12" fill="{SOFT}">{note}</text>')
    made[f"charts/{name}.svg"] = "\n".join(o) + "\n</svg>\n"


for lang, s in SAY.items():
    f = lambda v, d=1: f"{v:.{d}f}".replace(".", s["dot"])      # noqa: E731
    chart(f"cpu.{lang}", *s["cpu"], [(s["streams"][r[0]], [(r[3], BLUE), (r[2] - r[3], GRAY)], f(r[2]) + "%") for r in load_rows],
          50, list(zip(s["key"], (BLUE, GRAY))), s["note"])
    chart(f"memory.{lang}", *s["ram"], [(s["streams"][r[0]], [(r[7], BLUE)], f(r[7]) + s["gb"]) for r in load_rows], 5, note=s["note"])
    chart(f"tokens.{lang}", *s["tok"], [("Gemini", [(words["gemini-3.5-flash-lite"], BLUE)], str(words["gemini-3.5-flash-lite"])),
                                        ("Codex", [(words["gpt-6-luna"], ORANGE)], str(words["gpt-6-luna"]))], 8000)

# ---------------------------------------------------------------- save, or only compare
if "--check" in sys.argv:
    bad = [p for p, text in made.items() if not (ROOT / p).is_file() or (ROOT / p).read_text(encoding="utf-8") != text]
    print("Does not match the data: " + ", ".join(bad) if bad else f"All {len(made)} files match the data.")
    sys.exit(bool(bad))
for p, text in made.items():
    (ROOT / p).parent.mkdir(exist_ok=True)
    (ROOT / p).write_text(text, encoding="utf-8", newline="\n")
for p in ("results/summary.csv", "results/load_by_streams.csv"):
    print(made[p])

"""What PeakCut costs this computer, written down as plain numbers: processor, memory, disk, network, power, and
every AI call with its tokens split by kind. Nothing is shown or worked out here: it is raw data, kept in its own
small database (DATA/metrics.db, SQLite) for anyone who wants to look at it later, chart it, or price it.

Every few seconds (PEAKCUT_METRICS_EVERY, default 10) one row is written for the whole machine, and one row for each
kind of PeakCut process (PeakCut itself, ffmpeg, yt-dlp...). Each AI call, each piece of speech turned into text and
each clip drawn is written as it happens. PEAKCUT_METRICS=0 turns all of it off.

The tables (times are Unix seconds; sizes in MB unless the name says GB):
  machine  t, every_s, cpu_pct, ram_used_mb, ram_total_mb, swap_used_mb, disk_free_gb, net_in_mb, net_out_mb,
           disk_read_mb, disk_write_mb, cpu_temp_c, power_pkg_w, power_cores_w, power_uncore_w, on_battery,
           battery_pct, battery_w, peakcut_cpu_s, recordings, jobs_running, jobs_waiting
           (net_*, disk_read/write and power are for the time since the row before; peakcut_cpu_s is all processor
           time PeakCut and the programs it ran have used since it started, so the difference between two rows is
           exactly what was used between them)
  procs    t, kind, count, cpu_pct, ram_mb, read_mb, write_mb     (cpu_pct: share of the whole machine, 0-100)
  disk     t, folder, gb                                          (every 5 minutes: the data folder, piece by piece)
  ai_calls t, provider, model, purpose, creator, place, seconds, input, cache_read, cache_write, output, thinking,
           input_text, input_audio, input_image, input_video, total, raw
           (input: tokens read at the full price, never counting cached ones; cache_read: tokens served from the
           service's cache; cache_write: tokens put into it; output: the answer; thinking: the model's reasoning, when
           the service counts it apart (Anthropic counts it inside output); input_text, input_audio... : what was
           read by kind, cached or not; raw: what the service sent, untouched)
  work     t, kind, seconds, media_s, lang, detail                (kind: "speech" or "render"; media_s: the audio
           or clip length it was done for)

Power comes from the processor's own energy counter (Intel RAPL), which Linux lets only the administrator read
unless told otherwise (see README). Without it, the power columns are empty and everything else still works."""
import json
import os
import queue
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

from . import config

ON = config.env("PEAKCUT_METRICS", "1") != "0"
EVERY = max(2.0, float(config.env("PEAKCUT_METRICS_EVERY", "10") or 10))
DISK_EVERY = 300
_q: "queue.Queue" = queue.Queue()
_started = False
_RAPL = Path("/sys/class/powercap")
_BAT = Path("/sys/class/power_supply")

SCHEMA = """
CREATE TABLE IF NOT EXISTS machine (t REAL, every_s REAL, cpu_pct REAL, ram_used_mb REAL, ram_total_mb REAL,
    swap_used_mb REAL, disk_free_gb REAL, net_in_mb REAL, net_out_mb REAL, disk_read_mb REAL, disk_write_mb REAL,
    cpu_temp_c REAL, power_pkg_w REAL, power_cores_w REAL, power_uncore_w REAL, on_battery INTEGER, battery_pct REAL,
    battery_w REAL, peakcut_cpu_s REAL, recordings INTEGER, jobs_running INTEGER, jobs_waiting INTEGER);
CREATE TABLE IF NOT EXISTS procs (t REAL, kind TEXT, count INTEGER, cpu_pct REAL, ram_mb REAL, read_mb REAL, write_mb REAL);
CREATE TABLE IF NOT EXISTS disk (t REAL, folder TEXT, gb REAL);
CREATE TABLE IF NOT EXISTS ai_calls (t REAL, provider TEXT, model TEXT, purpose TEXT, creator TEXT, place TEXT,
    seconds REAL, input INTEGER, cache_read INTEGER, cache_write INTEGER, output INTEGER, thinking INTEGER,
    input_text INTEGER, input_audio INTEGER, input_image INTEGER, input_video INTEGER, total INTEGER, raw TEXT);
CREATE TABLE IF NOT EXISTS work (t REAL, kind TEXT, seconds REAL, media_s REAL, lang TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS machine_t ON machine (t);
CREATE INDEX IF NOT EXISTS procs_t ON procs (t);
CREATE INDEX IF NOT EXISTS ai_calls_t ON ai_calls (t);
CREATE INDEX IF NOT EXISTS work_t ON work (t);
"""


def path() -> Path:
    return config.DATA_DIR / "metrics.db"


# ---------------------------------------------------------------- written as things happen (from any thread)
def ai_call(info: dict, purpose: str, creator=None, place: str = ""):
    """One AI call: `info` is what studio/ai.py noted about it (ai.take_note())."""
    if not ON or not info:
        return
    t = info.get("tokens") or {}
    _q.put(("ai_calls", (time.time(), info.get("provider", ""), info.get("model", ""), str(purpose or "")[:60],
                         creator, str(place or "")[:200], round(float(info.get("seconds") or 0), 3),
                         *(int(t.get(k) or 0) for k in ("input", "cache_read", "cache_write", "output", "thinking",
                                                        "input_text", "input_audio", "input_image", "input_video", "total")),
                         json.dumps(info.get("raw") or {}, ensure_ascii=False)[:4000])))


def work(kind: str, seconds: float, media_s: float = 0.0, lang: str = "", detail: str = ""):
    """A piece of work done here: speech turned into text, or a clip drawn."""
    if ON:
        _q.put(("work", (time.time(), kind, round(float(seconds), 3), round(float(media_s or 0), 2), lang or "", str(detail or "")[:200])))


# ---------------------------------------------------------------- the numbers looked at every few seconds
def _read(p: Path):
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return None


def _rapl_zones() -> dict:
    """The processor's energy counters this user may read: {"pkg"|"cores"|"uncore": (counter file, wraps at)}."""
    names = {"package-0": "pkg", "core": "cores", "uncore": "uncore"}
    out = {}
    for z in sorted(_RAPL.glob("intel-rapl:*")):
        try:
            name = (z / "name").read_text().strip()
        except OSError:
            continue
        key = names.get(name)
        if key and key not in out and _read(z / "energy_uj") is not None:
            out[key] = (z / "energy_uj", _read(z / "max_energy_range_uj") or 2 ** 32)
    return out


def _battery():
    """(on battery, percent, watts drawn from it) on a laptop; Nones elsewhere."""
    for b in _BAT.glob("BAT*"):
        status = (b / "status").read_text().strip() if (b / "status").is_file() else ""
        pct = _read(b / "capacity")
        watts = None
        if (b / "power_now").is_file():
            watts = (_read(b / "power_now") or 0) / 1e6
        elif (b / "current_now").is_file() and (b / "voltage_now").is_file():
            watts = (_read(b / "current_now") or 0) * (_read(b / "voltage_now") or 0) / 1e12
        return int(status == "Discharging"), pct, round(watts, 2) if watts is not None else None
    return None, None, None


def _kind(name: str, cmd: list) -> str:
    n = (name or "").lower()
    if n.startswith(("ffmpeg", "ffprobe")):
        return "ffmpeg"
    if "yt-dlp" in n or "yt_dlp" in " ".join(cmd[:3]).lower():
        return "yt-dlp"
    if "streamlink" in n:
        return "streamlink"
    if "studio.recorder" in " ".join(cmd):
        return "recorder"
    if n.startswith("python"):
        return "python"
    return "other"


def _folder_gb(p: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(p, onerror=lambda e: None):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return round(total / 1e9, 3)


class _Watch:
    def __init__(self, psutil):
        self.ps = psutil
        self.me = psutil.Process()
        self.ncpu = psutil.cpu_count() or 1
        self.procs: dict = {}            # pid -> psutil.Process, kept so each one's processor share can be measured
        self.io: dict = {}               # pid -> (bytes read, bytes written) last time
        self.rapl = _rapl_zones()
        self.energy = {k: _read(f) for k, (f, _w) in self.rapl.items()}
        self.net = psutil.net_io_counters()
        self.dio = psutil.disk_io_counters()
        self.last = time.time()
        psutil.cpu_percent(None)

    def _tree(self) -> list:
        """PeakCut and every program it is running now, and the recorder service if there is one."""
        out = [self.me]
        try:
            out += self.me.children(recursive=True)
        except self.ps.Error:
            pass
        try:
            rec = json.loads((config.DATA_DIR / "recorder" / "recorder.ready").read_text())
            r = self.ps.Process(int(rec["pid"]))
            out += [r] + r.children(recursive=True)
        except (OSError, ValueError, KeyError, TypeError, self.ps.Error):
            pass
        return out

    def sample(self):
        ps, now = self.ps, time.time()
        span = max(0.001, now - self.last)
        groups, seen, live_cpu = {}, set(), 0.0
        for p in self._tree():
            pid = p.pid
            if pid in seen:
                continue
            seen.add(pid)
            p = self.procs.setdefault(pid, p)
            try:
                with p.oneshot():
                    kind = "peakcut" if pid == self.me.pid else _kind(p.name(), p.cmdline())
                    cpu = p.cpu_percent(None) / self.ncpu
                    ram = p.memory_info().rss / 1e6
                    ct = p.cpu_times()
                    # its own time, and that of the programs it ran and has finished with (the system adds those
                    # to it), so a program that ends moves its time to its parent's count instead of losing it
                    used = ct.user + ct.system + getattr(ct, "children_user", 0.0) + getattr(ct, "children_system", 0.0)
                    try:
                        io = p.io_counters()
                        rb, wb = io.read_bytes, io.write_bytes
                    except (ps.Error, AttributeError):
                        rb = wb = None
            except ps.Error:
                continue
            live_cpu += used
            g = groups.setdefault(kind, [0, 0.0, 0.0, 0.0, 0.0])
            g[0] += 1
            g[1] += cpu
            g[2] += ram
            if rb is not None:
                r0, w0 = self.io.get(pid, (rb, wb))
                g[3] += max(0, rb - r0) / 1e6
                g[4] += max(0, wb - w0) / 1e6
                self.io[pid] = (rb, wb)
        for pid in [x for x in self.procs if x not in seen]:     # finished since last time
            self.procs.pop(pid, None)
            self.io.pop(pid, None)
        rows = [("procs", (now, k, g[0], round(g[1], 2), round(g[2], 1), round(g[3], 2), round(g[4], 2)))
                for k, g in sorted(groups.items())]

        vm, sw = ps.virtual_memory(), ps.swap_memory()
        net, dio = ps.net_io_counters(), ps.disk_io_counters()
        mb = lambda a, b, f: round((getattr(a, f) - getattr(b, f)) / 1e6, 3) if a and b else None   # noqa: E731
        temp = None
        try:
            t = ps.sensors_temperatures()
            temp = next((x.current for k in ("coretemp", "k10temp", "zenpower", "cpu_thermal") for x in t.get(k, [])), None)
        except (AttributeError, OSError):
            pass
        watts = {}
        for k, (f, wrap) in self.rapl.items():
            e = _read(f)
            if e is not None and self.energy.get(k) is not None:
                d = e - self.energy[k]
                if d < 0:
                    d += wrap
                watts[k] = round(d / 1e6 / span, 2)
            self.energy[k] = e
        on_bat, bat_pct, bat_w = _battery()
        try:
            disk_free = round(shutil.disk_usage(config.DATA_DIR).free / 1e9, 2)
        except OSError:
            disk_free = None
        rec = running = waiting = None
        try:
            from . import jobs, live
            rec, running, waiting = len(live.active()), jobs.running_now(), jobs.waiting_total()
        except Exception:  # noqa: BLE001 - only numbers to note; never a reason to stop
            pass
        rows.append(("machine", (now, round(span, 2), ps.cpu_percent(None), round(vm.used / 1e6), round(vm.total / 1e6),
                                 round(sw.used / 1e6), disk_free, mb(net, self.net, "bytes_recv"), mb(net, self.net, "bytes_sent"),
                                 mb(dio, self.dio, "read_bytes"), mb(dio, self.dio, "write_bytes"), temp,
                                 watts.get("pkg"), watts.get("cores"), watts.get("uncore"), on_bat, bat_pct, bat_w,
                                 round(live_cpu, 2),
                                 rec, running if isinstance(running, int) else None, waiting if isinstance(waiting, int) else None)))
        self.net, self.dio, self.last = net, dio, now
        return rows


def _disk_rows() -> list:
    """The data folder piece by piece: each top folder, and each creator's own folder (their recordings and clips)."""
    now, out, d = time.time(), [], config.DATA_DIR
    try:
        for p in sorted(d.iterdir()):
            if p.is_dir():
                out.append(("disk", (now, p.name, _folder_gb(p))))
        for c in sorted(config.USERS_DIR.glob("*/creators/*")):
            out.append(("disk", (now, f"creators/{c.name}", _folder_gb(c))))
        db = sum(f.stat().st_size for f in d.glob("*.db*") if f.is_file())
        out.append(("disk", (now, "databases", round(db / 1e9, 3))))
    except OSError:
        pass
    return out


_COLS = {"machine": 22, "procs": 7, "disk": 3, "ai_calls": 18, "work": 6}


def _write(con, rows):
    for table, vals in rows:
        con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * _COLS[table])})", vals)
    con.commit()


def _loop():
    try:
        import psutil
    except ImportError:
        psutil = None
        print("  PeakCut's resource notes: psutil is missing (pip install psutil), so only AI calls and work are noted.", flush=True)
    path().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path(), check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    watch = _Watch(psutil) if psutil else None
    if watch and not watch.rapl and sys.platform.startswith("linux") and any(_RAPL.glob("intel-rapl:*")):
        print("  PeakCut's resource notes: the processor's power counter can only be read by the administrator, so "
              "power is not noted. See README, \"What PeakCut costs this computer\".", flush=True)
    next_disk = 0.0
    while True:
        stop_at = time.time() + EVERY
        rows = []
        try:
            if watch:
                rows += watch.sample()
            if time.time() >= next_disk:
                rows += _disk_rows()
                next_disk = time.time() + DISK_EVERY
        except Exception as e:  # noqa: BLE001 - a number that couldn't be read is skipped, never the app
            print(f"  PeakCut's resource notes: {e}", flush=True)
        while True:
            try:
                rows.append(_q.get(timeout=max(0.0, stop_at - time.time())))
            except queue.Empty:
                break
        try:
            _write(con, rows)
        except sqlite3.Error as e:
            print(f"  PeakCut's resource notes couldn't be saved: {e}", flush=True)


def start():
    """Begin noting, in the background (once)."""
    global _started
    if not ON or _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="metrics").start()

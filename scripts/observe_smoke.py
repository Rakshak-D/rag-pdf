"""Observe the isolated Windows -Smoke build only. Requires psutil."""
import statistics
import time
from pathlib import Path

import psutil


def observe():
    base = Path(".local-temp").resolve()
    start = time.monotonic()
    while time.monotonic() - start < 180:
        for app in psutil.process_iter(["name", "exe"]):
            if app.info["name"] != "Smoke.exe" or not app.info["exe"]:
                continue
            if Path(app.info["exe"]).parent.parent != base:
                continue
            samples = []
            children = set()
            totals = {}
            while app.is_running():
                try:
                    live = [app, *app.children(recursive=True)]
                except psutil.NoSuchProcess:
                    break
                children.update(live)
                rss = 0
                for proc in live:
                    try:
                        rss += proc.memory_info().rss
                        times = proc.cpu_times()
                        totals[proc] = times.user + times.system
                    except psutil.NoSuchProcess:
                        continue
                samples.append((time.monotonic(), rss, sum(totals.values())))
                time.sleep(.1)
            if len(samples) < 24:
                raise RuntimeError("Insufficient samples")
            idle = samples[-24:-4]
            print("peak MiB", max(s[1] for s in samples) / 2**20,
                  "idle MiB", statistics.median(s[1] for s in idle) / 2**20,
                  "CPU % of one core", 100 * (idle[-1][2] - idle[0][2]) / (idle[-1][0] - idle[0][0]))
            time.sleep(3)
            print("remaining observed processes", sum(p.is_running() for p in children))
            return
        time.sleep(.15)
    raise TimeoutError("No matching smoke process")


if __name__ == "__main__":
    observe()

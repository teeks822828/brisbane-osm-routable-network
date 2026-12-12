"""One command to build or refresh the Brisbane OSM car network:
download -> extract -> streets/turns -> clearances -> traffic -> network.

  python -I scripts/run_pipeline.py [--skip-download] [--refit-traffic]
        [--from STEP]

Steps (each a script in this folder, run with this same interpreter):
  download   Geofabrik australia-latest.osm.pbf (+ .md5 check); skipped
             when the remote MD5 equals the local file's
  extract    01_extract_osm.py      Brisbane bbox ways/nodes/restrictions
  streets    02_build_streets.py    BrisbaneOSM.gdb Streets + Turns
                                    (+ data/overrides.csv local fixes)
  clearance  14_clearances.py       public low-clearance data -> maxheight_m
  network    04_build_network.py    free-flow network (needed to map TMR)
  tmr        06_tmr_profiles.py     TMR Bluetooth CSVs -> link profiles
  tmrmap     07_traffic.py map      TMR links -> network edges
  fit        08_fit_tmr.py          road-class traffic factors from TMR
                                    (only with --refit-traffic; otherwise
                                    the shipped data/traffic_params.json)
  traffic    07_traffic.py tables   DailyProfiles + Streets_DailyProfiles
  network2   04_build_network.py    network with historical traffic
  clean      09_clean_metadata.py   strip geoprocessing history (local
                                    paths) from the gdb metadata, compact
Logs go to logs/pipeline_YYYYMMDD_HHMM.log. Close ArcGIS Pro first (or
remove the network layers from its maps): the network dataset is deleted
and rebuilt.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

PBF_URL = "https://download.geofabrik.de/australia-oceania/australia/australia-latest.osm.pbf"
PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
STEPS = ["download", "extract", "streets", "clearance", "network", "tmr",
         "tmrmap", "fit", "traffic", "network2", "clean"]


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def download(log):
    remote = requests.get(PBF_URL + ".md5", timeout=60).text.split()[0]
    if os.path.exists(C.PBF) and md5(C.PBF) == remote:
        log(f"PBF unchanged (md5 {remote}); skip download")
        return
    os.makedirs(os.path.dirname(C.PBF), exist_ok=True)
    tmp = C.PBF + ".part"
    with requests.get(PBF_URL, stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for b in r.iter_content(1 << 22):
                f.write(b)
    if md5(tmp) != remote:
        raise SystemExit("downloaded PBF fails its MD5 check")
    os.replace(tmp, C.PBF)
    log(f"downloaded {os.path.getsize(C.PBF) / 1e6:.0f} MB, md5 ok")


def run(log, *args):
    cmd = [PY, "-I", os.path.join(HERE, args[0]), *args[1:]]
    log("$ " + " ".join(cmd[2:]))
    p = subprocess.run(cmd, capture_output=True, text=True)
    log(p.stdout[-4000:])
    if p.returncode:
        log(p.stderr[-4000:])
        raise SystemExit(f"step failed: {' '.join(args)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--refit-traffic", action="store_true")
    ap.add_argument("--from", dest="start", default="download",
                    choices=STEPS)
    a = ap.parse_args()
    os.makedirs(os.path.join(C.ROOT, "logs"), exist_ok=True)
    lp = os.path.join(C.ROOT, "logs",
                      time.strftime("pipeline_%Y%m%d_%H%M.log"))
    lf = open(lp, "w", encoding="utf-8")

    def log(msg):
        print(msg, flush=True)
        lf.write(msg + "\n")
        lf.flush()

    plan = {
        "download": lambda: None if a.skip_download else download(log),
        "extract": lambda: run(log, "01_extract_osm.py"),
        "streets": lambda: run(log, "02_build_streets.py"),
        "clearance": lambda: run(log, "14_clearances.py"),
        "network": lambda: run(log, "07_traffic.py", "drop") or
        run(log, "04_build_network.py"),
        "tmr": lambda: run(log, "06_tmr_profiles.py"),
        "tmrmap": lambda: run(log, "07_traffic.py", "map"),
        "fit": lambda: a.refit_traffic and run(log, "08_fit_tmr.py"),
        "traffic": lambda: run(log, "07_traffic.py", "tables"),
        "network2": lambda: run(log, "04_build_network.py"),
        "clean": lambda: run(log, "09_clean_metadata.py"),
    }
    t0 = time.time()
    for step in STEPS[STEPS.index(a.start):]:
        log(f"== {step}  ({time.time() - t0:.0f}s)")
        plan[step]()
    log(f"pipeline finished in {(time.time() - t0) / 60:.1f} min; log {lp}")


if __name__ == "__main__":
    main()

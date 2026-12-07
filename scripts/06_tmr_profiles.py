"""Step 4a: typical 15-minute travel-time profiles from the TMR priority-route
Bluetooth data (Feb-Jul 2023 months in data/tmr).

Output data/tmr/link_profiles.json:
  {link: {"origin": [lon, lat], "dest": [lon, lat], "desc": str,
          "ff_s": free-flow seconds (fastest typical slot),
          "wkday_s": [96 median seconds], "wkend_s": [96],
          "n_wkday": obs, "n_wkend": obs}}
Slot k covers k*15 .. k*15+15 minutes after midnight (the TMR timestamp is
the END of the interval).  Zero means no data.  QLD public holidays are
dropped; outliers above 4x the link median are dropped.
Run: brn-osm\\python.exe -I scripts\\06_tmr_profiles.py
"""
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as C  # noqa: E402

TMR = os.path.join(C.DATA, "tmr")
OUT = os.path.join(TMR, "link_profiles.json")
SLOTS = 96
MIN_OBS = 6
HOLIDAYS = {"2023-05-01"}  # Labour Day (QLD) inside the months we have


def parse_times(col: pd.Series) -> pd.Series:
    a = pd.to_datetime(col, format="%d/%m/%Y %H:%M", errors="coerce")
    miss = a.isna()
    if miss.any():
        a[miss] = pd.to_datetime(col[miss].str.replace(r"\.\d+ ", " ",
                                                       regex=True),
                                 format="%d/%b/%y %I:%M:%S %p",
                                 errors="coerce")
    return a


def load() -> pd.DataFrame:
    frames = []
    for p in sorted(glob.glob(os.path.join(TMR, "*travel-times*.csv"))):
        df = pd.read_csv(p, dtype=str)
        df.columns = [c.strip().strip("'\"") for c in df.columns]
        end = parse_times(df["INTERVAL_END"])
        if end.isna().mean() > 0.01:
            raise ValueError(f"unparsed timestamps in {p}")
        start = end - pd.Timedelta(minutes=15)
        long = (df.drop(columns=["INTERVAL_END"])
                .assign(start=start).melt(id_vars="start", var_name="link",
                                          value_name="sec"))
        long["sec"] = pd.to_numeric(long["sec"], errors="coerce")
        frames.append(long[long["sec"] > 0])
        print(os.path.basename(p), len(df), "intervals")
    d = pd.concat(frames, ignore_index=True)
    d = d[~d["start"].dt.strftime("%Y-%m-%d").isin(HOLIDAYS)]
    d["slot"] = d["start"].dt.hour * 4 + d["start"].dt.minute // 15
    d["wkend"] = d["start"].dt.dayofweek >= 5
    med = d.groupby("link")["sec"].transform("median")
    return d[d["sec"] <= 4 * med]


def profile(g: pd.DataFrame) -> tuple:
    s = g.groupby("slot")["sec"].agg(["median", "count"])
    s = s[s["count"] >= MIN_OBS]["median"].reindex(range(SLOTS))
    if s.notna().sum() < SLOTS // 2:
        return None, int(len(g))
    # circular fill + 3-slot smoothing
    ext = pd.concat([s, s, s], ignore_index=True).interpolate(
        limit_direction="both")
    ext = ext.rolling(3, center=True, min_periods=1).mean()
    return [round(float(v), 2) for v in ext[SLOTS:2 * SLOTS]], int(len(g))


def main() -> None:
    d = load()
    det = pd.read_csv(os.path.join(TMR,
                                   "priority-route-link-details-april-2023"
                                   ".csv"), dtype={"link_details": str})
    det["link"] = det["link_details"].str.strip()
    det = det.set_index("link")
    out, skipped = {}, []
    for link, g in d.groupby("link"):
        if link not in det.index:
            skipped.append((link, "no link details"))
            continue
        wd, nwd = profile(g[~g["wkend"]])
        we, nwe = profile(g[g["wkend"]])
        if wd is None:
            skipped.append((link, f"sparse weekday data ({nwd} obs)"))
            continue
        if we is None:
            we = wd
        allm = np.array(wd + we)
        ff = float(np.median(np.sort(allm)[:4]))
        r = det.loc[link]
        out[link] = {"origin": [float(r.origin_longitude),
                                float(r.origin_latitude)],
                     "dest": [float(r.dest_longitude),
                              float(r.dest_latitude)],
                     "desc": f"{r.origin_desc} -> {r.dest_desc}",
                     "ff_s": round(ff, 2), "wkday_s": wd, "wkend_s": we,
                     "n_wkday": nwd, "n_wkend": nwe}
    json.dump(out, open(OUT, "w"), indent=0)
    print(f"links with profiles {len(out)}  skipped {len(skipped)}")
    for s in skipped[:20]:
        print("  skip", s)
    am = [max(v["wkday_s"][28:36]) / v["ff_s"] for v in out.values()]
    pm = [max(v["wkday_s"][64:74]) / v["ff_s"] for v in out.values()]
    print("median AM peak / free-flow", round(float(np.median(am)), 2),
          " PM", round(float(np.median(pm)), 2))


if __name__ == "__main__":
    main()

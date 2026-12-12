# Brisbane OSM car network

This is a routable car (and bus) network for Brisbane, for ArcGIS Pro Network Analyst (Route, VRP, Closest Facility, Service Area, OD Cost Matrix). It's built from OpenStreetMap plus public Queensland traffic and clearance data. It comes in two parts:

- **The dataset:** `BrisbaneOSM.gdb` (file geodatabase) and `tod_windows.json`. It's published as a zip on the Releases page.
- **The code:** the scripts in this repository, which rebuild or refresh the dataset from the latest OSM data.

## Disclaimer

**Please read this before you use the network.**

- The dataset and code are provided **"as is", with no warranty of any kind**. There is no guarantee that they are accurate, complete or up to date.
- **Don't use it for navigation or anything safety-critical.** It's a planning and analysis dataset, not a navigation product.
- **It will contain errors.** Expect wrong or missing turn restrictions, wrong one-way streets, missing closures, roadworks and new roads, wrong speeds or height limits, and data that has gone out of date.
- **Always check on the ground, and obey road signs, signals and the law.** Where the network and the road disagree, the road is right.
- **The authors and contributors accept no liability** for any loss, damage, injury or cost from any use or misuse of the dataset or code, by you or anyone else.
- This is an **independent project**. It isn't affiliated with, endorsed by or supported by any government agency, council, transport authority, software vendor or OpenStreetMap. Data from public sources is used under their open licences (see [ATTRIBUTION.md](ATTRIBUTION.md)). That use doesn't mean those publishers endorse this project.

## The dataset

| Item | What it is |
|---|---|
| `Transport/Streets` | Road segments split at junctions. Fields include OSM id, name, highway class, oneway, speed and free-flow minutes per direction, access, toll, ferry, z-levels, and vehicle limits (`maxheight_m`, `maxweight_t`, `maxlength_m`). |
| `Transport/Turns` | Turn restrictions converted from OSM, including timed bans (`tod_win`). |
| `Transport/BrisbaneOSM_ND` | The network dataset, already built. |
| `DailyProfiles`, `Streets_DailyProfiles` | Historical traffic: 15-minute weekday and weekend speed profiles. |
| `TMR_Links` | The TMR Bluetooth links used for traffic, for reference. |
| `tod_windows.json` | Time windows of the timed turn bans. |

- **Coverage:** Brisbane City plus about 15 km around it (152.65 to 153.35 E, 27.15 to 27.80 S).
- **Coordinate system:** GDA2020 / MGA zone 56 (EPSG:7856).
- **Requirements:** ArcGIS Pro 3.x with the Network Analyst extension.

### Travel modes

| Mode | Use it for |
|---|---|
| Driving Time | Car routing with historical traffic. Set a departure time to get time-of-day travel times. |
| Driving Time Free-flow | Car routing on empty roads. |
| Driving Distance | Shortest route by distance. |
| Bus | Buses. It can use busways and bus lanes, and it avoids structures lower than the vehicle height (parameter `Vehicle Height (meters)`, default 3.5). |

### Timed turn bans

Some turns are banned only at certain times, for example "no right turn Mon–Fri 07:00–09:00". These are restriction attributes named `TOD Turns n`, and they're **off** in every travel mode. To switch on the bans in force at your departure time, use either:

- the **Apply timed turn bans** tool in `tools/Brisbane Network Tools.pyt`;
- `tools/tod.py` from Python, with `tod.mode_for(nd, "Driving Time", when)`.

Public holidays are ignored.

### How travel times are made

- **Free-flow speeds:** OSM `maxspeed`, or a default per road class, plus delays at signals, stop signs, give-way signs and turns.
- **Main corridors:** roads covered by a TMR Bluetooth link use that link's observed 15-minute travel times. These come from the Feb–Jul 2023 months of TMR's 2022–23 data release.
- **Other roads:** every other road gets a road-class profile, `time multiplier = a + b × congestion index`. The congestion index is the median TMR congestion for motorways or for arterials. `a` and `b` per road class are fitted on the TMR links by `scripts/08_fit_tmr.py` and stored in `data/traffic_params.json`. Classes with too few TMR links borrow from the class above: secondary, tertiary and CBD streets use the primary-road values. Local streets use a mild default (posted speed, small peak effect).

### Local fixes

`data/overrides.csv` lists a few corrections applied on top of OSM, each with its reason. Examples are a carriageway missing its oneway tag and outdated turn bans. Everything else is OSM as is. Set `BRN_OVERRIDES=none` to build from OSM only.

### Limitations

- There's no live traffic and there are no road closures. Traffic data is from 2023.
- OSM errors carry through, except for the fixes listed above.
- Timed bans are off unless you switch them on, and holidays are ignored.

## Rebuilding or refreshing the dataset

You need ArcGIS Pro 3.x with Network Analyst, and a clone of Pro's Python environment with `osmium` (pyosmium), `requests`, `numpy` and `pandas` added.

```
python -I scripts/run_pipeline.py                  # download OSM, rebuild everything
python -I scripts/run_pipeline.py --skip-download  # reuse data/osm/australia-latest.osm.pbf
python -I scripts/run_pipeline.py --refit-traffic  # also refit data/traffic_params.json
python -I scripts/run_pipeline.py --from network   # restart from a step
```

The steps are:

1. **download:** the Geofabrik Australia extract, with an MD5 check.
2. **extract:** keep the Brisbane box.
3. **streets:** build Streets and Turns, and apply `data/overrides.csv`.
4. **clearance:** add public low-clearance data.
5. **network:** build the free-flow network.
6. **tmr:** make the TMR link profiles.
7. **tmrmap:** map the TMR links onto the network.
8. **fit:** refit the road-class factors (optional, `--refit-traffic`).
9. **traffic:** write the traffic tables.
10. **network2:** build the final network.
11. **clean:** strip local paths from the gdb metadata and compact it.

The OSM download is about 1 GB, and Geofabrik can be slow at times. If it is, download https://download.geofabrik.de/australia-oceania/australia/australia-latest.osm.pbf yourself, save it as `data/osm/australia-latest.osm.pbf` (create the folder if needed), and run with `--skip-download`.

Close ArcGIS Pro (or remove the network layers) first: the network dataset is deleted and rebuilt. Build statistics go to `build_logs/` and run logs to `logs/`.

The TMR Bluetooth CSVs are in `data/tmr/`. To use newer months, download them from the TMR dataset (see ATTRIBUTION.md) into the same folder.

## Licence

- **Data:** ODbL 1.0, © OpenStreetMap contributors. Other sources are credited in [ATTRIBUTION.md](ATTRIBUTION.md).
- **Code:** MIT.

See [LICENSE](LICENSE).

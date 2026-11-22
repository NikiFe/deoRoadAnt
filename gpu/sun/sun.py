"""Shade and open sky on every square metre of Olomouc's streets on a July day, on a GPU.

Input: input/heights.npz, the height of buildings and tree crowns on a 1 m grid of the city (Czech
national grid, EPSG:5514), made by the project's pipeline (export/gpu_heights.py).

  shade    for each hour from 8:00 to 19:00 (summer time) on 15 July, the sun's position is worked out
           (NOAA's formulas) and every cell is tested: is there a building or a crown towards the sun
           that rises above the line to it? A shadow is traced up to 300 m. Under a crown counts as shade.
  sky      the sky view factor at eye height (1.5 m): the share of the sky a person sees, from the
           highest obstacle in 16 directions up to 100 m away (1 - mean sine of the horizon angle).
           A narrow street between tall houses holds the day's heat; an open one cools at night.

The city is done in blocks of 2 048 m with 300 m around each, so a block already done is skipped and
the run can be stopped and started again. Results: out/blocks/<i>_<j>.npz, then out/sun.npz with three
1 m grids (uint8): shade_hours (of 12), shade_pm_hours (14:00 to 18:00, of 5) and sky (0..255 = 0..1).
At the end everything is zipped into sun_out.zip.

Usage:
  python sun.py --limit 1     a quick test on one block in the centre, with a picture in out/qa
  python sun.py               the whole city
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
import time
import zipfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
LAT, LON = 49.594, 17.251
DAY = dt.date(2026, 7, 15)
HOURS = list(range(8, 20))  # local summer time, UTC+2
PM = {14, 15, 16, 17, 18}
BLOCK = 2048
MARGIN = 300  # longest shadow and horizon traced (m)
SKY_REACH = 100
SKY_DIRS = 16
EYE_M = 1.5


def sun_position(day: dt.date, hour_local: float) -> tuple[float, float]:
    """Azimuth (degrees clockwise from north) and elevation (degrees) of the sun (NOAA's formulas)."""
    n = day.timetuple().tm_yday
    hour_utc = hour_local - 2
    g = 2 * math.pi / 365 * (n - 1 + (hour_utc - 12) / 24)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour_utc * 60 + eqtime + 4 * LON
    ha = math.radians(tst / 4 - 180)
    lat = math.radians(LAT)
    zen = math.acos(max(-1.0, min(1.0, math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(ha))))
    az = math.degrees(math.atan2(math.sin(ha), math.cos(ha) * math.sin(lat) - math.tan(decl) * math.cos(lat))) + 180
    return az % 360, 90 - math.degrees(zen)


def pick_device(want: str):
    import torch

    if want in ("auto", "cuda") and torch.cuda.is_available():
        return torch.device("cuda"), f"GPU {torch.cuda.get_device_name(0)} (ROCm/CUDA)"
    if want in ("auto", "directml"):
        try:
            import torch_directml

            return torch_directml.device(), f"GPU {torch_directml.device_name(0)} (DirectML)"
        except Exception:
            if want == "directml":
                raise
    torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))
    return torch.device("cpu"), "CPU (no GPU found: expect several hours)"


def block(h: np.ndarray, kind: np.ndarray, r0: int, c0: int, device, suns) -> dict[str, np.ndarray]:
    """Shade hours, afternoon shade hours and sky view for one block (rows r0.., cols c0..)."""
    import torch

    H, W = h.shape
    R, C = min(BLOCK, H - r0), min(BLOCK, W - c0)
    # the block with its margin; outside the grid is open ground
    pad = np.zeros((R + 2 * MARGIN, C + 2 * MARGIN), np.float32)
    a0, a1 = max(0, r0 - MARGIN), min(H, r0 + R + MARGIN)
    b0, b1 = max(0, c0 - MARGIN), min(W, c0 + C + MARGIN)
    pad[a0 - (r0 - MARGIN): a1 - (r0 - MARGIN), b0 - (c0 - MARGIN): b1 - (c0 - MARGIN)] = h[a0:a1, b0:b1]
    T = torch.from_numpy(pad).to(device)
    top = float(pad.max())
    core_kind = kind[r0:r0 + R, c0:c0 + C]
    crown = torch.from_numpy(core_kind == 2).to(device)

    shade = torch.zeros((R, C), dtype=torch.float32, device=device)
    shade_pm = torch.zeros((R, C), dtype=torch.float32, device=device)
    for hour, az, el in suns:
        t = math.tan(math.radians(el))
        reach = min(MARGIN, int(math.ceil(top / t)) + 1)
        dx, dy = math.sin(math.radians(az)), -math.cos(math.radians(az))  # columns east, rows south
        S = torch.full((R, C), -1.0, device=device)
        seen = set()
        for d in range(1, reach + 1):
            dr, dc = int(round(d * dy)), int(round(d * dx))
            if (dr, dc) in seen:
                continue
            seen.add((dr, dc))
            S = torch.maximum(S, T[MARGIN + dr: MARGIN + dr + R, MARGIN + dc: MARGIN + dc + C] - d * t)
        lit = (S <= 0.3) & ~crown  # the ground at the cell sees the sun over everything towards it
        shade += (~lit).float()
        if hour in PM:
            shade_pm += (~lit).float()

    sky = torch.zeros((R, C), dtype=torch.float32, device=device)
    for k in range(SKY_DIRS):
        a = 2 * math.pi * k / SKY_DIRS
        dx, dy = math.sin(a), -math.cos(a)
        best = torch.zeros((R, C), device=device)
        seen = set()
        for d in range(1, SKY_REACH + 1):
            dr, dc = int(round(d * dy)), int(round(d * dx))
            if (dr, dc) in seen:
                continue
            seen.add((dr, dc))
            dist = math.hypot(dr, dc)
            best = torch.maximum(best, (T[MARGIN + dr: MARGIN + dr + R, MARGIN + dc: MARGIN + dc + C] - EYE_M) / dist)
        sky += torch.sin(torch.atan(best))
    sky = 1 - sky / SKY_DIRS
    sky = torch.where(crown, sky * 0.3, sky)  # under a crown little sky is seen

    return {
        "shade_hours": shade.round().clamp(0, 255).to(torch.uint8).cpu().numpy(),
        "shade_pm_hours": shade_pm.round().clamp(0, 255).to(torch.uint8).cpu().numpy(),
        "sky": (sky.clamp(0, 1) * 255).round().to(torch.uint8).cpu().numpy(),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--heights", default=str(HERE / "input" / "heights.npz"))
    ap.add_argument("--out", default=str(HERE / "out"))
    ap.add_argument("--limit", type=int, default=0, help="only the N blocks nearest the centre (a test)")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "directml", "cpu"])
    a = ap.parse_args()

    out = Path(a.out)
    (out / "blocks").mkdir(parents=True, exist_ok=True)
    (out / "qa").mkdir(parents=True, exist_ok=True)
    z = np.load(a.heights)
    h, kind = z["h"].astype(np.float32), z["kind"]
    x0, y1 = float(z["x0"]), float(z["y1"])
    H, W = h.shape
    suns = [(hr, *sun_position(DAY, hr)) for hr in HOURS]
    suns = [(hr, az, el) for hr, az, el in suns if el > 5]
    print("sun on 15 July: " + ", ".join(f"{hr}:00 {az:.0f} deg az, {el:.0f} deg up" for hr, az, el in suns), flush=True)

    blocks = [(r, c) for r in range(0, H, BLOCK) for c in range(0, W, BLOCK)]
    # the centre first: a run stopped early has the streets that matter most
    cr, cc = H / 2, W / 2
    blocks.sort(key=lambda b: (b[0] + BLOCK / 2 - cr) ** 2 + (b[1] + BLOCK / 2 - cc) ** 2)
    if a.limit:
        blocks = blocks[: a.limit]
    todo = [b for b in blocks if not (out / "blocks" / f"{b[0] // BLOCK}_{b[1] // BLOCK}.npz").exists()]
    import torch

    device, what = pick_device(a.device)
    print(f"{len(blocks)} blocks of {BLOCK} m, {len(todo)} to go; device: {what}; torch {torch.__version__}", flush=True)
    t0 = time.time()
    for k, (r, c) in enumerate(todo):
        if not kind[r:r + BLOCK, c:c + BLOCK].any() and not h[r:r + BLOCK, c:c + BLOCK].any():
            res = {n: np.zeros((min(BLOCK, H - r), min(BLOCK, W - c)), np.uint8) for n in ("shade_hours", "shade_pm_hours")}
            res["sky"] = np.full_like(res["shade_hours"], 255)
        else:
            res = block(h, kind, r, c, device, suns)
        name = f"{r // BLOCK}_{c // BLOCK}"
        np.savez_compressed(out / "blocks" / f"{name}.tmp.npz", **res, r0=r, c0=c)
        os.replace(out / "blocks" / f"{name}.tmp.npz", out / "blocks" / f"{name}.npz")
        if k == 0 or a.limit:
            from PIL import Image

            v = (255 - res["shade_hours"].astype(np.float32) / max(1, len(suns)) * 200).astype(np.uint8)
            Image.fromarray(v).resize((1024, 1024)).save(out / "qa" / f"shade_{name}.png")
            Image.fromarray(res["sky"]).resize((1024, 1024)).save(out / "qa" / f"sky_{name}.png")
        el = time.time() - t0
        print(f"  {k + 1}/{len(todo)} block {name}: {el / (k + 1):.0f} s a block, about {(len(todo) - k - 1) * el / (k + 1) / 60:.0f} min left", flush=True)

    done = [b for b in [(r, c) for r in range(0, H, BLOCK) for c in range(0, W, BLOCK)]
            if (out / "blocks" / f"{b[0] // BLOCK}_{b[1] // BLOCK}.npz").exists()]
    info = {"device": what, "suns": [{"hour": hr, "azimuth": round(az, 1), "elevation": round(el, 1)} for hr, az, el in suns],
            "blocks_done": len(done), "seconds": round(time.time() - t0), "x0": x0, "y1": y1, "cell_m": 1.0}
    (out / "run.json").write_text(json.dumps(info, indent=1))
    if a.limit or len(done) < len(range(0, H, BLOCK)) * len(range(0, W, BLOCK)):
        print("not the whole city yet: run without --limit (it goes on where it stopped)", flush=True)
        return
    full = {n: np.zeros((H, W), np.uint8) for n in ("shade_hours", "shade_pm_hours", "sky")}
    for r, c in done:
        with np.load(out / "blocks" / f"{r // BLOCK}_{c // BLOCK}.npz") as b:
            for n in full:
                full[n][r:r + b[n].shape[0], c:c + b[n].shape[1]] = b[n]
    np.savez_compressed(out / "sun.npz", **full, x0=x0, y1=y1, cell_m=1.0, hours=len(suns), pm_hours=len([s for s in suns if s[0] in PM]))
    zp = out.parent / "sun_out.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as zf:
        zf.write(out / "sun.npz", "sun/out/sun.npz")
        zf.write(out / "run.json", "sun/out/run.json")
        for p in sorted((out / "qa").glob("*.png")):
            zf.write(p, f"sun/out/qa/{p.name}")
    print(f"done in {(time.time() - t0) / 60:.0f} min. Send back {zp} ({zp.stat().st_size / 1e6:.0f} MB).", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("stopped; run the same command again to go on where it stopped", file=sys.stderr)
        sys.exit(1)

"""Trees along the streets of Olomouc from the national aerial photo, on a GPU.

For each 256 m tile listed in input/tiles.csv (Czech national grid, EPSG:5514):
  1. download the photo (CUZK Ortofoto CR, public view service) at 12.5 cm a pixel, with 16 m around
     the tile so a crown on its edge is seen whole;
  2. find tree crowns with DeepForest (weecology/deepforest-tree) at two scales, 60 m and 100 m
     patches: the model learnt forest crowns of 3 to 8 m, the city has young street trees and park
     trees 15 m across. The two sets merge; a box inside a larger one goes, and so does a box that is
     not green inside (a roof, a car);
  3. measure green cover from the colours (excess green index) and tree canopy (green and either
     textured or dark, which a lawn is not) on a 1 m grid;
  4. keep the crowns whose centre lies inside the tile: out/trees/<ix>_<iy>.csv (x, y, width, height in
     metres, score) and the 1 m grids: out/grid/<ix>_<iy>.npz (green, canopy 0..255; crown 0/1).
A tile already done is skipped, so the run can be stopped and started again at any time. Photos are
downloaded ahead of the GPU on a few threads. At the end everything is zipped into trees_out.zip.

Usage (see README.md for the setup):
  python trees.py --limit 3     a quick test on three tiles in the city centre, with pictures in out/qa
  python trees.py               everything (about 1 000 tiles)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import queue
import sys
import threading
import time
import zipfile
from collections import OrderedDict
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
WMS = "https://ags.cuzk.gov.cz/arcgis1/services/ORTOFOTO/MapServer/WMSServer"
TILE_M = 256
MARGIN_M = 16
GRID_M = 1.0  # the green and crown grids


# ---------- photos ----------

def fetch(x0: float, y0: float, x1: float, y1: float, px: int, session: requests.Session, tries: int = 6) -> np.ndarray:
    params = {
        "service": "WMS", "version": "1.1.1", "request": "GetMap", "layers": "0", "styles": "",
        "srs": "EPSG:5514", "bbox": f"{x0},{y0},{x1},{y1}", "width": px, "height": px, "format": "image/jpeg",
    }
    last = ""
    for k in range(tries):
        try:
            r = session.get(WMS, params=params, timeout=90)
            if r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image/"):
                return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = str(e)
        time.sleep(min(60, 2 ** k))
    raise RuntimeError(f"photo download failed ({last})")


# ---------- model ----------

def pick_device(want: str):
    import torch

    if want in ("auto", "cuda") and torch.cuda.is_available():
        # ROCm builds of PyTorch present an AMD card as "cuda"
        return torch.device("cuda"), f"GPU {torch.cuda.get_device_name(0)} (ROCm/CUDA)"
    why = "PyTorch has no ROCm/CUDA build here"
    if want in ("auto", "directml"):
        try:
            import torch_directml

            return torch_directml.device(), f"GPU {torch_directml.device_name(0)} (DirectML)"
        except Exception as e:
            if want == "directml":
                raise
            why += f"; torch_directml is not usable ({type(e).__name__}: {e})"
    print(f"no GPU: {why}.\n  For the AMD card on Windows: Python 3.12 in a fresh virtual environment, then\n"
          "  pip install -r requirements-directml.txt   (torch 2.4.1 with DirectML; see README.md).\n"
          "  Stop with Ctrl+C unless you mean to use the CPU.", flush=True)
    return torch.device("cpu"), "CPU (no GPU found: expect about 2 minutes a tile, 30 hours for all)"


def load_model():
    from deepforest import main

    m = main.deepforest()
    try:
        m.load_model(model_name="weecology/deepforest-tree", revision="main")
    except Exception:
        m.use_release()  # older DeepForest
    return m.model.eval()


def run_model(model, ims, plain: bool):
    """The detector on a batch of patches. On DirectML the network runs on the GPU and the box decoding
    and NMS on the CPU: torchvision's NMS has no DirectML kernel."""
    import torch

    if plain or not hasattr(model, "postprocess_detections"):
        return model(ims)
    original = [tuple(im.shape[-2:]) for im in ims]
    images, _ = model.transform(ims)
    feats = model.backbone(images.tensors)
    if isinstance(feats, torch.Tensor):
        feats = OrderedDict([("0", feats)])
    feats = list(feats.values())
    head = model.head(feats)
    anchors = model.anchor_generator(images, feats)
    head = {k: v.cpu() for k, v in head.items()}
    anchors = [a.cpu() for a in anchors]
    hw = [f.size(2) * f.size(3) for f in feats]
    per_cell = head["cls_logits"].size(1) // sum(hw)
    counts = [n * per_cell for n in hw]
    split_head = {k: list(v.split(counts, dim=1)) for k, v in head.items()}
    split_anchors = [list(a.split(counts)) for a in anchors]
    dets = model.postprocess_detections(split_head, split_anchors, images.image_sizes)
    return model.transform.postprocess(dets, images.image_sizes, original)


def detect(model, device, img: np.ndarray, res: float, patch_m: float, batch: int, plain: bool):
    """Crowns in one photo: boxes (x0, y0, x1, y1 in pixels) and scores, overlaps between patches removed."""
    import torch
    from torchvision.ops import nms

    h, w = img.shape[:2]
    ps = int(round(patch_m / res))
    step = max(1, int(ps * 0.85))

    def starts(n):
        s = list(range(0, max(n - ps, 0) + 1, step))
        if s[-1] + ps < n:
            s.append(n - ps)
        return s

    windows = [(x, y) for y in starts(h) for x in starts(w)]
    boxes, scores = [], []
    for i in range(0, len(windows), batch):
        chunk = windows[i:i + batch]
        ims = [torch.from_numpy(np.ascontiguousarray(img[y:y + ps, x:x + ps])).permute(2, 0, 1).float().div(255).to(device)
               for x, y in chunk]
        with torch.no_grad():
            outs = run_model(model, ims, plain)
        for (x, y), o in zip(chunk, outs):
            b = o["boxes"].detach().cpu().numpy().astype(np.float32)
            if not len(b):
                continue
            b[:, [0, 2]] += x
            b[:, [1, 3]] += y
            boxes.append(b)
            scores.append(o["scores"].detach().cpu().numpy().astype(np.float32))
    if not boxes:
        return np.zeros((0, 4), np.float32), np.zeros(0, np.float32)
    b = np.concatenate(boxes)
    s = np.concatenate(scores)
    keep = nms(torch.from_numpy(b), torch.from_numpy(s), 0.15).numpy()
    return b[keep], s[keep]


def merge_scales(b: np.ndarray, s: np.ndarray, green: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One box per crown from the scales together: overlapping boxes reduced by NMS, a box lying mostly
    inside a larger one dropped, and a box that is not green inside (roof, car, shadow on asphalt) dropped."""
    import torch
    from torchvision.ops import nms

    if not len(b):
        return b, s
    keep = nms(torch.from_numpy(b), torch.from_numpy(s), 0.3).numpy()
    b, s = b[keep], s[keep]
    area = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    order = np.argsort(-area)
    b, s, area = b[order], s[order], area[order]
    drop = np.zeros(len(b), bool)
    for i in range(len(b)):
        if drop[i]:
            continue
        ix0 = np.maximum(b[i, 0], b[i + 1:, 0])
        iy0 = np.maximum(b[i, 1], b[i + 1:, 1])
        ix1 = np.minimum(b[i, 2], b[i + 1:, 2])
        iy1 = np.minimum(b[i, 3], b[i + 1:, 3])
        inter = np.clip(ix1 - ix0, 0, None) * np.clip(iy1 - iy0, 0, None)
        drop[i + 1:] |= inter >= 0.7 * area[i + 1:]
    b, s = b[~drop], s[~drop]
    ok = np.ones(len(b), bool)
    for k, (x0, y0, x1, y1) in enumerate(b.astype(int)):
        cell = green[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)]
        ok[k] = cell.size > 0 and cell.mean() >= 0.3
    return b[ok], s[ok]


# ---------- grids ----------

def green_mask(img: np.ndarray) -> np.ndarray:
    """Green pixels: excess green 2g - r - b on chromatic coordinates. A crown's shaded side is dark but
    still greener than red and blue; only near-black pixels are left out rather than guessed."""
    f = img.astype(np.float32)
    s = f.sum(axis=2) + 1e-6
    exg = (2 * f[..., 1] - f[..., 0] - f[..., 2]) / s
    lit = (exg > 0.06) & (s > 60)
    # clearly greener, not a grey shadow on asphalt where green wins by noise
    shaded = (s > 25) & (s <= 60) & (f[..., 1] > 1.08 * f[..., 0] + 1) & (f[..., 1] > 1.08 * f[..., 2] + 1)
    return lit | shaded


def canopy_mask(img: np.ndarray, green: np.ndarray, res: float) -> np.ndarray:
    """Tree canopy: green and either textured (leaves and their shadows, over about 2 m) or dark green;
    a lawn is bright and smooth."""
    from PIL import ImageFilter

    lum = img.astype(np.float32).mean(axis=2)
    r = max(1, int(round(1.0 / res)))
    im = Image.fromarray(np.clip(lum, 0, 255).astype(np.uint8))
    mean = np.asarray(im.filter(ImageFilter.BoxBlur(r)), np.float32)
    sq = np.asarray(Image.fromarray(np.clip(lum * lum / 255, 0, 255).astype(np.uint8)).filter(ImageFilter.BoxBlur(r)), np.float32) * 255
    std = np.sqrt(np.clip(sq - mean * mean, 0, None))
    return green & ((std > 20) | (lum < 70))


def to_grid(mask: np.ndarray, res: float) -> np.ndarray:
    """Share of the mask in each 1 m cell, 0..255."""
    k = int(round(GRID_M / res))
    h, w = mask.shape
    m = mask[: h // k * k, : w // k * k].reshape(h // k, k, w // k, k).mean(axis=(1, 3))
    return np.round(m * 255).astype(np.uint8)


def crown_grid(boxes_m: np.ndarray, n: int) -> np.ndarray:
    """1 m cells inside a crown (the ellipse in each box); boxes in metres from the tile's top-left corner."""
    g = np.zeros((n, n), np.uint8)
    for x0, y0, x1, y1 in boxes_m:
        cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, max((x1 - x0) / 2, 0.5), max((y1 - y0) / 2, 0.5)
        c0, c1 = max(0, int(cx - rx)), min(n, int(np.ceil(cx + rx)))
        r0, r1 = max(0, int(cy - ry)), min(n, int(np.ceil(cy + ry)))
        if c0 >= c1 or r0 >= r1:
            continue
        yy, xx = np.mgrid[r0:r1, c0:c1] + 0.5
        g[r0:r1, c0:c1] |= ((((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) <= 1).astype(np.uint8)
    return g


# ---------- the run ----------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tiles", default=str(HERE / "input" / "tiles.csv"))
    ap.add_argument("--out", default=str(HERE / "out"))
    ap.add_argument("--limit", type=int, default=0, help="only the first N tiles (a test)")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "directml", "cpu"])
    ap.add_argument("--res", type=float, default=0.125, help="metres a pixel (the photo is about 12.5 cm)")
    ap.add_argument("--scales", default="60,100", help="patch sizes in metres, merged (DeepForest's own is 40 m)")
    ap.add_argument("--batch", type=int, default=0, help="patches a step (default 8 on a GPU, 2 on the CPU); lower it if memory runs out")
    ap.add_argument("--workers", type=int, default=3, help="photo downloads at once (please keep it small)")
    ap.add_argument("--qa", type=int, default=0, help="save every Nth tile with crowns drawn (default: all in a test, every 50th otherwise)")
    a = ap.parse_args()

    out = Path(a.out)
    (out / "trees").mkdir(parents=True, exist_ok=True)
    (out / "grid").mkdir(parents=True, exist_ok=True)
    (out / "qa").mkdir(parents=True, exist_ok=True)
    with open(a.tiles, newline="") as f:
        tiles = list(csv.DictReader(f))
    if a.limit:
        tiles = tiles[: a.limit]
    qa_every = a.qa or (1 if a.limit else 50)
    todo = [t for t in tiles if not (out / "grid" / f"{t['ix']}_{t['iy']}.npz").exists()]
    print(f"{len(tiles)} tiles, {len(tiles) - len(todo)} already done, {len(todo)} to go", flush=True)

    import torch
    import torchvision

    device, what = pick_device(a.device)
    plain = getattr(device, "type", "") in ("cuda", "cpu")
    if not a.batch:
        a.batch = 2 if getattr(device, "type", "") == "cpu" else 8
    print(f"device: {what}; torch {torch.__version__}, torchvision {torchvision.__version__}; batch {a.batch}", flush=True)
    model = load_model().to(device)
    import deepforest

    info = {"device": what, "torch": torch.__version__, "deepforest": getattr(deepforest, "__version__", "?"),
            "res_m": a.res, "scales_m": a.scales, "margin_m": MARGIN_M, "tile_m": TILE_M, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    (out / "run.json").write_text(json.dumps(info, indent=1))

    px = int(round((TILE_M + 2 * MARGIN_M) / a.res))
    margin_px = int(round(MARGIN_M / a.res))
    core_px = int(round(TILE_M / a.res))
    q: queue.Queue = queue.Queue(maxsize=max(4, a.workers * 2))
    work: queue.Queue = queue.Queue()
    for t in todo:
        work.put(t)

    def downloader():
        s = requests.Session()
        s.headers["User-Agent"] = "street-trees-research/1.0 (python-requests)"
        while True:
            try:
                t = work.get_nowait()
            except queue.Empty:
                return
            x0, y0 = float(t["x0"]) - MARGIN_M, float(t["y0"]) - MARGIN_M
            try:
                img = fetch(x0, y0, x0 + TILE_M + 2 * MARGIN_M, y0 + TILE_M + 2 * MARGIN_M, px, s)
                q.put((t, img, None))
            except Exception as e:  # noqa: BLE001 - a failed tile is reported and skipped, the run goes on
                q.put((t, None, str(e)))

    threads = [threading.Thread(target=downloader, daemon=True) for _ in range(max(1, a.workers))]
    for th in threads:
        th.start()

    t_start = time.time()
    done = trees_total = failed = 0
    for k in range(len(todo)):
        t, img, err = q.get()
        name = f"{t['ix']}_{t['iy']}"
        if err:
            failed += 1
            print(f"  tile {name}: {err} (skipped, run again later to retry)", flush=True)
            continue
        green = green_mask(img)
        found = [detect(model, device, img, a.res, float(m), a.batch, plain) for m in a.scales.split(",")]
        b, s = merge_scales(np.concatenate([f[0] for f in found]), np.concatenate([f[1] for f in found]), green)
        cx = (b[:, 0] + b[:, 2]) / 2
        cy = (b[:, 1] + b[:, 3]) / 2
        inside = (cx >= margin_px) & (cx < margin_px + core_px) & (cy >= margin_px) & (cy < margin_px + core_px)
        b, s = b[inside], s[inside]
        # pixels of the photo (row 0 at the top) to metres in the national grid
        x_left, y_top = float(t["x0"]) - MARGIN_M, float(t["y0"]) + TILE_M + MARGIN_M
        with open(out / "trees" / f"{name}.csv.tmp", "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["x", "y", "w_m", "h_m", "score"])
            for (x0, y0, x1, y1), sc in zip(b, s):
                wr.writerow([round(x_left + (x0 + x1) / 2 * a.res, 2), round(y_top - (y0 + y1) / 2 * a.res, 2),
                             round((x1 - x0) * a.res, 2), round((y1 - y0) * a.res, 2), round(float(sc), 3)])
        os.replace(out / "trees" / f"{name}.csv.tmp", out / "trees" / f"{name}.csv")
        core = img[margin_px: margin_px + core_px, margin_px: margin_px + core_px]
        core_green = green[margin_px: margin_px + core_px, margin_px: margin_px + core_px]
        canopy = canopy_mask(core, core_green, a.res)
        n = int(round(TILE_M / GRID_M))
        crowns = crown_grid((b[s >= 0.3] - margin_px) * a.res / GRID_M, n) if len(b) else np.zeros((n, n), np.uint8)
        np.savez_compressed(out / "grid" / f"{name}.tmp.npz", green=to_grid(core_green, a.res), canopy=to_grid(canopy, a.res),
                            crown=crowns, x0=float(t["x0"]), y1=float(t["y1"]), cell_m=GRID_M)
        os.replace(out / "grid" / f"{name}.tmp.npz", out / "grid" / f"{name}.npz")
        if done % qa_every == 0:
            # the canopy tinted yellow, the crowns in red: what the street numbers will be made of
            tint = core.copy()
            tint[canopy] = (0.55 * tint[canopy] + 0.45 * np.array([255, 230, 0])).astype(np.uint8)
            pic = Image.fromarray(tint).resize((1152, 1152))
            d = ImageDraw.Draw(pic)
            f = 1152 / core_px
            for (x0, y0, x1, y1), sc in zip(b, s):
                if sc >= 0.3:
                    d.rectangle([(x0 - margin_px) * f, (y0 - margin_px) * f, (x1 - margin_px) * f, (y1 - margin_px) * f], outline=(255, 40, 40), width=2)
            pic.save(out / "qa" / f"{name}.jpg", quality=85)
        done += 1
        trees_total += int((s >= 0.3).sum())
        el = time.time() - t_start
        left = (len(todo) - done - failed) * el / max(done, 1)
        print(f"  {done}/{len(todo)} tile {name}: {int((s >= 0.3).sum())} trees  "
              f"({el / done:.1f} s a tile, about {left / 60:.0f} min left)", flush=True)

    info.update({"finished": time.strftime("%Y-%m-%d %H:%M:%S"), "tiles_done": done, "tiles_failed": failed,
                 "trees_score_0_3": trees_total, "seconds": round(time.time() - t_start)})
    (out / "run.json").write_text(json.dumps(info, indent=1))
    all_done = all((out / "grid" / f"{t['ix']}_{t['iy']}.npz").exists() for t in tiles)
    if all_done:
        z = out.parent / "trees_out.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(out.rglob("*")):
                if p.is_file() and not p.name.endswith(".tmp"):
                    zf.write(p, p.relative_to(out.parent))
        print(f"done: {trees_total} trees in {done} tiles. Send back {z} ({z.stat().st_size / 1e6:.0f} MB).", flush=True)
    else:
        print(f"{failed} tiles failed to download: run the same command again to fetch them.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("stopped; run the same command again to go on where it stopped", file=sys.stderr)
        sys.exit(1)

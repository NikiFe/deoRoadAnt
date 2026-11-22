# Trees along Olomouc streets from the aerial photo (GPU job)

OpenStreetMap has no trees on half of Olomouc's street segments, so the perception model and the street
profiles undercount greenery. This job counts real tree crowns along every street in the national aerial
photo (ČÚZK Ortofoto ČR, public view service, about 12.5 cm a pixel) with DeepForest, a tree-crown
detector for PyTorch.

It reads `input/tiles.csv` (1 043 squares of 256 m along the streets, the city centre first), and for each
square downloads the photo, finds the crowns at two scales, and saves small results in `out/`. A square
already done is skipped, so you can stop it (Ctrl+C) and start it again at any time. At the end it writes
`trees_out.zip` next to this file: that is the one file to send back.

Expect roughly 1 to 2 hours on the RX 9070 XT and about 1.6 GB of downloads (the photos are not kept).

## Setup on Windows (PowerShell, in this folder)

1. Python 3.12 from python.org (tick "Add python.exe to PATH").
2. A virtual environment:
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   ```
   If PowerShell refuses to run the activate script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
3. PyTorch for the AMD card and the rest. DirectML works on any DirectX 12 GPU and is the simple choice;
   this installs it with versions that fit together (torch 2.4.1, which DirectML needs):
   ```powershell
   pip install -r requirements-directml.txt
   python -c "import torch_directml; print(torch_directml.device_name(0))"
   ```
   The second line should print the card's name. (`torch.cuda.is_available()` stays `False` with
   DirectML: that question is about CUDA and ROCm only.)

   If you already have AMD's ROCm build of PyTorch for Windows for the RX 9000 series, use that instead:
   `pip install -r requirements.txt`, and `python -c "import torch; print(torch.cuda.is_available())"`
   must print `True`.

   Do not run `pip install -r requirements.txt` after the DirectML install: it upgrades torch to a CPU
   build. If that happened, or an install was stopped halfway (errors like `cannot import name
   'DiagnosticOptions'`), start again with a fresh environment: `deactivate`, `Remove-Item -Recurse
   -Force .venv`, then steps 2 and 3. pip keeps the downloads, so it takes a few minutes.

   A virtual environment inside a OneDrive folder syncs thousands of files and OneDrive can lock them
   mid-install. If installs fail oddly, put it outside OneDrive: `py -3.12 -m venv C:\venv\trees`
   and `C:\venv\trees\Scripts\Activate.ps1`.

## Run

A test on three squares in the city centre (a few minutes; the first run also downloads the model):
```powershell
python trees.py --limit 3
```
It prints which device it uses: it should say `GPU ... (DirectML)` or `GPU ... (ROCm/CUDA)`. Open
`out\qa\*.jpg`: red boxes should sit on tree crowns, not on roofs or lawns.

Then everything:
```powershell
python trees.py
```
It prints each square with the number of trees and the time left. If some squares fail to download (the
service is busy), run the same command again later; it fetches only those.

If the GPU runs out of memory, lower the batch (8 by default): `python trees.py --batch 4`. If it says
`CPU` instead of `GPU`, stop it: the CPU needs about 30 hours; check step 3 of the setup.

## What comes back

- `out/trees/<ix>_<iy>.csv`: every crown found, its centre in the Czech national grid (EPSG:5514),
  width and height in metres, and the detector's score.
- `out/grid/<ix>_<iy>.npz`: per square, 1 m grids of green cover and crowns.
- `out/qa/*.jpg`: every 50th square with its crowns drawn, to check by eye.
- `out/run.json`: device, versions, timings.

Photo: © ČÚZK, Ortofoto ČR (public view service). Model: DeepForest (weecology), MIT licence.

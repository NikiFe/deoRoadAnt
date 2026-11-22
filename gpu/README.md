# deoRoadAnt: heavy jobs for the GPU PC

Two jobs, in this order. Each one can be stopped and started again.

Status: both ran on the team's GPU PC, but the results were lost with it, so the app uses neither. The July shade and sky view (`sun/`) did come back and is in the app.

## 1. Trees from the aerial photo (GPU, about 1 to 2 hours)

See `trees/README.md` for the setup (Python 3.12, PyTorch with DirectML, DeepForest). In short, in
PowerShell in the `trees` folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-directml.txt
python trees.py --limit 3      # a test: check out\qa\*.jpg
python trees.py                # everything
```

If you already ran the tree job from `trees_job.zip`, copy its `trees\out` folder here instead.

## 2. The perception model (CPU, about an hour)

It turns the tree results into numbers per street and retrains the five perception scores with all the
new inputs (tree canopy, trees from the photo, July shade and sky view), trying 24 settings per score.
It needs `uv` (`pip install uv`, in any Python; it fetches its own Python 3.13 and the eight packages the
model needs). In PowerShell in this folder:

```powershell
.\model\run_model.ps1
```

The first run downloads them (a few minutes).
At the end it writes `model_out.zip`: send that back, together with `trees\trees_out.zip`.

If PowerShell refuses to run scripts: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

# The perception model retrained on this PC, after the tree job:
#   1. trees along every street from the tree job's results (trees\out)
#   2. the five perception scores retrained with a hyperparameter search (heavy: about an hour)
#   3. the results zipped into model_out.zip, the one file to send back
# Run from the folder above this one:  .\model\run_model.ps1     (a smaller search: .\model\run_model.ps1 -Search 8)
param([int]$Search = 24)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:DEOROADANT_ROOT = $root
$env:PYTHONPATH = "$root\pipeline\src"
$env:PYTHONUTF8 = "1"
Set-Location $root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv is not installed: pip install uv"
    exit 1
}
# only what these two steps need, in a Python of uv's own
$py = @("run", "--no-project", "--python", "3.13",
        "--with", "numpy", "--with", "pandas", "--with", "pyarrow", "--with", "geopandas", "--with", "shapely",
        "--with", "scipy", "--with", "scikit-learn", "--with", "lightgbm", "python", "-m")

if (Test-Path "$root\trees\out\grid") {
    Write-Host "== trees along the streets"
    & uv @py deoroadant.features.trees_aerial "$root\trees\out"
    if ($LASTEXITCODE -ne 0) { Write-Host "the tree step failed (above)"; exit $LASTEXITCODE }
} else {
    Write-Host "== no tree results in trees\out: the model is trained without them"
}
Write-Host "== perception model, search of $Search settings per score"
& uv @py deoroadant.models.perception --search $Search
if ($LASTEXITCODE -ne 0) { Write-Host "the model step failed (above)"; exit $LASTEXITCODE }

$p = "$root\data\processed"
$files = @(Get-ChildItem "$p\models\perception_*.txt") + @(Get-Item "$p\perception_pred.parquet", "$p\perception_X.parquet", "$p\perception_explain.parquet", "$p\perception.report.json")
if (Test-Path "$p\trees_aerial_edges.parquet") { $files += Get-Item "$p\trees_aerial_edges.parquet" }
Compress-Archive -Force -Path $files.FullName -DestinationPath "$root\model_out.zip"
Write-Host "done. Send back $root\model_out.zip"

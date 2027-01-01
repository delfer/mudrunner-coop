param([switch]$Portable)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:PYTHONUTF8='1'
$env:PYTHONOPTIMIZE='0'
$zig=python -c "import ziglang,pathlib;print(pathlib.Path(ziglang.__file__).parent/'zig.exe')"
if ($LASTEXITCODE) {throw 'Missing ziglang'}
$version = (Get-Content VERSION -Raw).Trim()
$name = "MudRunner-Coop-$version-Portable.zip"
if ($Portable) {
    python MudRunnerAddon/Portable.py $zig
    if ($LASTEXITCODE) {throw 'Portable build failed'}
} else {
    if (!$env:MUDRUNNER_DIR) {throw 'Set MUDRUNNER_DIR'}
    $tmp=New-Item -ItemType Directory (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString()))
    try {
        Copy-Item -Path MudRunner*,VERSION -Destination $tmp.FullName -Recurse
        foreach($file in 'MudRunner.exe','steam_api64.dll','Media.zip','MeshCache.zip','_dlc_*.zip'){
            Copy-Item (Join-Path $env:MUDRUNNER_DIR $file) $tmp.FullName
        }
        python "$tmp\MudRunnerAddon\Build.py" $zig --check
        if ($LASTEXITCODE) {throw 'Build failed'}
        New-Item -ItemType Directory dist,generated -Force | Out-Null
        Copy-Item "$tmp\generated\*" generated
        Copy-Item "$tmp\MudRunnerAddon\$name" dist
    } finally {Remove-Item -LiteralPath $tmp.FullName -Recurse -Force}
}
$hash=(Get-FileHash "dist/$name").Hash.ToLowerInvariant()
[IO.File]::WriteAllText((Join-Path $PSScriptRoot "dist/SHA256SUMS"), "$hash  $name`n", [Text.Encoding]::ASCII)
Write-Output "$hash  $name"

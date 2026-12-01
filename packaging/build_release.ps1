$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Version = (python -c "import vkwmap; print(vkwmap.__version__)").Trim()
if (-not $Version) {
    throw "Failed to read vkwmap.__version__."
}

Write-Host "Building VK_WMap v$Version (--onedir)..."
python -m PyInstaller --noconfirm --clean packaging\vkwmap.spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$AppDir = Join-Path $Root "dist\VK_WMap"
$ZipName = "VK_WMap_v${Version}_win64.zip"
$ZipPath = Join-Path $Root "dist\$ZipName"
$ShaPath = "$ZipPath.sha256"

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
if (Test-Path $ShaPath) { Remove-Item $ShaPath -Force }

Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal
$Hash = (python -c "import hashlib; f = open(r'$ZipPath', 'rb'); print(hashlib.file_digest(f, 'sha256').hexdigest()); f.close()").Trim()
if (-not $Hash -or $LASTEXITCODE -ne 0) {
    throw "Failed to compute SHA256 hash."
}
"$Hash  $ZipName" | Out-File -FilePath $ShaPath -Encoding ascii -NoNewline

Write-Host "Created: $ZipPath"
Write-Host "Created: $ShaPath ($Hash)"

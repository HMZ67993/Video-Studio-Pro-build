# Packs the built EXE into a Microsoft Store MSIX.
#
#   pwsh -File msix/build_msix.ps1 -Exe dist/HMZVideoStudioPro.exe -Version 1.0.0.0
#
# Identity comes from Partner Center and only he can supply it. Until it is set, the script still
# produces a structurally valid package (so CI proves the pipeline works) and prints a clear
# STORE-READY: NO warning instead of failing the build.
#
# Environment/parameter equivalents:
#   -IdentityName        reserved product identity, e.g. 12345HMZBytes.HMZVideoStudioPro
#   -Publisher           Partner Center publisher ID, e.g. CN=1A2B3C4D-0000-...
#   -PublisherDisplayName
#   -DisplayName
param(
  [string]$Exe = "dist/HMZVideoStudioPro.exe",
  [string]$Version = "1.0.0.0",
  [string]$IdentityName = $env:MSIX_IDENTITY_NAME,
  [string]$Publisher = $env:MSIX_PUBLISHER,
  [string]$PublisherDisplayName = $env:MSIX_PUBLISHER_DISPLAY_NAME,
  [string]$DisplayName = "HMZ Video Studio Pro",
  [string]$OutDir = "dist"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$msixDir = Join-Path $root "msix"

if (-not (Test-Path $Exe)) { throw "EXE not found at $Exe. Build it first (build.bat or the GitHub Actions workflow)." }

# --- assets (regenerate if missing, so a fresh checkout never fails here) ---------------------
$assets = Join-Path $msixDir "Assets"
if (-not (Test-Path (Join-Path $assets "Square150x150Logo.png"))) {
  python (Join-Path $msixDir "make_assets.py")
  if ($LASTEXITCODE -ne 0) { throw "Could not generate MSIX assets" }
}

# --- identity ---------------------------------------------------------------------------------
$placeholderIdentity = "HMZBytes.HMZVideoStudioPro"
$placeholderPublisher = "CN=HMZ-Bytes-Placeholder"
if (-not $IdentityName) { $IdentityName = $placeholderIdentity }
if (-not $Publisher) { $Publisher = $placeholderPublisher }
if (-not $PublisherDisplayName) { $PublisherDisplayName = "HMZ-Bytes" }
$storeReady = ($IdentityName -ne $placeholderIdentity) -and ($Publisher -ne $placeholderPublisher) -and ($Publisher -notlike "*Placeholder*")

$layout = Join-Path $OutDir "msix_layout"
if (Test-Path $layout) { Remove-Item $layout -Recurse -Force }
New-Item -ItemType Directory -Force $layout | Out-Null
Copy-Item $Exe (Join-Path $layout "HMZVideoStudioPro.exe")
Copy-Item $assets (Join-Path $layout "Assets") -Recurse
$manifest = Get-Content (Join-Path $msixDir "AppxManifest.xml") -Raw
$manifest = $manifest.Replace('Name="HMZBytes.HMZVideoStudioPro"', "Name=`"$IdentityName`"")
$manifest = $manifest.Replace('Publisher="CN=HMZ-Bytes-Placeholder"', "Publisher=`"$Publisher`"")
$manifest = $manifest.Replace('Version="1.0.0.0"', "Version=`"$Version`"")
$manifest = $manifest.Replace('<PublisherDisplayName>HMZ-Bytes</PublisherDisplayName>', "<PublisherDisplayName>$PublisherDisplayName</PublisherDisplayName>")
$manifest = $manifest.Replace('<DisplayName>HMZ Video Studio Pro</DisplayName>', "<DisplayName>$DisplayName</DisplayName>")
Set-Content -Path (Join-Path $layout "AppxManifest.xml") -Value $manifest -Encoding UTF8

# --- pack --------------------------------------------------------------------------------------
$makeappx = Get-Command makeappx.exe -ErrorAction SilentlyContinue
if (-not $makeappx) {
  # The SDK lives under different roots depending on the image, and the versioned folder name
  # is not fixed, so search every root rather than guessing one path.
  $roots = @(
    (Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'),
    (Join-Path $env:ProgramFiles 'Windows Kits\10\bin')
  ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
  $searched = @()
  foreach ($root in $roots) {
    $searched += $root
    $candidate = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
      Sort-Object Name -Descending |
      ForEach-Object { Join-Path $_.FullName 'x64\makeappx.exe' } |
      Where-Object { Test-Path -LiteralPath $_ } |
      Select-Object -First 1
    if ($candidate) { $makeappx = Get-Item -LiteralPath $candidate; break }
  }
  if (-not $makeappx) {
    $found = @()
    foreach ($root in $roots) {
      $found += Get-ChildItem -LiteralPath $root -Filter makeappx.exe -Recurse -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty FullName
    }
    if ($found) { $makeappx = Get-Item -LiteralPath ($found | Select-Object -First 1) }
  }
  if (-not $makeappx) {
    throw ("makeappx.exe not found. Searched PATH and: " + ($searched -join ', ') +
           ". Install the Windows SDK (it is present on GitHub windows-latest runners).")
  }
}

$package = Join-Path $OutDir "HMZVideoStudioPro_$($Version)_x64.msix"
& $makeappx.FullName pack /d $layout /p $package /o
if ($LASTEXITCODE -ne 0) { throw "makeappx failed" }

# --- optional signing (the Store re-signs the uploaded package; a local install needs a cert) ---
if ($env:MSIX_PFX) {
  $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
  if (-not $signtool) { throw "signtool.exe not found but MSIX_PFX is set" }
  & $signtool.FullName sign /fd SHA256 /a /f $env:MSIX_PFX /p $env:MSIX_PFX_PASSWORD $package
  if ($LASTEXITCODE -ne 0) { throw "signtool failed" }
}

$hash = (Get-FileHash $package -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path -Leaf $package)" | Out-File -Encoding ascii (Join-Path $OutDir "HMZVideoStudioPro_MSIX.sha256")
Write-Host "MSIX: $package"
Write-Host "SHA-256: $hash"
if ($storeReady) {
  Write-Host "STORE-READY: YES (identity $IdentityName, publisher $Publisher)"
} else {
  Write-Host "STORE-READY: NO - placeholder identity in use. Set MSIX_IDENTITY_NAME and MSIX_PUBLISHER from Partner Center before submitting to the Store."
}

# Packs the built EXE into a Microsoft Store MSIX.
#
#   pwsh -File msix/build_msix.ps1 -Exe dist/HMZVideoStudioPro.exe   # version from APP_VERSION
#
# Identity comes from Partner Center and only he can supply it. A release build with a placeholder
# identity FAILS: a package that cannot be submitted must not be producible by accident. CI, which
# has no identity, passes -AllowPlaceholder on purpose; that path produces a package whose name and
# payload both say NOT-STORE-READY so it can never be mistaken for a submittable one.
#
# Environment/parameter equivalents:
#   -IdentityName        reserved product identity, e.g. 12345HMZBytes.HMZVideoStudioPro
#   -Publisher           Partner Center publisher ID, e.g. CN=1A2B3C4D-0000-...
#   -PublisherDisplayName
#   -DisplayName
param(
  [string]$Exe = "dist/HMZVideoStudioPro/HMZVideoStudioPro.exe",
  [string]$Version = "",   # empty = take it from APP_VERSION in video_studio_i18n.py
  [string]$IdentityName = $env:MSIX_IDENTITY_NAME,
  [string]$Publisher = $env:MSIX_PUBLISHER,
  [string]$PublisherDisplayName = $env:MSIX_PUBLISHER_DISPLAY_NAME,
  [string]$DisplayName = "HMZ Video Studio Pro",
  [string]$OutDir = "dist",
  [switch]$AllowPlaceholder
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$msixDir = Join-Path $root "msix"

if (-not (Test-Path $Exe)) { throw "EXE not found at $Exe. Build it first (build.bat or the GitHub Actions workflow)." }

# --- version ----------------------------------------------------------------------------------
# Defaulting to a literal "1.0.0.0" is how the README ended up documenting a build example that
# disagreed with the application. Read the real version instead, and refuse anything MSIX rejects.
if (-not $Version) {
  # video_studio_i18n.py holds APP_VERSION; video_studio.py only imports it, so reading the entry
  # point found nothing and this default path could never have worked.
  $appVersion = (Select-String -Path (Join-Path $root "video_studio_i18n.py") -Pattern '^APP_VERSION\s*=\s*"([^"]+)"' |
                 Select-Object -First 1).Matches[0].Groups[1].Value
  if (-not $appVersion) { throw "Could not read APP_VERSION from video_studio_i18n.py; pass -Version explicitly." }
  $Version = if ($appVersion -match '^\d+\.\d+\.\d+\.\d+$') { $appVersion } else { "$appVersion.0" }
}
if ($Version -notmatch '^\d+\.\d+\.\d+\.\d+$') {
  throw "Version '$Version' is not a four-part MSIX version (expected x.y.z.w)."
}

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
if (-not $storeReady -and -not $AllowPlaceholder) {
  throw ("Refusing to build a Store package with a placeholder identity (Name='$IdentityName', Publisher='$Publisher'). " +
         "Set MSIX_IDENTITY_NAME and MSIX_PUBLISHER from Partner Center. " +
         "For a structure-only package in CI, pass -AllowPlaceholder; it is named NOT-STORE-READY and carries a marker file.")
}

$layout = Join-Path $OutDir "msix_layout"
if (Test-Path $layout) { Remove-Item $layout -Recurse -Force }
New-Item -ItemType Directory -Force $layout | Out-Null
# The shipping artefact is a folder: the EXE with the Qt DLLs beside it. The whole folder goes into
# the package, not just the executable, because those DLLs are what keeps the Qt libraries ordinary
# replaceable files rather than something sealed inside one binary.
$exeDir = Split-Path -Parent $Exe
if (-not (Test-Path $Exe)) { throw "EXE not found at $Exe. Build the folder build first (build.bat)." }
# A single Qt6*.dll proves nothing: a package missing Qt6Widgets.dll, or the qwindows platform
# plugin, installs cleanly and then does not start, which is the worst way to find out. Require the
# libraries the application cannot run without, and the platform plugin by name.
$requiredQt = @("Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Multimedia.dll")
foreach ($dll in $requiredQt) {
  if (-not (Test-Path (Join-Path $exeDir $dll))) {
    throw ("$dll is missing beside $Exe. This is not a complete folder build: build.bat must run " +
           "Nuitka with --standalone so the Qt libraries ship beside the EXE.")
  }
}
if ((Get-ChildItem $exeDir -Filter "qwindows.dll" -Recurse -ErrorAction SilentlyContinue).Count -eq 0) {
  throw ("qwindows.dll (the Qt platform plugin) is missing from $exeDir. The application cannot open " +
         "a window without it, so this package would install and then fail to start.")
}
Copy-Item (Join-Path $exeDir "*") $layout -Recurse -Force
# The Store edition deliberately carries no FFmpeg. It is the edition where the LGPL's relinking
# requirement is hardest to satisfy - the payload is signed and Windows protects WindowsApps - so
# rather than argue the point, this package contains no LGPL binary at all: the application fetches a
# runtime into the user's own profile on first use, exactly as it does on a machine with none. The
# portable ZIP and the installer keep the bundled runtime, where the DLLs are ordinary files.
$ffmpegInLayout = Join-Path $layout "ffmpeg"
if (Test-Path $ffmpegInLayout) { Remove-Item $ffmpegInLayout -Recurse -Force }
if (Test-Path $ffmpegInLayout) {
  throw "The Store package must not contain FFmpeg, but ffmpeg/ is still in the layout."
}
Copy-Item $assets (Join-Path $layout "Assets") -Recurse
# Licence material has to be inside the shipped artefact, not only in the repository: the LGPL
# requires the licence text to travel with the binary, and the same package is what a reviewer sees.
# It comes from the folder artefact and nowhere else, so the copy in the package is by construction
# the copy that was built beside these binaries.
foreach ($required in @("THIRD_PARTY_NOTICES.md", "EULA.md", "RELINK.md", "LICENSES/GPL-3.0.txt", "LICENSES/LGPL-3.0.txt")) {
  if (-not (Test-Path (Join-Path $exeDir $required))) {
    throw ("$required is missing from the folder artefact. build.bat stages the notices and licence " +
           "texts into that folder; packaging must not take them from anywhere else.")
  }
}
if (-not $storeReady) {
  # Inside the payload as well as in the file name: whoever opens the package sees this first.
  @(
    "STORE-READY: NO",
    "",
    "This package was built with a placeholder identity and cannot be submitted to the Microsoft Store.",
    "Identity : $IdentityName",
    "Publisher: $Publisher",
    "Set MSIX_IDENTITY_NAME and MSIX_PUBLISHER from Partner Center and rebuild without -AllowPlaceholder."
  ) | Set-Content -Path (Join-Path $layout "STORE-READY-NO.txt") -Encoding UTF8
}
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

$suffix = if ($storeReady) { "" } else { "_NOT-STORE-READY" }
$package = Join-Path $OutDir "HMZVideoStudioPro_$($Version)_x64$suffix.msix"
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
  Write-Warning "STORE-READY: NO - structure-only package produced because -AllowPlaceholder was passed. It is named $(Split-Path -Leaf $package) and contains STORE-READY-NO.txt. It cannot be submitted."
}

<#
.SYNOPSIS
    Install or repair Chatcap for the current user (Windows).

.DESCRIPTION
    Installs uv (if missing), a managed Python 3.12, and Chatcap with the
    desktop GUI from GitHub using `uv tool`. No admin rights and no build
    tools are required. Re-run the script at any time to repair the install.

.PARAMETER Version
    Install a specific tag or branch, e.g. v0.4.0 or main.

.PARAMETER Edge
    Track the main branch instead of the latest release.

.PARAMETER NoGui
    Skip the desktop GUI dependency (PySide6, large download).

.PARAMETER Force
    Reinstall even if already installed.

.PARAMETER PythonVersion
    Python version to manage with uv (default: 3.12).

.PARAMETER Source
    Override the install source (local folder, wheel or URL). Intended for
    testing and offline mirrors.

.EXAMPLE
    irm https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.ps1 | iex

.EXAMPLE
    .\install.ps1 -Edge

.EXAMPLE
    .\install.ps1 -Version v0.4.0
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [switch]$Edge,
    [switch]$NoGui,
    [switch]$Force,
    [string]$PythonVersion = "3.12",
    [string]$Source = ""
)

$ErrorActionPreference = "Stop"
$Repo = "faridhafizh/chatcap"
$GuiRequirement = "PySide6-Essentials>=6.6"

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "  ok: $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "  warning: $Message" -ForegroundColor Yellow }

function Get-LatestTag {
    # Resolve the latest release tag without needing the GitHub API first
    # (the /releases/latest redirect does not count against the rate limit).
    $uri = "https://github.com/$Repo/releases/latest"
    try {
        $request = [System.Net.HttpWebRequest]::Create($uri)
        $request.AllowAutoRedirect = $false
        $request.Method = "HEAD"
        $request.UserAgent = "chatcap-installer"
        $request.Timeout = 8000
        $response = $request.GetResponse()
        $location = $response.Headers["Location"]
        $response.Close()
        if ($location -and ($location -match "/tag/(.+)$")) { return $Matches[1] }
    } catch [System.Net.WebException] {
        $response = $_.Exception.Response
        if ($response) {
            $location = $response.Headers["Location"]
            if ($location -and ($location -match "/tag/(.+)$")) { return $Matches[1] }
        }
    } catch { }

    try {
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ "User-Agent" = "chatcap-installer" } -TimeoutSec 10
        if ($release.tag_name) { return [string]$release.tag_name }
    } catch { }

    try {
        $tags = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/tags?per_page=100" -Headers @{ "User-Agent" = "chatcap-installer" } -TimeoutSec 10
        $best = $null
        $bestVersion = $null
        foreach ($tag in $tags) {
            $name = [string]$tag.name
            if ($name -match "^v?(\d+)\.(\d+)\.(\d+)") {
                $parsed = [version]::new([int]$Matches[1], [int]$Matches[2], [int]$Matches[3])
                if (($null -eq $bestVersion) -or ($parsed -gt $bestVersion)) {
                    $bestVersion = $parsed
                    $best = $name
                }
            }
        }
        if ($best) { return $best }
    } catch { }
    return $null
}

function Find-Uv {
    $command = Get-Command uv -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $candidates = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "chatcap\bin\uv.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @($machine, $user, $env:Path) | Where-Object { $_ }
    $env:Path = ($parts -join ";")
}

function Install-UvFallback {
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "aarch64" } else { "x86_64" }
    $url = "https://github.com/astral-sh/uv/releases/latest/download/uv-$arch-pc-windows-msvc.zip"
    $target = Join-Path $env:LOCALAPPDATA "chatcap\bin"
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    $zip = Join-Path ([System.IO.Path]::GetTempPath()) "uv-chatcap-download.zip"
    Write-Step "Downloading uv directly from GitHub..."
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $target -Force
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    $exe = Get-ChildItem -Path $target -Recurse -Filter "uv.exe" | Select-Object -First 1
    if ($exe) {
        $destination = Join-Path $target "uv.exe"
        if ($exe.FullName -ne $destination) {
            Copy-Item -LiteralPath $exe.FullName -Destination $destination -Force
        }
        return $destination
    }
    return $null
}

function Ensure-Uv {
    $uv = Find-Uv
    if ($uv) { return $uv }

    Write-Step "Installing uv (Python toolchain manager)..."
    try {
        $installer = Invoke-RestMethod -Uri "https://astral.sh/uv/install.ps1" -TimeoutSec 30
        Invoke-Expression $installer
    } catch {
        Write-Warn "astral.sh installer unavailable ($($_.Exception.Message)); using GitHub fallback."
    }
    Update-SessionPath
    $uv = Find-Uv
    if (-not $uv) { $uv = Install-UvFallback }
    if (-not $uv) {
        throw "Could not install uv automatically. Install it from https://docs.astral.sh/uv/ and re-run this script."
    }
    return $uv
}

try {
    Write-Host ""
    Write-Host "  Chatcap installer (Windows)" -ForegroundColor White
    Write-Host ""

    if ($Version -and $Edge) { throw "Use either -Version or -Edge, not both." }

    if ($Version) {
        $ref = $Version
        $channel = "pinned"
    } elseif ($Edge) {
        $ref = "main"
        $channel = "edge"
    } else {
        Write-Step "Resolving latest release..."
        $tag = Get-LatestTag
        if ($tag) {
            $ref = $tag
            $channel = "stable"
        } else {
            $ref = "main"
            $channel = "edge"
            Write-Warn "No release tags found yet; installing from the main branch."
        }
    }

    if (-not $Source) { $Source = "https://github.com/$Repo/archive/$ref.tar.gz" }

    $uv = Ensure-Uv
    Write-Ok "uv: $uv"

    Write-Step "Ensuring Python $PythonVersion..."
    & $uv python install $PythonVersion
    if ($LASTEXITCODE -ne 0) { throw "uv python install failed (exit $LASTEXITCODE)." }

    $installArgs = @("tool", "install", "--force", "--python", $PythonVersion)
    if (-not $NoGui) { $installArgs += @("--with", $GuiRequirement) }
    $installArgs += @($Source)

    Write-Step "Installing chatcap ($channel`: $ref)..."
    Write-Host "  source: $Source"
    & $uv @installArgs
    if ($LASTEXITCODE -ne 0) { throw "uv tool install failed (exit $LASTEXITCODE)." }

    & $uv tool update-shell | Out-Null
    Update-SessionPath

    $cfg = Join-Path $env:LOCALAPPDATA "chatcap"
    New-Item -ItemType Directory -Force -Path $cfg | Out-Null
    $receipt = [ordered]@{
        schema           = 1
        method           = "uv-tool"
        channel          = $channel
        requested_ref    = $ref
        resolved_version = $ref.TrimStart("v")
        gui              = (-not $NoGui)
        python           = $PythonVersion
        uv_path          = $uv
        source           = $Source
        installed_at     = (Get-Date).ToUniversalTime().ToString("o")
    }
    $receipt | ConvertTo-Json | Set-Content -Path (Join-Path $cfg "install.json") -Encoding UTF8

    $shim = Get-Command chatcap -ErrorAction SilentlyContinue
    if ($shim) {
        $installedVersion = & $shim.Source --version 2>$null
        Write-Ok "Installed: $installedVersion"
    } else {
        Write-Warn "chatcap was installed but is not on PATH in this session. Restart your terminal."
    }

    Write-Host ""
    Write-Host "Done! Next steps:" -ForegroundColor Green
    Write-Host "  1. Restart your terminal so PATH picks up the new command."
    Write-Host "  2. Run: chatcap --version"
    Write-Host "  3. Run: chatcap `"https://www.youtube.com/watch?v=VIDEO_ID`""
    Write-Host "  4. Desktop GUI: chatcap --gui"
    Write-Host "  Maintain: chatcap update | chatcap doctor | chatcap uninstall"
    Write-Host ""
} catch {
    Write-Host ""
    Write-Host "Installation failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Troubleshooting: https://github.com/$Repo#-troubleshooting" -ForegroundColor Yellow
    throw
}

# Installs Job Autopilot: sets up uv (a small tool installer), installs the newest release,
# and opens the app. Nothing needs admin rights. Read it before you run it; it is short.
$ErrorActionPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Install-JobAutopilot {
  # 1. uv, only if you do not already have it.
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Setting up uv (the installer for Python tools)..."
    try { Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression }
    catch { $script:problem = "could not download uv. Check your internet connection and try again."; return }
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { $script:problem = "uv was installed but could not be found. Close this window, open a new one and try again."; return }
  }

  # 2. The newest release (or the file named in JOBAUTOPILOT_WHEEL).
  $wheel = $env:JOBAUTOPILOT_WHEEL
  if (-not $wheel) {
    Write-Host "Looking for the newest version..."
    $repo = 'https://github.com/ed-da-goat/job-autopilot'
    $api = if ($env:JOBAUTOPILOT_API) { $env:JOBAUTOPILOT_API } else { 'https://api.github.com/repos/ed-da-goat/job-autopilot/releases/latest' }
    try {
      $release = Invoke-RestMethod $api
      $wheel = ($release.assets | Where-Object { $_.name -like '*.whl' } | Select-Object -First 1).browser_download_url
    } catch { $wheel = $null }
    if (-not $wheel) {
      # GitHub limits how often one network may ask the question above, and a dorm or campus
      # shares one. The releases page forwards to the newest version without that limit.
      try {
        $request = [System.Net.WebRequest]::Create("$repo/releases/latest")
        $request.AllowAutoRedirect = $false
        $response = $request.GetResponse()
        $location = $response.Headers['Location']
        $response.Close()
        if ($location -match '/releases/tag/v([0-9][0-9.]*)$') {
          $version = $Matches[1]
          $wheel = "$repo/releases/download/v$version/job_hunt-$version-py3-none-any.whl"
        }
      } catch { $wheel = $null }
    }
    if (-not $wheel) { $script:problem = "could not find a release to download. Check your internet connection and try again."; return }
  }

  # 3. Install it and put the jobhunt command on your PATH.
  Write-Host "Installing Job Autopilot..."
  uv tool install -q --force --python 3.12 $wheel
  if ($LASTEXITCODE -ne 0) { $script:problem = "the install did not finish. Run this line again; if it keeps failing, ask the person who sent it."; return }
  uv tool update-shell *> $null
  $env:Path = "$(uv tool dir --bin);$env:Path"

  # 4. Chrome is needed later for applying.
  $chrome = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) | Where-Object { $_ } |
    ForEach-Object { Join-Path $_ 'Google\Chrome\Application\chrome.exe' } | Where-Object { Test-Path $_ }
  if (-not $chrome) { Write-Host "Google Chrome was not found. Install it from google.com/chrome before you apply to jobs." }

  # 5. Open the app.
  if ($env:JOBAUTOPILOT_NO_START -eq '1') {
    Write-Host "Installed. Open a new PowerShell window and type: jobhunt ui"
  } else {
    Write-Host "Installed. Opening Job Autopilot (next time, type: jobhunt ui)..."
    jobhunt ui
  }
}

$problem = $null
Install-JobAutopilot
if ($problem) {
  Write-Host "Install stopped: $problem"
  # Under "irm | iex" an exit would close the window before you could read this.
  if ($PSCommandPath) { exit 1 } else { $global:LASTEXITCODE = 1 }
}

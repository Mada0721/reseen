# Installs Reseen in Windows Sandbox: a new Windows without Python, Node or Tesseract, erased when closed.
# Needs the "Windows Sandbox" feature of Windows Pro. Keep earlier run results.
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$installer = Get-ChildItem "$root\ui\dist\Reseen-Setup-*.exe" | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $installer) { throw 'Build the installer first: build.bat' }
if (-not (Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue)) { throw 'Windows Sandbox is not turned on (Windows features).' }
if (wsb list) { throw 'A Windows Sandbox is already open: close it first.' }
$work = Join-Path "$root\build\clean-install" ([guid]::NewGuid().ToString('N'))
Write-Output "Results in $work\out"
New-Item -ItemType Directory -Force "$work\in", "$work\out" | Out-Null
Copy-Item $installer.FullName "$work\in\setup.exe" -Force
Copy-Item "$PSScriptRoot\inside.ps1", "$PSScriptRoot\add-reader.ps1" "$work\in" -Force
if (-not (Test-Path "$work\in\ocr")) { Copy-Item "$env:WINDIR\OCR" "$work\in\ocr" -Recurse -ErrorAction SilentlyContinue }
$escape = { [Security.SecurityElement]::Escape($args[0]) }
@"
<Configuration>
  <Networking>Disable</Networking>
  <ClipboardRedirection>Disable</ClipboardRedirection>
  <MemoryInMB>4096</MemoryInMB>
  <MappedFolders>
    <MappedFolder><HostFolder>$(& $escape "$work\in")</HostFolder><SandboxFolder>C:\in</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$(& $escape "$work\out")</HostFolder><SandboxFolder>C:\out</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File C:\in\inside.ps1</Command></LogonCommand>
</Configuration>
"@ | Out-File "$work\clean.wsb" -Encoding utf8
Start-Process -WindowStyle Hidden -FilePath "$work\clean.wsb"
$result = "$work\out\result.txt"
$clock = [Diagnostics.Stopwatch]::StartNew()
$added = $false
while ($clock.Elapsed.TotalSeconds -lt 780) {
    Start-Sleep 1
    if (-not (Test-Path $result)) {
        if ($clock.Elapsed.TotalSeconds -gt 90) { 'The sandbox did not start.'; break }
        continue
    }
    if (-not $added -and (Test-Path "$work\out\needs-reader")) {
        $added = $true
        wsb exec --id "$(wsb list)".Trim() -r System -c 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\in\add-reader.ps1' | Out-Null
    }
    if ((Get-Content $result -Raw) -match '(?m)^END') { break }
}
"$([int]$clock.Elapsed.TotalSeconds) s"
$lines = if (Test-Path $result) { Get-Content $result -Encoding utf8 }
$lines
if ($id = "$(wsb list)".Trim()) { wsb stop --id $id }
if (-not ($lines -contains 'END') -or ($lines -match '^FAIL')) { throw 'Clean install verification failed or timed out.' }

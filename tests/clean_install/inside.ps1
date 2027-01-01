# Runs inside the sandbox: install, start, capture a window, find it, quit, uninstall.
$out = 'C:\out\result.txt'
function Say($name, $ok, $detail = '') { "$(if ($ok) { 'OK  ' } else { 'FAIL' }) $name $detail" | Out-File $out -Append -Encoding utf8 }
function Until($seconds, $test) { $end = (Get-Date).AddSeconds($seconds); do { $r = & $test; if ($r) { return $r }; Start-Sleep 1 } while ((Get-Date) -lt $end) }
function Api($method, $path, $body) {
    $a = @{ Method = $method; Uri = "http://127.0.0.1:47891$path"; Headers = @{ Authorization = "Bearer $key" }; TimeoutSec = 30 }
    if ($body) { $a.Body = ($body | ConvertTo-Json -Depth 5); $a.ContentType = 'application/json' }
    Invoke-RestMethod @a
}
# The key of the application never leaves its memory, so the questions go to a service started here.
$key = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
function Running { try { (Invoke-RestMethod 'http://127.0.0.1:47891/health' -TimeoutSec 3).status -eq 'ok' } catch { $false } }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Photo($name) {
    $size = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $picture = New-Object Drawing.Bitmap $size.Width, $size.Height
    [Drawing.Graphics]::FromImage($picture).CopyFromScreen(0, 0, 0, 0, $picture.Size)
    $picture.Save("C:\out\$name.png")
}
function Serve($memory) {
    $start = New-Object Diagnostics.ProcessStartInfo "$($app.DirectoryName)\resources\reseen-daemon.exe"
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true; $start.RedirectStandardInput = $true
    $start.EnvironmentVariables['RESEEN_LAUNCH'] = 'stdin'
    $start.EnvironmentVariables['RESEEN_DATA'] = $memory
    $process = [Diagnostics.Process]::Start($start)
    $process.StandardInput.WriteLine("{`"key`":`"$key`"}"); $process.StandardInput.Flush()
    $null = Until 120 { Running }
    $process
}
function Close($process) {
    $process.StandardInput.Close()
    $null = Until 30 { -not (Get-Process reseen-daemon -ErrorAction SilentlyContinue) }
}
# What the service asked for (names and addresses, seen from inside), and what Windows shows for all our programs.
# The sandbox has no network: an attempt fails, but it is still counted.
function Alone($when) {
    $net = (Api GET '/api/shield').network
    $asked = @($net.destinations) + @($net.dns_lookups) | Where-Object { $_ } | ForEach-Object { "$($_.feature): $($_.host)" }
    $ours = @{}; Get-Process Reseen, reseen-daemon, reseen-mcp, reseen-cli -ErrorAction SilentlyContinue | ForEach-Object { $ours[[int]$_.Id] = $_.Name }
    $open = Get-NetTCPConnection -ErrorAction SilentlyContinue | Where-Object {
        $ours[[int]$_.OwningProcess] -and $_.State -ne 'Listen' -and $_.RemoteAddress -notin '127.0.0.1', '::1', '0.0.0.0', '::' } |
        ForEach-Object { "$($ours[[int]$_.OwningProcess]): $($_.RemoteAddress):$($_.RemotePort)" }
    Say "No connection to the outside, $when" ($net.outgoing_connections -eq 0 -and -not $asked -and -not $open) "$asked $open"
}
function Job($seconds) { Until $seconds { $s = Api GET '/api/backup'; if ($s.state -notin 'saving', 'restoring') { $s } } }
try {
    Say 'Nothing preinstalled' (-not (Get-Command node, tesseract -ErrorAction SilentlyContinue)) (Get-CimInstance Win32_OperatingSystem).Caption
    $clock = [Diagnostics.Stopwatch]::StartNew()
    Copy-Item C:\in\setup.exe "$env:TEMP\setup.exe"
    Start-Process "$env:TEMP\setup.exe" /S -Wait
    $app = Until 60 { Get-ChildItem "$env:LOCALAPPDATA\Programs", $env:ProgramFiles -Recurse -Filter Reseen.exe -ErrorAction SilentlyContinue | Select-Object -First 1 }
    Say 'Installed' ([bool]$app) "$([int]$clock.Elapsed.TotalSeconds) s, $($app.FullName)"
    Say 'Shortcuts' ((Test-Path "$HOME\Desktop\Reseen.lnk") -and (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Reseen.lnk"))
    $clock.Restart()
    Start-Process $app.FullName
    Say 'Service answers' ([bool](Until 120 { Running })) "$([int]$clock.Elapsed.TotalSeconds) s"
    Start-Sleep 6; Photo 'first-start'
    Say 'No key on the disk' (-not (Test-Path "$HOME\.reseen\api-token"))
    # The windows hide where they run from: the installer must still find them and close them.
    Start-Sleep 5   # the protection of the last window
    $first = @(Get-Process Reseen -ErrorAction SilentlyContinue).Id
    $again = Start-Process "$env:TEMP\setup.exe" /S -Wait -PassThru
    $left = @(Get-Process Reseen -ErrorAction SilentlyContinue | Where-Object { $first -contains $_.Id }).Count
    Say 'Updates over an open Reseen' ($first.Count -and $again.ExitCode -eq 0 -and -not $left -and (Test-Path $app.FullName)) "exit $($again.ExitCode)"
    if (-not (Get-Process Reseen -ErrorAction SilentlyContinue)) { Start-Process $app.FullName }
    Say 'Starts again after the update' ([bool](Until 120 { Running }))
    Get-Process Reseen -ErrorAction SilentlyContinue | Stop-Process -Force
    $stopped = Until 30 { -not (Get-Process reseen-daemon -ErrorAction SilentlyContinue) }
    Say 'The service stops with the app' ([bool]$stopped)
    $service = Serve "$HOME\.reseen"
    $status = Until 90 { $s = Api GET '/api/status'; if ($s.embedding_available) { $s } }
    Say 'Search by meaning ready' ([bool]$status)
    Alone 'after the start'
    Say 'Capture is off at first' (-not (Api GET '/api/settings').capture_enabled)
    Say 'Feed image retention is off at first' ((Api GET '/api/settings').feed_pictures_enabled -eq $false)
    $null = Api PATCH '/api/settings' @{ settings = @{ capture_enabled = $true } }
    if (-not (Api GET '/api/status').can_read) {
        Say 'Says that Windows has no text reader' $true
        # What the person does in the Windows settings, done from outside by run.ps1.
        New-Item C:\out\needs-reader -ItemType File -Force | Out-Null
        Say 'Notices the added text reader without restarting' ([bool](Until 90 { (Api GET '/api/status').can_read }))
    } else { Say 'Windows came with its text reader' $true }
    # A new Windows may come without Notepad: a plain window of our own shows the text.
    @"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
`$window = New-Object Windows.Forms.Form -Property @{ Text = 'Lighthouse notes'; Width = 900; Height = 500; TopMost = `$true }
`$window.Controls.Add((New-Object Windows.Forms.Label -Property @{ Text = 'The turquoise lighthouse opens on Thursday at noon.'; Dock = 'Fill'; Font = (New-Object Drawing.Font 'Segoe UI', 20) }))
`$window.Add_Shown({ `$window.Activate() })
[Windows.Forms.Application]::Run(`$window)
"@ | Out-File "$env:TEMP\window.ps1" -Encoding utf8
    $shown = Start-Process powershell "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $env:TEMP\window.ps1" -PassThru
    $found = Until 120 { $r = Api POST '/api/search' @{ query = 'turquoise lighthouse' }; if (@($r.results).Count) { $r } }
    Say 'A window is captured, read and found' ([bool]$found) "$(@($found.results)[0].window_title)"
    Photo 'window'
    Stop-Process -Id $shown.Id -ErrorAction SilentlyContinue
    $edge = Get-ChildItem "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($edge) {
        '<title>Harbour guide</title><body style="font:28px sans-serif"><h1>Harbour guide</h1><p>The crimson ferry leaves the old harbour every Sunday evening.</p>' | Out-File "$env:TEMP\harbour.html" -Encoding utf8
        Start-Process $edge.FullName "--no-first-run --no-default-browser-check --new-window `"file:///$($env:TEMP.Replace('\', '/'))/harbour.html`""
        $page = Until 90 { $r = Api POST '/api/search' @{ query = 'crimson ferry' }; if (@($r.results).Count) { $r } }
        Say 'A page in Edge is captured, read and found' ([bool]$page) "$(@($page.results)[0].window_title)"
        Photo 'edge'
    } else { Say 'Edge is missing here, page not tried' $true }
    # An agent without MCP, on a computer without Python or Node: a web request, then the command.
    $token = (Api POST '/api/agents' @{ name = 'Any agent'; scopes = @('context.read') }).token
    $web = Start-Job { param($token) Invoke-RestMethod 'http://127.0.0.1:47891/v1/tools/search_memory' -Method Post -TimeoutSec 60 -Headers @{ Authorization = "Bearer $token" } -Body '{"query": "turquoise lighthouse"}' | ConvertTo-Json -Depth 8 } -ArgumentList $token
    $question = Until 20 { @((Api GET '/api/agents/programs').questions)[0] }
    Say 'The person is asked about the agent' ([bool]$question) $question.name
    if ($question) { $null = Api POST "/api/agents/programs/$($question.id)" @{ allowed = $true } }
    Say 'Any agent, by web request' ((Wait-Job $web -Timeout 60 | Receive-Job) -match 'lighthouse')
    $command = Start-Job { param($token, $exe) $env:RESEEN_AGENT_TOKEN = $token; & $exe search turquoise lighthouse } -ArgumentList $token, "$($app.DirectoryName)\resources\reseen-cli.exe"
    if ($question = Until 12 { @((Api GET '/api/agents/programs').questions)[0] }) { $null = Api POST "/api/agents/programs/$($question.id)" @{ allowed = $true } }
    Say 'Any agent, by command' ((Wait-Job $command -Timeout 60 | Receive-Job | Out-String) -match 'lighthouse')
    Alone 'after captures, searches and agents'
    Start-Sleep 20
    Alone 'at rest'
    # A backup, then its return to a new memory, as after losing this computer.
    $null = Api PATCH '/api/settings' @{ settings = @{ capture_enabled = $false } }
    $copy = "$env:TEMP\memory.reseen"
    $recovery = (Api GET '/api/settings/privacy/recovery-key').key
    $null = Api POST '/api/backup' @{ path = $copy }
    $saved = Job 120
    Say 'A backup is written' ($saved.state -eq 'saved' -and (Test-Path $copy)) "$($saved.error) $($saved.result.bytes) bytes"
    Close $service
    $service = Serve "$env:TEMP\second"
    $null = Api POST '/api/backup/restore' @{ path = $copy; recovery_key = $recovery }
    $ready = Job 120
    Say 'The backup is accepted by a new memory' ($ready.state -eq 'ready') $ready.error
    Close $service
    $service = Serve "$env:TEMP\second"
    Say 'The memory is back' ((Api GET '/api/backup').at_start -eq 'restored' -and @((Api POST '/api/search' @{ query = 'turquoise lighthouse'; mode = 'text' }).results).Count -gt 0)
    Say 'Agents must be allowed again' (@((Api GET '/api/agents').agents).Count -eq 0)
    Alone 'after a return'
    Close $service
    # The model of the right size but damaged, then missing: it is said, and words still find.
    $model = "$($app.DirectoryName)\resources\models\all-MiniLM-L6-v2\onnx\model.onnx"
    $size = (Get-Item $model).Length
    foreach ($state in 'damaged', 'missing') {
        Remove-Item $model -Force
        if ($state -eq 'damaged') { $file = [IO.File]::Create($model); $file.SetLength($size); $file.Close() }
        $service = Serve "$env:TEMP\second"
        $said = Until 60 { (Api GET '/api/status').meaning -eq $state }
        Say "A $state model is said, and words still find" ($said -and @((Api POST '/api/search' @{ query = 'turquoise lighthouse' }).results).Count -gt 0)
        Alone "with a $state model"
        Close $service
    }
    $remove = Get-ChildItem $app.DirectoryName -Filter 'Uninstall*.exe' | Select-Object -First 1
    Start-Process $remove.FullName /S -Wait
    $gone = Until 60 { -not (Test-Path $app.FullName) }
    Say 'Uninstalled' ([bool]$gone)
    Say 'Memories are kept after uninstalling' (Test-Path "$HOME\.reseen\reseen.db")
} catch { Say 'Stopped by an error' $false "$_ $($_.InvocationInfo.PositionMessage)" }
Copy-Item "$HOME\.reseen\daemon.log" C:\out\ -ErrorAction SilentlyContinue
'END' | Out-File $out -Append -Encoding utf8

[CmdletBinding()]
param(
    [ValidateSet('Preflight','Watch','Check')]
    [string]$Mode = 'Preflight',
    [int]$TargetPid = 0,
    [Parameter(Mandatory)][string]$StateDir,
    [ValidateSet('watch','preflight')][string]$SnapshotKind = 'watch',
    [ValidateRange(1,60)][int]$IntervalSeconds = 5,
    [ValidateRange(1,300)][int]$MaxAgeSeconds = 15,
    [ValidateRange(0,4096)][double]$MinimumPhysicalGiB = 4,
    [ValidateRange(0,4096)][double]$MinimumCommitGiB = 4,
    [string[]]$AdditionalHostNames = @(),
    [string[]]$AdditionalWorkerNames = @(),
    [string]$InstanceStateDir,
    [ValidateSet('SketchUp','3dsMax','Blender','D5','Vray')][string]$InstanceFamily='SketchUp',
    [ValidateRange(1,64)][int]$InstanceLimit=1,
    [string]$InstanceRegistryDir=(Join-Path $env:LOCALAPPDATA 'Codex/render-instance-guard'),
    [ValidateSet('Unspecified','Vray','Cycles','Corona','D5','Other')][string]$SelectedRenderer='Unspecified',
    [ValidateSet('Ask','Keep')][string]$ForeignRendererPolicy='Ask'
)
$ErrorActionPreference = 'Stop'
$statePath = [IO.Path]::GetFullPath($StateDir)
$hostNames = @('SketchUp','3dsmax','blender','D5 Render','D5Render','D5_Render','D5Lite','D5_Editor') + $AdditionalHostNames
$workerNames = @('vray','vray_gpu','3dsmaxcmd','d5renderqueue') + $AdditionalWorkerNames
$allNames = @($hostNames + $workerNames | Sort-Object -Unique)
$utf8 = [Text.UTF8Encoding]::new($false)
$machineName = [Environment]::MachineName
$watchFile = Join-Path $statePath 'watch.json'
$preflightFile = Join-Path $statePath 'preflight.json'
$stopFile = Join-Path $statePath 'watch.stop'
$lease = $null
$instanceCache = $null
$instanceRoster = $null
$instanceStamp = $null

function Get-D5Notice([string]$Engine,[string]$Policy){
    $members=@()
    if($Engine -ne 'Unspecified'){
        $d5Names=@('D5.exe','D5Render.exe','D5 Render.exe','D5_Render.exe','D5_Editor.exe','D5Lite.exe','D5LiteDump.exe','D5Launcher.exe','Launcher.exe')
        $filter=($d5Names | ForEach-Object {"Name='$_'"}) -join ' OR '
        $members=@(foreach($os in (Get-CimInstance Win32_Process -Filter $filter -ErrorAction Stop)){
            $isVendorPath=$os.ExecutablePath -match '(?i)[\\/](?:D5(?:[ _-]?(?:Render|Lite|Launcher|Editor|Hub))?(?: for [^\\/]+)?|Dimension5)[\\/]'
            if($os.Name -eq 'Launcher.exe' -and !$isVendorPath){continue}
            $proc=Get-Process -Id $os.ProcessId -ErrorAction SilentlyContinue
            if(!$proc){continue}
            $role=switch($os.Name){
                'D5LiteDump.exe' {'crash_helper'} 'D5Lite.exe' {'D5_Lite'}
                'Launcher.exe' {'launcher'} 'D5Launcher.exe' {'launcher'} default {'D5_app'}
            }
            $identity=if($isVendorPath){'D5_install_path'}elseif($os.ExecutablePath){'D5_image_name_at_reported_path'}else{'image_only_path_unavailable'}
            $ticks=$null
            try{$ticks=$proc.StartTime.ToUniversalTime().Ticks.ToString()}catch{}
            [pscustomobject]@{pid=[int]$os.ProcessId;start_ticks=$ticks;name=$os.Name;role=$role;executable=$os.ExecutablePath;identity_basis=$identity}
        })
    }
    $foreign=$members.Count -gt 0 -and $Engine -notin @('Unspecified','D5')
    $ask=$foreign -and $Policy -eq 'Ask'
    [ordered]@{selected=$Engine;policy=$Policy;foreign_present=$foreign;needs_user_decision=$ask;processes=$members;
        action=if($ask){'ask_whether_to_keep_or_close_D5_before_starting_new_work'}elseif($foreign){'keep_existing_D5_processes'}else{'continue'}}
}

function Get-OwnershipStamp {
    $ledger=Get-Item -LiteralPath (Join-Path $InstanceRegistryDir 'instances.json') -ErrorAction SilentlyContinue
    if($ledger){return "$($ledger.LastWriteTimeUtc.Ticks):$($ledger.Length)"}
    return 'no-ledger'
}
function Get-HostRosterKey($List) {
    $images=switch($InstanceFamily){
        'SketchUp' { 'SketchUp' }
        '3dsMax' { '3dsmax' }
        'Blender' { 'blender' }
        'D5' { 'D5Render','D5 Render','D5_Render','D5_Editor','D5Lite' }
        'Vray' { }
    }
    $ids=foreach($member in $List){
        if($member.name -notin $images){continue}
        if($member.name -in @('D5Lite','blender')){
            $osProc=Get-CimInstance Win32_Process -Filter "ProcessId=$($member.pid)" -ErrorAction Stop
            $line=$osProc.CommandLine
            if($member.name -eq 'blender' -and $line -match '(^|\s)"?(?:-b|--background)"?(\s|$)'){continue}
            if($member.name -eq 'D5Lite' -and $osProc.ExecutablePath -match '[\\/]D5 Lite for SketchUp[\\/]D5Lite\.exe$' -and
                $line -match '\s"?--host-id=' -and $line -match '\s"?--dcc-version=sketchup_'){continue}
        }
        "$($member.name):$($member.pid):$($member.started_ticks)"
    }
    return (@($ids | Sort-Object) -join '|')
}
function Get-InstanceSummary($List){
    $key=Get-HostRosterKey $List
    $stamp=Get-OwnershipStamp
    if($script:instanceCache -and $script:instanceCache.valid -and $key -ceq $script:instanceRoster -and $stamp -ceq $script:instanceStamp){return $script:instanceCache}
    $params=@{Mode='Inspect';StateDir=$InstanceStateDir;RegistryDir=$InstanceRegistryDir;Family=$InstanceFamily;Role='Host';Limit=$InstanceLimit}
    $local=Join-Path $PSScriptRoot 'instance-guard.ps1'
    $sibling=Join-Path ([IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))) 'dcc-session-watchdog/scripts/instance-guard.ps1'
    $which=if([IO.File]::Exists($local)){$local}else{$sibling}
    try{
        if(![IO.File]::Exists($which)){throw "No instance guard found at $which"}
        $output=& $which @params
        $result=($output -join [Environment]::NewLine)|ConvertFrom-Json
        if($LASTEXITCODE -ne 0 -or $result.error -or !$result.machine){throw "Instance inventory unavailable: $($result.error)"}
        $sessions=@($result.processes|Where-Object {$_.family -eq $InstanceFamily -and $_.role -in @('Host','Unverified')})
        $counts=[ordered]@{}
        foreach($category in 'owned','user','preexisting_unattributed','other_task','unknown'){
            $counts[$category]=@($sessions|Where-Object ownership -eq $category).Count
        }
        $unresolved=@($sessions|Where-Object {$_.role -eq 'Unverified' -or $_.ownership -eq 'unknown'})
        $block=@()
        if($counts.owned -gt $InstanceLimit){$block+='instance_owned_over_limit'}
        if($unresolved.Count){$block+='instance_roster_needs_classification'}
        $summary=[ordered]@{valid=$true;family=$InstanceFamily;limit=$InstanceLimit;state_dir=$InstanceStateDir;registry_dir=$InstanceRegistryDir;
            counts=$counts;warnings=@($result.warnings);reasons=$block;inspected_utc=$result.observed_utc}
        $script:instanceStamp=Get-OwnershipStamp
        $script:instanceRoster=$key
        $script:instanceCache=$summary
        return $summary
    }catch{
        $script:instanceCache=$null
        return [ordered]@{valid=$false;family=$InstanceFamily;limit=$InstanceLimit;state_dir=$InstanceStateDir;registry_dir=$InstanceRegistryDir;
            counts=$null;warnings=@($_.Exception.Message);reasons=@('instance_inventory_unavailable')}
    }
}

function Write-AtomicJson($Path,$Data) {
    $temporary = "$Path.$PID.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($temporary,($Data | ConvertTo-Json -Compress -Depth 6),$utf8)
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($temporary,$Path,[System.Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($temporary,$Path)
        }
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}
function Get-Identity($Process) {
    [ordered]@{
        pid = $Process.Id
        name = $Process.ProcessName
        started_utc = $Process.StartTime.ToUniversalTime().ToString('o')
        started_ticks = $Process.StartTime.ToUniversalTime().Ticks.ToString()
        working_set_bytes = [long]$Process.WorkingSet64
        private_bytes = [long]$Process.PrivateMemorySize64
    }
}
function Test-Identity($Record) {
    if (!$Record) { return $false }
    $p = Get-Process -Id $Record.pid -ErrorAction SilentlyContinue
    return ($p -and $p.ProcessName -eq $Record.name -and $p.StartTime.ToUniversalTime().Ticks.ToString() -eq [string]$Record.started_ticks)
}
function Get-MatchingProcesses {
    foreach ($proc in (Get-Process -Name $allNames -ErrorAction SilentlyContinue)) {
        try { Get-Identity $proc } catch {
            if (Get-Process -Id $proc.Id -ErrorAction SilentlyContinue) { throw }
        }
    }
}
function Get-ActiveWorkers($List) {
    foreach ($candidate in $List) {
        if ($candidate.name -notin $workerNames) { continue }
        if ($candidate.name -in @('vray','vray_gpu')) {
            try {
                $info=Get-CimInstance Win32_Process -Filter "ProcessId=$($candidate.pid)" -ErrorAction Stop
                if ($info -and $info.CommandLine -match '(?i)^\s*(?:"[^"]*vray(?:_gpu)?(?:\.exe)?"|(?:[^\s"]*[/\\])?vray(?:_gpu)?(?:\.exe)?)\s+--?(help|version)\s*$') { continue }
            } catch { }
        }
        $candidate
    }
}
function Get-Observation($Bound) {
    $mem = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction Stop
    if (!$mem -or [long]$mem.CommitLimit -le 0 -or [long]$mem.CommittedBytes -le 0) { throw 'Memory and commit counters unavailable' }
    $available = [long]$mem.AvailableBytes
    $commit = [long]$mem.CommitLimit - [long]$mem.CommittedBytes
    $list = @(Get-MatchingProcesses)
    $workers = @(Get-ActiveWorkers $list)
    $target = if ($Bound) { $list | Where-Object { $_.pid -eq $Bound.pid -and $_.started_utc -eq $Bound.started_utc -and $_.name -eq $Bound.name } | Select-Object -First 1 }
    $reasons = [Collections.Generic.List[string]]::new()
    if ($available -lt [long]($MinimumPhysicalGiB*1GB)) { $reasons.Add('low_system_physical') }
    if ($commit -lt [long]($MinimumCommitGiB*1GB)) { $reasons.Add('low_system_commit') }
    foreach ($su in @($list | Where-Object { $_.name -eq 'SketchUp' })) {
        $latch = Join-Path $statePath "su-$($su.pid)-$($su.started_ticks).threshold"
        if ($su.private_bytes -ge 14GB -or $su.working_set_bytes -ge 13.5GB) {
            if (![IO.File]::Exists($latch)) {
                try { [IO.File]::Open($latch,[IO.FileMode]::CreateNew).Dispose() }
                catch [IO.IOException] { if (![IO.File]::Exists($latch)) { throw } }
            }
        }
        if ([IO.File]::Exists($latch)) { $reasons.Add("sketchup_per_process_latched:$($su.pid)") }
    }
    if ($workers.Count) { $reasons.Add('standalone_worker_present') }
    $valid = (!$Bound -or $null -ne $target)
    if (!$valid) { $reasons.Add('bound_host_exited_or_replaced') }
    $ownership=$null
    $notice=Get-D5Notice $SelectedRenderer $ForeignRendererPolicy
    if($notice.needs_user_decision){$reasons.Add('foreign_renderer_pending_confirmation')}
    if($InstanceStateDir){
        $ownership=Get-InstanceSummary $list
        if(!$ownership.valid){$valid=$false}
        foreach($reason in $ownership.reasons){$reasons.Add($reason)}
    }
    [ordered]@{
        format = 1; mode = $Mode; machine = $machineName; observed_utc = [DateTimeOffset]::UtcNow.ToString('o'); observed_unix_ms=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        watcher_pid = $PID; watcher = $monitorIdentity; target = $Bound; target_current = $target
        observation_valid = $valid; stop_before_next_render = (!$valid -or $reasons.Count -gt 0); reasons = $reasons.ToArray()
        free_physical_bytes = $available; free_commit_bytes = $commit; committed_bytes = [long]$mem.CommittedBytes
        commit_limit_bytes = [long]$mem.CommitLimit; min_physical_gib = $MinimumPhysicalGiB; min_commit_gib = $MinimumCommitGiB
        host_names = $hostNames; worker_names = $workerNames; observed_processes = $list; workers = $workers; instance_guard=$ownership; renderer_notice=$notice
    }
}
function Return-Decision($Valid,$Block,$Reasons) {
    [ordered]@{observation_valid=$Valid;stop_before_next_render=$Block;reasons=@($Reasons)} | ConvertTo-Json -Compress
    if (!$Valid) { exit 3 }
    if ($Block) { exit 2 }
    exit 0
}
try {
    $monitorIdentity = Get-Identity (Get-Process -Id $PID)
    if ($Mode -eq 'Check') {
        $inputPath = if ($SnapshotKind -eq 'watch') { $watchFile } else { $preflightFile }
        $row = [IO.File]::ReadAllText($inputPath) | ConvertFrom-Json
        $age = ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - [long]$row.observed_unix_ms) / 1000
        if ($row.machine -ne $machineName -or $row.format -ne 1 -or $age -lt -1 -or $age -gt $MaxAgeSeconds) {
            Return-Decision $false $true @('snapshot_stale_or_wrong_machine')
        }
        if (($TargetPid -gt 0 -and $row.target.pid -ne $TargetPid) -or ($row.target -and !(Test-Identity $row.target))) {
            Return-Decision $false $true @('bound_host_changed_or_missing')
        }
        if ($SnapshotKind -eq 'watch' -and !(Test-Identity $row.watcher)) { Return-Decision $false $true @('watcher_not_running') }
        if($InstanceStateDir -and (!$row.instance_guard -or !$row.instance_guard.valid -or $row.instance_guard.family -ne $InstanceFamily -or
            $row.instance_guard.limit -ne $InstanceLimit -or [IO.Path]::GetFullPath($row.instance_guard.state_dir) -ine [IO.Path]::GetFullPath($InstanceStateDir) -or
            [IO.Path]::GetFullPath($row.instance_guard.registry_dir) -ine [IO.Path]::GetFullPath($InstanceRegistryDir))){
            Return-Decision $false $true @('instance_snapshot_missing_or_mismatched')
        }
        if (!$row.observation_valid) { Return-Decision $false $true $row.reasons }
        $workerNames = @($row.worker_names)
        $liveWorkers = @(foreach ($process in (Get-Process -Name $workerNames -ErrorAction SilentlyContinue)) { Get-Identity $process })
        $workerCheck = @(Get-ActiveWorkers $liveWorkers)
        if ($workerCheck.Count -gt 0) { Return-Decision $true $true @('standalone_worker_present') }
        $currentEngine=if($PSBoundParameters.ContainsKey('SelectedRenderer')){$SelectedRenderer}elseif($row.renderer_notice){$row.renderer_notice.selected}else{'Unspecified'}
        $currentPolicy=if($PSBoundParameters.ContainsKey('ForeignRendererPolicy')){$ForeignRendererPolicy}elseif($row.renderer_notice){$row.renderer_notice.policy}else{'Ask'}
        $actualNotice=Get-D5Notice $currentEngine $currentPolicy
        $activeReasons=@($row.reasons|Where-Object {$_ -and $_ -ne 'foreign_renderer_pending_confirmation'})
        if($actualNotice.needs_user_decision){$activeReasons+='foreign_renderer_pending_confirmation'}
        Return-Decision $true ([bool]$activeReasons.Count) $activeReasons
    }
    [IO.Directory]::CreateDirectory($statePath) | Out-Null
    $bound = $null
    if ($TargetPid -gt 0) {
        $bound = Get-Identity (Get-Process -Id $TargetPid -ErrorAction Stop)
        if ($bound.name -notin $allNames) { throw "PID $TargetPid has unsupported name $($bound.name); identify the actual DCC or worker" }
    }
    if ($Mode -eq 'Preflight') {
        $row = Get-Observation $bound
        Write-AtomicJson $preflightFile $row
        Return-Decision $row.observation_valid $row.stop_before_next_render $row.reasons
    }
    if (!$bound) { throw 'Watch requires a confirmed desktop TargetPid' }
    $lease = [IO.File]::Open((Join-Path $statePath 'watch.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    while (!(Test-Path -LiteralPath $stopFile)) {
        $row = Get-Observation $bound
        Write-AtomicJson $watchFile $row
        [IO.File]::AppendAllText((Join-Path $statePath 'telemetry.jsonl'),($row|ConvertTo-Json -Depth 6 -Compress)+[Environment]::NewLine,$utf8)
        if (!$row.observation_valid) { exit 3 }
        Start-Sleep -Seconds $IntervalSeconds
    }
} catch {
    Return-Decision $false $true @($_.Exception.Message)
} finally {
    if ($lease) { $lease.Dispose() }
}

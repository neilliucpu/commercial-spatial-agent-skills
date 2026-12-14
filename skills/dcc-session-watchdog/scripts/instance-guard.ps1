# Windows PowerShell 5.1 / PowerShell 7. Call in the actual desktop session.
[CmdletBinding()]
param(
    [ValidateSet('Baseline','Inspect','Check','Launch','Import','ProtectUser')][string]$Mode='Inspect',
    [Parameter(Mandatory)][string]$StateDir,
    [string]$RegistryDir=(Join-Path $env:LOCALAPPDATA 'Codex/render-instance-guard'),
    [ValidateSet('SketchUp','3dsMax','Blender','D5','Vray')][string]$Family='SketchUp',
    [ValidateSet('Host','Worker')][string]$Role='Host',
    [ValidateRange(1,64)][int]$Limit=1,
    [int]$ReplacePid=0,[string]$ReplaceStartTicks,
    [string]$Executable,[string[]]$AppArguments=@(),[string]$ArgsJsonPath,
    [int]$TargetPid=0,[string]$StartTicks,[string]$ExpectedArgument,[string]$ProofPath,
    [switch]$ConfirmTaskLaunch,
    [ValidateRange(5,3600)][int]$ReservationSeconds=60
)
$ErrorActionPreference='Stop'
$machine=[Environment]::MachineName
$registry=[IO.Path]::GetFullPath($RegistryDir)
$state=[IO.Path]::GetFullPath($StateDir)
$registryFile=Join-Path $registry 'instances.json'
$baselineFile=Join-Path $state 'baseline.json'
$lastFile=Join-Path $state 'instance-last.json'
$utf8=[Text.UTF8Encoding]::new($false)
$lock=$null
$exitCode=3
$names=@{
    SketchUp=@('SketchUp.exe'); '3dsMax'=@('3dsmax.exe','3dsmaxcmd.exe','3dsmaxbatch.exe')
    Blender=@('blender.exe'); D5=@('D5.exe','D5Render.exe','D5 Render.exe','D5_Render.exe','D5_Editor.exe','D5Lite.exe','D5LiteDump.exe','D5Launcher.exe','Launcher.exe')
    Vray=@('vray.exe','vray_gpu.exe')
}
function Get-Digest([string]$Value){
    $sha=[Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($Value))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
function Save-Json($Path,$Value){
    $tmp="$Path.$PID.$([guid]::NewGuid().ToString('N')).tmp"
    try{
        [IO.File]::WriteAllText($tmp,($Value|ConvertTo-Json -Depth 12 -Compress),$utf8)
        if([IO.File]::Exists($Path)){ [IO.File]::Replace($tmp,$Path,[System.Management.Automation.Language.NullString]::Value) }
        else{[IO.File]::Move($tmp,$Path)}
    }finally{if([IO.File]::Exists($tmp)){[IO.File]::Delete($tmp)}}
}
function Read-Json($Path){ [IO.File]::ReadAllText($Path)|ConvertFrom-Json }
function Read-LaunchArguments([string]$Path){
    $text=[IO.File]::ReadAllText([IO.Path]::GetFullPath($Path))
    if(!$text.TrimStart().StartsWith('[')){throw 'Expected JSON arguments array'}
    $parse=@{InputObject=$text}
    if($PSVersionTable.PSVersion.Major -ge 7){$parse.NoEnumerate=$true}
    $values=ConvertFrom-Json @parse
    foreach($value in $values){
        if($value -isnot [string]){throw 'Arguments must be JSON strings'}
    }
    return ,$values
}
function Same-Path([string]$Left,[string]$Right){
    if(!$Left -or !$Right){return $false}
    return [IO.Path]::GetFullPath($Left) -ieq [IO.Path]::GetFullPath($Right)
}
function Get-Argv([string]$Line){
    if(!$Line){return}
    if(!('CodexInstanceGuard.CommandArgs' -as [type])){
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace CodexInstanceGuard {
  public static class CommandArgs {
    [DllImport("shell32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    static extern IntPtr CommandLineToArgvW(string command, out int argc);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr p);
    public static string[] Parse(string command) {
      int n; IntPtr a=CommandLineToArgvW(command, out n);
      if(a==IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
      try { string[] r=new string[n]; for(int i=0;i<n;i++) r[i]=Marshal.PtrToStringUni(Marshal.ReadIntPtr(a,i*IntPtr.Size)); return r; }
      finally { LocalFree(a); }
    }
  }
}
'@
    }
    [CodexInstanceGuard.CommandArgs]::Parse($Line)
}
function Classify($Image,$Arguments,$Readable,$ImagePath){
    $familyName=($names.Keys|Where-Object {$Image -in $names[$_]}) | Select-Object -First 1
    if(!$familyName){return}
    $kind='Host'
    if($Image -eq 'Launcher.exe' -and $ImagePath -notmatch '(?i)[\\/](?:D5(?:[ _-]?(?:Render|Lite|Launcher|Editor|Hub))?(?: for [^\\/]+)?|Dimension5)[\\/]'){return}
    if($Image -in @('D5LiteDump.exe','D5Launcher.exe','Launcher.exe')){$kind='Helper'}
    elseif(!$Readable){$kind='Unverified'}
    elseif($Image -eq 'D5Lite.exe' -and $ImagePath -match '[\\/]D5 Lite for SketchUp[\\/]D5Lite\.exe$' -and
        @($Arguments -match '^--host-id=').Count -and @($Arguments -match '^--dcc-version=sketchup_').Count){$kind='Helper'}
    elseif($familyName -eq 'Vray'){
        if($Arguments.Count -eq 1 -and $Arguments[0] -match '^--?(help|version)$'){ $kind='Query' }
        else{$kind='Worker'}
    }elseif($Image -in @('3dsmaxcmd.exe','3dsmaxbatch.exe') -or ($familyName -eq 'Blender' -and ($Arguments -contains '-b' -or $Arguments -contains '--background'))){$kind='Worker'}
    [pscustomobject]@{family=$familyName;role=$kind}
}
function Get-Inventory{
    $filter=(($names.Values|ForEach-Object {$_}|Sort-Object -Unique|ForEach-Object {"Name='$_'"}) -join ' OR ')
    foreach($item in (Get-CimInstance Win32_Process -Filter $filter -ErrorAction Stop)){
        $proc=Get-Process -Id $item.ProcessId -ErrorAction SilentlyContinue
        if(!$proc){continue}
        $ticks='';try{$ticks=$proc.StartTime.ToUniversalTime().Ticks.ToString()}catch{}
        $exe=$item.ExecutablePath
        $cmd=$item.CommandLine
        $argv=@(Get-Argv $cmd|Select-Object -Skip 1)
        $c=Classify $item.Name $argv ([bool]($exe -and $cmd -and $ticks)) $exe
        if(!$c){continue}
        [pscustomobject]@{pid=[int]$item.ProcessId;start_ticks=$ticks;name=$item.Name;family=$c.family;role=$c.role;session_id=$item.SessionId;
            executable=$exe;command_sha256=if($cmd){Get-Digest $cmd}else{$null};args=$argv}
    }
}
function Redact($Row){$Row|Select-Object pid,start_ticks,name,family,role,session_id,executable,command_sha256}
function Key($Row){"$($Row.pid):$($Row.start_ticks)"}
function Same-Definition($A,$B){
    return $A -and $B -and $A.start_ticks -and $B.start_ticks -and (Key $A) -eq (Key $B) -and $A.name -eq $B.name -and (Same-Path $A.executable $B.executable) -and $A.command_sha256 -and $A.command_sha256 -eq $B.command_sha256
}
function Get-RoleOwner($Item){
    $proof=@($reg.owners|Where-Object {Same-Definition $_.identity $Item})|Select-Object -First 1
    if($proof){if($proof.task -eq $taskId){return 'owned'}else{return 'other_task'}}
    if(@($reg.protected_users|Where-Object {Same-Definition $_ $Item}).Count){return 'user'}
    if(@($baseline.processes|Where-Object {Same-Definition $_ $Item}).Count){return 'preexisting_unattributed'}
    return 'unknown'
}
function Quote-WinArg([string]$Text){
    if($Text -ne '' -and $Text -notmatch '[\s"]'){return $Text}
    return '"' + [regex]::Replace([regex]::Replace($Text,'(\\*)"','$1$1\"'),'(\\+)$','$1$1') + '"'
}
function Verify-Import($Live){
    if(!$ConfirmTaskLaunch -or !$ProofPath -or !$ExpectedArgument -or !$Executable){throw 'Import requires explicit task-launch confirmation, original runtime receipt, executable and model argument'}
    if(!(Same-Path $Live.executable $Executable)){throw 'Image path mismatches import evidence'}
    if(!(@($Live.args|Where-Object {$_ -eq $ExpectedArgument -or (($_ -match '^(?:[a-zA-Z]:[\\/]|\\\\)') -and (Same-Path $_ $ExpectedArgument))}).Count)){throw 'Expected full argument not in actual OS command line'}
    $proof=Read-Json $ProofPath
    if(!$proof.model -or $proof.pid -ne $Live.pid -or !(Same-Path $proof.model $ExpectedArgument) -or !$proof.time){throw 'Application receipt lacks matching PID/model/time'}
    $when=[DateTimeOffset]::Parse([string]$proof.time)
    if($when.UtcTicks -lt [long]$Live.start_ticks -or $when -gt [DateTimeOffset]::UtcNow.AddSeconds(2)){throw 'Application receipt is outside the current process lifetime'}
}
function Run-Guard {
    $script:taskId=Get-Digest ($machine.ToUpperInvariant()+'|'+$state.TrimEnd('\','/').ToUpperInvariant())
    $script:reg=if(Test-Path -LiteralPath $registryFile){Read-Json $registryFile}else{[pscustomobject]@{schema=1;machine=$machine;owners=@();protected_users=@();reserved=@()}}
    if($reg.machine -ne $machine -or $reg.schema -ne 1){throw 'Unexpected registry machine/schema'}
    $live=@(Get-Inventory)
    $script:baseline=if(Test-Path -LiteralPath $baselineFile){Read-Json $baselineFile}else{
        $b=[pscustomobject]@{schema=1;machine=$machine;task=$taskId;registry=$registry;time=[DateTimeOffset]::UtcNow.ToString('o');processes=@($live|ForEach-Object {Redact $_})}
        Save-Json $baselineFile $b
        $b
    }
    if($baseline.task -ne $taskId -or !(Same-Path $baseline.registry $registry)){throw 'Task baseline is bound to another task directory or registry'}
    $now=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $reservationCountBefore=@($reg.reserved).Count
    $reg.reserved=@($reg.reserved|Where-Object {
        $r=$_
        if($now -lt $r.expires_ms){return $true}
        # A crash between launch and registration can leave a real host. Preserve its slot
        # until that candidate exits or a matching runtime receipt reconciles ownership.
        return [bool](@($live|Where-Object {
            $_.family -eq $r.family -and $_.role -in @($r.role,'Unverified') -and ((Key $_) -notin $r.preexisting_keys) -and
            (!$_.executable -or (Same-Path $_.executable $r.executable)) -and
            (!$_.start_ticks -or ([long]$_.start_ticks -ge [long]$r.started_ticks -and [long]$_.start_ticks -le [DateTimeOffset]::FromUnixTimeMilliseconds($r.expires_ms).AddSeconds(5).UtcTicks))
        }).Count)
    })
    if(!(Test-Path -LiteralPath $registryFile) -or $reg.reserved.Count -ne $reservationCountBefore){Save-Json $registryFile $reg}
    if($Mode -in @('Import','ProtectUser')){
        $item=$live|Where-Object {$_.pid -eq $TargetPid}|Select-Object -First 1
        if(!$item -or !$StartTicks -or $item.start_ticks -ne $StartTicks -or $item.role -ne $Role -or $item.family -ne $Family){throw 'Exact target identity, family and role are required'}
        $owner=Get-RoleOwner $item
        if($Mode -eq 'ProtectUser'){
            if($owner -in @('owned','other_task')){throw 'Existing task ownership conflicts with user declaration'}
            if($owner -ne 'user'){$reg.protected_users+=@(Redact $item)}
        }else{
            if($owner -in @('other_task','user')){throw 'Another owner already protects this process'}
            Verify-Import $item
            if($owner -ne 'owned'){$reg.owners+=@([pscustomobject]@{task=$taskId;identity=(Redact $item);proof='host_receipt';receipt_sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath $ProofPath).Hash})}
            $reg.reserved=@($reg.reserved|Where-Object {
                !($_.task -eq $taskId -and $_.family -eq $Family -and $_.role -eq $Role -and (Same-Path $_.executable $item.executable) -and
                ((Key $item) -notin $_.preexisting_keys) -and [long]$item.start_ticks -ge [long]$_.started_ticks -and
                $_.args_hash -eq (Get-Digest (ConvertTo-Json -Compress -InputObject @($item.args))))
            })
        }
        Save-Json $registryFile $reg
    }
    $report=@(foreach($item in $live){
        $public=Redact $item
        $public|Add-Member NoteProperty ownership (Get-RoleOwner $item)
        $public
    })
    $familyHosts=@($report|Where-Object {$_.family -eq $Family -and $_.role -eq $Role})
    $owned=@($familyHosts|Where-Object ownership -eq 'owned')
    $reasons=@()
    $warnings=@()
    if($familyHosts.Count -gt 1){$warnings+='simultaneous_family_instances'}
    $unexplained=@($report|Where-Object {
        $_.family -eq $Family -and ($_.role -eq 'Unverified' -or ($_.role -eq $Role -and $_.ownership -eq 'unknown'))
    })
    if($unexplained.Count){$warnings+='unexplained_or_unverified_family_instance'}
    if($owned.Count -gt $Limit){$warnings+='existing_owned_count_exceeds_limit'}
    $retained=@($reg.reserved|Where-Object {$_.task -eq $taskId -and $_.family -eq $Family -and $_.role -eq $Role})
    if($retained.Count){$warnings+='unresolved_launch_reservation'}
    if($Mode -in @('Check','Launch')){
        if($unexplained.Count){$reasons+='classify_unexplained_family_instance_before_launch'}
        if($owned.Count+$retained.Count -ge $Limit){$reasons+='owned_cap_or_reserved_slot'}
        foreach($o in @($reg.owners|Where-Object {$_.task -eq $taskId -and $_.identity.family -eq $Family -and $_.identity.role -eq $Role})){
            if(@($live|Where-Object {$_.pid -eq $o.identity.pid -and (!$_.start_ticks -or $_.start_ticks -eq $o.identity.start_ticks) -and !(Same-Definition $o.identity $_)}).Count){$reasons+='owned_pid_identity_unverified';break}
        }
        if($ReplacePid -gt 0 -or $ReplaceStartTicks){
            $prior=$reg.owners|Where-Object {$_.task -eq $taskId -and $_.identity.family -eq $Family -and $_.identity.role -eq $Role -and $_.identity.pid -eq $ReplacePid -and $_.identity.start_ticks -eq $ReplaceStartTicks}|Select-Object -First 1
            if(!$prior){$reasons+='unproven_replacement_target'}
            elseif(@($live|Where-Object {$_.pid -eq $ReplacePid -and (!$_.start_ticks -or $_.start_ticks -eq $ReplaceStartTicks)}).Count){$reasons+='specified_predecessor_still_alive'}
        }
        if(!$reasons.Count -and $familyHosts.Count){$warnings+='new_instance_would_coexist_with_existing_family_session'}
    }
    $launched=$null
    if($Mode -eq 'Launch' -and !$reasons.Count){
        $exe=(Get-Item -LiteralPath $Executable -ErrorAction Stop).FullName
        if($ArgsJsonPath){
            if($AppArguments.Count){throw 'Choose inline arguments or a JSON string array'}
            $AppArguments=Read-LaunchArguments $ArgsJsonPath
        }
        $image=[IO.Path]::GetFileName($exe)
        $c=Classify $image $AppArguments $true $exe
        if(!$c -or $c.family -ne $Family -or $c.role -ne $Role){throw 'Executable or arguments identify another role or family'}
        $argsHash=Get-Digest (ConvertTo-Json -Compress -InputObject @($AppArguments))
        $res=[pscustomobject]@{token=[guid]::NewGuid().ToString('N');task=$taskId;family=$Family;role=$Role;executable=$exe;args_hash=$argsHash;started_ticks=[DateTime]::UtcNow.Ticks.ToString();expires_ms=$now+$ReservationSeconds*1000;preexisting_keys=@($live|ForEach-Object {Key $_})}
        $reg.reserved+=@($res)
        Save-Json $registryFile $reg
        $launch=@{FilePath=$exe;PassThru=$true}
        if($AppArguments.Count){$launch.ArgumentList=(($AppArguments|ForEach-Object {Quote-WinArg $_}) -join ' ')}
        if($Role -eq 'Worker'){$launch.WindowStyle='Hidden'}
        $p=Start-Process @launch
        $started=$p.StartTime.ToUniversalTime().Ticks.ToString()
        $res|Add-Member NoteProperty returned_pid $p.Id
        $res|Add-Member NoteProperty returned_start_ticks $started
        Save-Json $registryFile $reg
        $candidate=$null
        for($i=0;$i -lt 8 -and !$candidate;$i++){
            $candidate=@(Get-Inventory)|Where-Object {$_.pid -eq $p.Id -and $_.start_ticks -eq $started -and $_.name -eq $image -and (Same-Path $_.executable $exe) -and $_.family -eq $Family -and $_.role -eq $Role -and (Get-Digest (ConvertTo-Json -Compress -InputObject @($_.args))) -eq $argsHash}|Select-Object -First 1
            if(!$candidate){Start-Sleep -Milliseconds 120}
        }
        if(!$candidate){throw "Process identity could not be verified after launch (PID $($p.Id)); slot reserved for reconciliation"}
        $launched=Redact $candidate
        $reg.owners+=@([pscustomobject]@{task=$taskId;identity=$launched;proof='launch_return_verified'})
        $reg.reserved=@($reg.reserved|Where-Object token -ne $res.token)
        Save-Json $registryFile $reg
    }
    $out=[ordered]@{mode=$Mode;machine=$machine;task=$taskId;family=$Family;role=$Role;limit=$Limit;owned_before_launch=$owned.Count;reservation_count=$retained.Count;
        permitted=(!$reasons.Count);reasons=$reasons;warnings=$warnings;processes=$report;launched=$launched;observed_utc=[DateTimeOffset]::UtcNow.ToString('o')}
    Save-Json $lastFile $out
    $out|ConvertTo-Json -Depth 8 -Compress
    $script:exitCode=if($reasons.Count){2}else{0}
}
try{
    [void][IO.Directory]::CreateDirectory($registry)
    [void][IO.Directory]::CreateDirectory($state)
    $lockPath=Join-Path $registry 'instances.lock'
    $deadline=[datetime]::UtcNow.AddSeconds(15)
    while(!$lock){
        try{$lock=[IO.File]::Open($lockPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)}
        catch [IO.IOException]{if([datetime]::UtcNow -gt $deadline){throw};Start-Sleep -Milliseconds 100}
    }
    Run-Guard
}catch{
    [ordered]@{mode=$Mode;permitted=$false;error=$_.Exception.Message;line=$_.InvocationInfo.ScriptLineNumber}|ConvertTo-Json -Compress
}finally{if($lock){$lock.Dispose()}}
exit $exitCode

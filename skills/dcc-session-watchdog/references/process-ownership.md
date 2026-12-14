# Windows Instance Ownership & Guard Reference

Run [instance-guard.ps1](../scripts/instance-guard.ps1) in a desktop PowerShell session. Process counts include headless helpers and background workers (`3dsmaxbatch.exe`, `3dsmaxcmd.exe`, `blender.exe -b`, `vray.exe`).

## Fixed Task Directory

All tasks share the default machine registry (`%LOCALAPPDATA%/Codex/render-instance-guard`), while each task keeps its own `-StateDir` (e.g., `./work/instances`). Take a `Baseline` on first entry and run `Inspect` on subsequent checks:

```powershell
$guardSkillDir = '<path-to-dcc-session-watchdog>'
$instance = Join-Path $guardSkillDir 'scripts/instance-guard.ps1'
$state = Join-Path (Get-Location) 'work/instances'

& $instance -Mode Baseline -StateDir $state -Family SketchUp
& $instance -Mode Inspect -StateDir $state -Family SketchUp
```

## Launch, Replacement & User Protection

- **Launch**: Prepare a JSON string array containing the model path and allowed flags, then run `-Mode Launch -StateDir $state -Family SketchUp -Limit 1 -Executable <exe-path> -ArgsJsonPath <args.json>`. Reservations and launches run under `instances.lock` to avoid slot races.
- **Replace**: Pass `-ReplacePid <pid> -ReplaceStartTicks <ticks>` from the previous receipt when restarting a crashed or closed host. Launch is blocked if the prior identity is still alive.
- **ProtectUser / Import**: Use `-Mode ProtectUser` to mark user-opened sessions as protected, or `-Mode Import -ConfirmTaskLaunch` only when matching PID, start ticks, executable path, command line, and runtime receipt prove task ownership.
- **Exit Codes**: `0` = permitted / success, `2` = instance cap reached or unexplained instance requires classification, `3` = invalid arguments or execution error.
- **Resident Watch**: Keep continuous memory watching disabled by default; only invoke `render-guard.ps1` in `commercial-render-automation` when explicitly authorized for an unstable session.

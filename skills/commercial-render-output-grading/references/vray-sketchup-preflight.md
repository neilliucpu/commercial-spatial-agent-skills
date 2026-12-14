# SketchUp + V-Ray Render Preflight & Recovery

## Host & Standalone Entry Verification

- **Host version & build**: Record SketchUp version, V-Ray for SketchUp extension version, and V-Ray Standalone core build (`vray.exe -version` and export header). Verify active Scene Page, Safe Frame, perspective/two-point tilt, tags, hidden objects, section planes, and face orientations before exporting.
- **Region / Alpha Hygiene**: When rendering full frames, pass `-region=none` explicitly so residual crop regions do not leave unrendered transparent borders. When delivering opaque 24-bit RGB PNGs, disable alpha output or verify PNG IHDR bit depth and color type on the decoded file.

## Standalone Engine & Sampling Controls

Lock the target delivery engine (`cpu`, `cuda-cpu`, `cuda-gpu`, `cuda-hybrid`, or `rtx`) before running A/B comparisons. Never mix engines across a paired comparison without re-baselining.

| Task | Recommended Standalone Parameters |
| --- | --- |
| Full-frame test render | `vray.exe -sceneFile=<view.vrscene> -imgFile=<out.png> -imgWidth=<w> -imgHeight=<h> -region=none` |
| Named camera + pixel ROI | Add `-camera=<scene_name>` and `-crop=x0;y0;x1;y1` (quote semicolon string in PowerShell) |
| GPU device scoping | Set process-scoped `VRAY_GPU_PLATFORMS` (e.g., `gpu;cpu` for CUDA hybrid) before launching |

- **CPU Progressive vs. RTX noise targets**:
  - For regular CPU (`-rtEngine=0`), verify `SettingsImageSampler::progressive_threshold` in the exported `.vrscene` or override explicitly—do not rely solely on `-rtNoise`, which may leave the exported CPU threshold unchanged.
  - For RTX/GPU, monitor `-rtNoise`, `-rtTimeOut` (minutes), and `-rtSampleLevel`. Always inspect the actual `Noise threshold goal set` and stop reason in the render log.
- **Parameter override limits**: Scalar overrides via `-parameterOverride` work cleanly, whereas full `Transform` matrices on certain light plugins may be rejected; apply transform edits in the isolated `.vrscene` or native `.skp` and re-read.

## Reading Sampling Logs (`read_vray_sampling.py`)

Parse one or more V-Ray Standalone text logs (UTF-8 or UTF-16) into structured JSON:

```powershell
python -B -X utf8 ./scripts/read_vray_sampling.py render.log
```

Inspect per-run `frames` (`number`, `levels` subdivs/passes, `stop_reasons`, `seconds`, `written_images`) and `log_close` (`errors`, `warnings`). An incomplete run lacking `log_close` indicates a crash or early termination; resume from the last verified step rather than overwriting good frames.

## Step-Receipt Recovery Ledger (`step_receipt.py`)

Maintain a deterministic SQLite ledger (`step_receipts.sqlite3`) binding exact input SHA-256 digests (`dcc-step-inputs/1` schema) to output artifacts and PNG frame sequences:

- `begin <receipt_dir> <step> --attempt <id> --inputs <inputs.json>`: Starts an attempt and locks input digests.
- `frame-record <receipt_dir> <step> --attempt <id> --inputs <inputs.json> --frame <n> --artifact <frame.png>`: Verifies PNG format, dimensions, and SHA-256 for individual frames.
- `sequence <receipt_dir> <step> --attempt <id> --inputs <inputs.json>`: Reports `verified`, `pending`, `conflicts`, and `resumable` frames after a crash.
- `finish` / `fail` / `verify` / `show`: Finalizes and audits immutable artifact receipts without re-rendering verified frames.

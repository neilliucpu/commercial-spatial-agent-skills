[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$InputPath,
    [string]$Mode = 'preview',
    [string]$ComparePath,
    [string]$Layout = 'horizontal',
    [string]$Coordinates = 'pixel',
    [string]$X,
    [string]$Y,
    [string]$Width,
    [string]$Height,
    [string]$Label,
    [string]$MaxEdge = '1280',
    [string]$CropMaxEdge = '1024',
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$timer = [System.Diagnostics.Stopwatch]::StartNew()
$warnings = [System.Collections.Generic.List[string]]::new()

function Invoke-ExrDisplayExport($source, $destination) {
    $diagnostics = [System.Collections.Generic.List[string]]::new()
    $ffmpeg = Get-Command ffmpeg.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $oiio = Get-Command oiiotool.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    if ($ffmpeg) {
        $red = 'clip(r(X,Y),0,1e30)'
        $green = 'clip(g(X,Y),0,1e30)'
        $blue = 'clip(b(X,Y),0,1e30)'
        $filter = @(
            'zscale=pin=709:p=709:tin=linear:t=linear'
            'format=gbrpf32le'
            "geq=interpolation=n:r='$red/(1+$red)':g='$green/(1+$green)':b='$blue/(1+$blue)'"
            'zscale=pin=709:p=709:tin=linear:t=iec61966-2-1:rangein=full:range=full'
            'format=gbrp'
            'format=rgb24'
        ) -join ','
        $result = & $ffmpeg.Source -hide_banner -v error -nostdin -y -filter_threads 1 -i $source -vf $filter -frames:v 1 -threads 1 -update 1 $destination 2>&1
        if ($LASTEXITCODE -eq 0 -and [IO.File]::Exists($destination)) { return 'ffmpeg' }
        $diagnostics.Add("ffmpeg: $($result -join ' ')")
    }
    if ($oiio) {
        $result = & $oiio.Source $source --ch R,G,B '--clamp:min=0:max=1e30' --dup --addc 1 --div --colorconvert linear sRGB -d uint8 -o $destination 2>&1
        if ($LASTEXITCODE -eq 0 -and [IO.File]::Exists($destination)) { return 'oiiotool' }
        $diagnostics.Add("oiiotool: $($result -join ' ')")
    }
    if ($diagnostics.Count -eq 0) {
        throw 'Converting EXR to display preview requires local ffmpeg (with zscale and geq) or oiiotool. Alternatively export an sRGB display PNG from the renderer.'
    }
    $info = $diagnostics -join ' | '
    throw "EXR tone mapping failed. Export an sRGB display PNG from the renderer instead. $($info.Substring(0,[Math]::Min(650,$info.Length)))"
}

function Open-ReviewSource([string]$path, [string]$tag) {
    $file = Get-Item -LiteralPath $path
    if ($file -isnot [IO.FileInfo] -or $file.Extension -notin '.png','.jpg','.jpeg','.tif','.tiff','.bmp','.exr') {
        throw 'Input must be a local PNG, JPEG, TIFF, BMP, or EXR file.'
    }
    $temporary = $null
    $opened = $null
    try {
        $displayPath = $file.FullName
        if ($file.Extension -eq '.exr') {
            $temporary = Join-Path ([IO.Path]::GetTempPath()) ("render-review-$([Guid]::NewGuid()).png")
            $backend = Invoke-ExrDisplayExport $file.FullName $temporary
            $warnings.Add("$tag EXR was tone-mapped with $backend using per-channel Reinhard x/(1+x) assuming linear Rec.709 RGB to sRGB. Saturated highlights may shift hue. Use native display exports for grading and raw source for alpha or exact values.")
            $displayPath = $temporary
        }
        $opened = [Drawing.Image]::FromFile($displayPath, $true)
        if ($file.Extension -in '.tif','.tiff' -and
            $opened.FrameDimensionsList -contains [Drawing.Imaging.FrameDimension]::Page.Guid) {
            if ($opened.GetFrameCount([Drawing.Imaging.FrameDimension]::Page) -gt 1) {
                $null = $opened.SelectActiveFrame([Drawing.Imaging.FrameDimension]::Page, 0)
                $warnings.Add("$tag multi-page TIFF used page 0.")
            }
        }
        $sourceWidth = $opened.Width
        $sourceHeight = $opened.Height
        if ($opened.PropertyIdList -contains 0x0112) {
            $bytes = $opened.GetPropertyItem(0x0112).Value
            if ($bytes.Length -ge 2) {
                $direction = [int][BitConverter]::ToUInt16($bytes, 0)
                if ($direction -gt 8) { $direction = 256 * [int]$bytes[0] + [int]$bytes[1] }
                $orientation = @('RotateNoneFlipNone','RotateNoneFlipNone','RotateNoneFlipX',
                    'Rotate180FlipNone','Rotate180FlipX','Rotate90FlipX','Rotate90FlipNone',
                    'Rotate270FlipX','Rotate270FlipNone')
                if ($direction -ge 2 -and $direction -le 8) {
                    $opened.RotateFlip([Drawing.RotateFlipType]$orientation[$direction])
                    $warnings.Add("$tag applied EXIF orientation $direction.")
                }
            }
        }
        return [pscustomobject]@{ file=$file; image=$opened; temporary=$temporary; width=$sourceWidth; height=$sourceHeight }
    } catch {
        if ($opened) { $opened.Dispose() }
        if ($temporary -and [IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
        throw
    }
}

function Get-Number([string]$value, [string]$name) {
    $number = 0.0
    if (-not [double]::TryParse($value, [Globalization.NumberStyles]::Float,
            [Globalization.CultureInfo]::InvariantCulture, [ref]$number) -or
        [double]::IsNaN($number) -or [double]::IsInfinity($number)) {
        throw "$name requires a finite numeric value."
    }
    return $number
}

function Get-ScaledSize($image, [int]$maxWidth, [int]$maxHeight) {
    $ratio = [Math]::Min(1.0, [Math]::Min($maxWidth / $image.Width, $maxHeight / $image.Height))
    return [Drawing.Size]::new(
        [Math]::Max(1, [int][Math]::Round($image.Width * $ratio)),
        [Math]::Max(1, [int][Math]::Round($image.Height * $ratio)))
}

function Limit-Crop([Drawing.Rectangle]$rectangle, [int]$size) {
    $w = [Math]::Min($rectangle.Width, $size)
    $h = [Math]::Min($rectangle.Height, $size)
    return [Drawing.Rectangle]::new(
        $rectangle.X + [int][Math]::Floor(($rectangle.Width - $w) / 2),
        $rectangle.Y + [int][Math]::Floor(($rectangle.Height - $h) / 2), $w, $h)
}

function New-ReviewBitmap([int]$edge, [Drawing.Rectangle]$region) {
    if ($Mode -eq 'crop') {
        $canvas = $region.Size
        $panels = @([Drawing.Rectangle]::new(0,0,$canvas.Width,$canvas.Height))
    } elseif ($Mode -eq 'compare') {
        $gap = [Math]::Min(6, $edge - 2)
        $half = [int][Math]::Floor(($edge - $gap) / 2)
        if ($Layout -eq 'vertical') {
            $a = Get-ScaledSize $sources[0].image $edge $half
            $b = Get-ScaledSize $sources[1].image $edge $half
            $canvas = [Drawing.Size]::new([Math]::Max($a.Width,$b.Width),($a.Height + $b.Height + $gap))
            $panels = @(
                [Drawing.Rectangle]::new([int][Math]::Floor(($canvas.Width-$a.Width)/2),0,$a.Width,$a.Height)
                [Drawing.Rectangle]::new([int][Math]::Floor(($canvas.Width-$b.Width)/2),($a.Height+$gap),$b.Width,$b.Height)
            )
        } else {
            $a = Get-ScaledSize $sources[0].image $half $edge
            $b = Get-ScaledSize $sources[1].image $half $edge
            $canvas = [Drawing.Size]::new(($a.Width + $b.Width + $gap),[Math]::Max($a.Height,$b.Height))
            $panels = @(
                [Drawing.Rectangle]::new(0,[int][Math]::Floor(($canvas.Height-$a.Height)/2),$a.Width,$a.Height)
                [Drawing.Rectangle]::new(($a.Width+$gap),[int][Math]::Floor(($canvas.Height-$b.Height)/2),$b.Width,$b.Height)
            )
        }
    } else {
        $canvas = Get-ScaledSize $sources[0].image $edge $edge
        $panels = @([Drawing.Rectangle]::new(0,0,$canvas.Width,$canvas.Height))
    }

    $bitmap = [Drawing.Bitmap]::new($canvas.Width,$canvas.Height,[Drawing.Imaging.PixelFormat]::Format24bppRgb)
    $graphics = $null
    $attributes = $null
    try {
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        $attributes = [Drawing.Imaging.ImageAttributes]::new()
        $attributes.SetWrapMode([Drawing.Drawing2D.WrapMode]::TileFlipXY)
        $graphics.Clear([Drawing.Color]::FromArgb(128,128,128))
        $graphics.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::Half
        $scaleList = @()
        for ($index = 0; $index -lt $panels.Count; $index++) {
            $frame = $sources[$index].image
            $panel = $panels[$index]
            $bounds = if ($Mode -eq 'crop') { $region } else { [Drawing.Rectangle]::new(0,0,$frame.Width,$frame.Height) }
            $graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
            if ($panel.Size -ne $bounds.Size) {
                $graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            }
            $graphics.DrawImage($frame,$panel,$bounds.X,$bounds.Y,$bounds.Width,$bounds.Height,[Drawing.GraphicsUnit]::Pixel,$attributes)
            $scaleList += [Math]::Round([Math]::Max($panel.Width,$panel.Height)/[Math]::Max($bounds.Width,$bounds.Height),6)
            if ($Mode -eq 'compare') {
                $font = [Drawing.Font]::new([Drawing.FontFamily]::GenericSansSerif,14,[Drawing.FontStyle]::Bold,[Drawing.GraphicsUnit]::Pixel)
                try {
                    $graphics.SetClip($panel)
                    $graphics.FillRectangle([Drawing.Brushes]::Black,($panel.X+5),($panel.Y+5),23,21)
                    $graphics.DrawString(@('A','B')[$index],$font,[Drawing.Brushes]::White,[single]($panel.X+10),[single]($panel.Y+7))
                    $graphics.ResetClip()
                } finally {
                    $font.Dispose()
                }
            }
        }
        return [pscustomobject]@{ bitmap=$bitmap; scale=$scaleList }
    } catch {
        $bitmap.Dispose()
        throw
    } finally {
        if ($attributes) { $attributes.Dispose() }
        if ($graphics) { $graphics.Dispose() }
    }
}

function Encode-ReviewBitmap($review, [int[]]$qualities, [int]$budget) {
    $encoded = $null
    foreach ($quality in $qualities) {
        $stream = [IO.MemoryStream]::new()
        $settings = [Drawing.Imaging.EncoderParameters]::new(1)
        try {
            $settings.Param[0] = [Drawing.Imaging.EncoderParameter]::new([Drawing.Imaging.Encoder]::Quality,[long]$quality)
            $review.bitmap.Save($stream,$jpegCodec,$settings)
            if ($stream.Length -le $budget -or $quality -eq $qualities[-1]) { $encoded = $stream.ToArray() }
            if ($stream.Length -le $budget) { break }
        } finally {
            $stream.Dispose()
            $settings.Dispose()
        }
    }
    return [pscustomobject]@{ bytes=$encoded; quality=$quality; width=$review.bitmap.Width; height=$review.bitmap.Height; scale=$review.scale }
}

function Save-UniqueJpeg($folder, $name, [byte[]]$bytes) {
    $null = [IO.Directory]::CreateDirectory($folder)
    $temp = Join-Path $folder ("render-review-$([Guid]::NewGuid()).tmp")
    try {
        [IO.File]::WriteAllBytes($temp,$bytes)
        for ($sequence=1; ; $sequence++) {
            $suffix = if ($sequence -eq 1) { '' } else { "_$sequence" }
            $path = Join-Path $folder "$name$suffix.jpg"
            try {
                [IO.File]::Move($temp,$path)
                return $path
            } catch [IO.IOException] {
                if (-not ([IO.File]::Exists($path) -or [IO.Directory]::Exists($path))) { throw }
            }
        }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

$sources = @()
try {
    if (-not $InputPath) { throw 'Missing -InputPath.' }
    if ($Mode -notin 'preview','crop','compare') { throw 'Mode must be preview, crop, or compare.' }
    if ($Mode -eq 'compare' -and -not $ComparePath) { throw 'compare mode also requires -ComparePath.' }
    if ($ComparePath -and $Mode -ne 'compare') { throw 'ComparePath is only valid with compare mode.' }
    if ($Layout -notin 'horizontal','vertical') { throw 'Layout must be horizontal or vertical.' }
    if ($Coordinates -notin 'pixel','normalized') { throw 'Coordinates must be pixel or normalized.' }
    $Mode = $Mode.ToLowerInvariant()
    $edge = Get-Number $MaxEdge 'MaxEdge'
    $cropEdge = Get-Number $CropMaxEdge 'CropMaxEdge'
    $minEdge = if ($Mode -eq 'compare') { 32 } else { 1 }
    if ($edge -lt $minEdge -or $edge -gt 1280 -or $edge -ne [Math]::Truncate($edge)) { throw "MaxEdge must be an integer between $minEdge and 1280." }
    if ($cropEdge -lt 1 -or $cropEdge -gt 1024 -or $cropEdge -ne [Math]::Truncate($cropEdge)) { throw 'CropMaxEdge must be an integer between 1 and 1024.' }
    if ($Label -and $Label -notmatch '^[\p{L}\p{N}][\p{L}\p{N}_-]{0,63}$') { throw 'Label must be 1-64 alphanumeric, underscore, or hyphen characters starting with a letter or digit.' }
    Add-Type -AssemblyName System.Drawing
    $jpegCodec = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg' | Select-Object -First 1
    $sources += Open-ReviewSource $InputPath 'A'
    if ($Mode -eq 'compare') {
        $sources += Open-ReviewSource $ComparePath 'B'
        $leftIsExr = $sources[0].file.Extension -ieq '.exr'
        $rightIsExr = $sources[1].file.Extension -ieq '.exr'
        if ($leftIsExr -ne $rightIsExr) {
            $warnings.Add('Inputs A and B use different display transforms. Use matched display chains when comparing tone or color.')
        }
    }
    $first = $sources[0]
    $region = [Drawing.Rectangle]::new(0,0,$first.image.Width,$first.image.Height)
    $stem = [IO.Path]::GetFileNameWithoutExtension($first.file.Name)
    $stem = $stem.Substring(0,[Math]::Min(78,$stem.Length))
    $qualityFloorHit = $false
    $budget = 150000
    if ($Mode -eq 'crop') {
        $left = Get-Number $X 'X'
        $top = Get-Number $Y 'Y'
        $w = Get-Number $Width 'Width'
        $h = Get-Number $Height 'Height'
        $right = $left + $w
        $bottom = $top + $h
        if ($left -lt 0 -or $top -lt 0 -or $w -le 0 -or $h -le 0) { throw 'Crop X and Y must be non-negative and Width and Height must be positive.' }
        if ($Coordinates -eq 'normalized') {
            if ($right -gt (1 + 1e-12) -or $bottom -gt (1 + 1e-12)) { throw 'Normalized crop exceeds image bounds; X, Y, Width, and Height must fall within [0, 1].' }
            $right = [Math]::Round([Math]::Min(1.0,$right)*$region.Width,[MidpointRounding]::AwayFromZero)
            $bottom = [Math]::Round([Math]::Min(1.0,$bottom)*$region.Height,[MidpointRounding]::AwayFromZero)
            $left = [Math]::Round($left*$region.Width,[MidpointRounding]::AwayFromZero)
            $top = [Math]::Round($top*$region.Height,[MidpointRounding]::AwayFromZero)
        } else {
            foreach ($number in $left,$top,$w,$h) {
                if ($number -ne [Math]::Truncate($number)) { throw 'Pixel crop coordinates and dimensions must be integers.' }
            }
        }
        if ($right -gt $region.Width -or $bottom -gt $region.Height -or $right -le $left -or $bottom -le $top) { throw 'Crop rectangle must stay within the source image and cover at least 1x1 pixel.' }
        $region = Limit-Crop ([Drawing.Rectangle]::FromLTRB([int]$left,[int]$top,[int]$right,[int]$bottom)) $cropEdge
        if ($region.Width -lt ($right-$left) -or $region.Height -lt ($bottom-$top)) { $warnings.Add('Requested crop exceeded CropMaxEdge; centered and clamped to maintain 1:1 native pixels.') }
        $budget = 250000
        $review = New-ReviewBitmap $edge $region
        try { $encoded = Encode-ReviewBitmap $review @(92) $budget } finally { $review.bitmap.Dispose() }
        if ($encoded.bytes.Length -gt $budget) {
            $smaller = Limit-Crop $region 768
            if ($smaller -ne $region) { $warnings.Add('Initial crop exceeded 250 KB; centered and reduced crop edge to 768 px.') }
            $region = $smaller
            $review = New-ReviewBitmap $edge $region
            try { $encoded = Encode-ReviewBitmap $review @(92,89,85) $budget } finally { $review.bitmap.Dispose() }
            $qualityFloorHit = $encoded.quality -eq 85
            while ($encoded.bytes.Length -gt $budget) {
                $currentEdge = [Math]::Max($region.Width,$region.Height)
                $ratio = 0.95 * [Math]::Sqrt($budget / $encoded.bytes.Length)
                $nextEdge = [Math]::Max(1,[int][Math]::Floor($currentEdge*$ratio))
                if ($nextEdge -ge $currentEdge) { break }
                $region = Limit-Crop $region $nextEdge
                $warnings.Add("Crop reached quality floor and was centered down to $nextEdge px long edge to preserve 1:1 pixels.")
                $review = New-ReviewBitmap $edge $region
                try { $encoded = Encode-ReviewBitmap $review @(92,89,85) $budget } finally { $review.bitmap.Dispose() }
            }
        }
        if (-not $Label) { $Label = "x$($region.X)_y$($region.Y)_w$($region.Width)_h$($region.Height)" }
        $name = "${stem}_crop_$Label"
        $cropRect = [ordered]@{x=$region.X; y=$region.Y; width=$region.Width; height=$region.Height}
    } else {
        $review = New-ReviewBitmap $edge $region
        try { $encoded = Encode-ReviewBitmap $review @(84,80,76,72,70) $budget } finally { $review.bitmap.Dispose() }
        $qualityFloorHit = $encoded.quality -eq 70
        if ($encoded.bytes.Length -gt $budget -and [Math]::Max($encoded.width,$encoded.height) -gt 1024) {
            $warnings.Add('Reached JPEG quality floor above 150 KB; re-encoded at 1024 px long edge.')
            $review = New-ReviewBitmap 1024 $region
            try { $encoded = Encode-ReviewBitmap $review @(84,80,76,72,70) $budget } finally { $review.bitmap.Dispose() }
        }
        $name = "${stem}_review"
        if ($Mode -eq 'compare') {
            $second = [IO.Path]::GetFileNameWithoutExtension($sources[1].file.Name)
            $name = "${stem}_vs_$($second.Substring(0,[Math]::Min(78,$second.Length)))_compare"
        }
        $cropRect = $null
    }
    $over = $encoded.bytes.Length -gt $budget
    if ($over) { $warnings.Add("Retained output at quality floor; target budget is $([int]($budget/1000)) KB. Reduce MaxEdge or crop size if smaller files are required.") }
    $folder = if ($OutputDirectory) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory) } else { Join-Path $first.file.DirectoryName 'ai_review' }
    $saved = Save-UniqueJpeg $folder $name $encoded.bytes
    $timer.Stop()
    $isPair = $Mode -eq 'compare'
    [ordered]@{
        ok=$true
        mode=$Mode
        delivery_image=$(if($isPair){ ,@($sources.file.FullName) }else{ $first.file.FullName })
        ai_review_image=$saved
        src_width=$(if($isPair){ ,@($sources.width) }else{ $first.width })
        src_height=$(if($isPair){ ,@($sources.height) }else{ $first.height })
        src_size_kb=$(if($isPair){ ,@($sources | ForEach-Object {[Math]::Round($_.file.Length/1000,3)}) }else{ [Math]::Round($first.file.Length/1000,3) })
        out_width=$encoded.width
        out_height=$encoded.height
        out_size_kb=[Math]::Round($encoded.bytes.Length/1000,3)
        quality_used=$encoded.quality
        scale=$(if($isPair){ ,@($encoded.scale) }else{ $encoded.scale[0] })
        crop_rect=$cropRect
        elapsed_ms=[Math]::Round($timer.Elapsed.TotalMilliseconds,1)
        warnings=@($warnings.ToArray())
        quality_floor_hit=$qualityFloorHit
        size_over_budget=$over
    } | ConvertTo-Json -Depth 5 -Compress
} catch {
    [ordered]@{ok=$false; error=$_.Exception.Message} | ConvertTo-Json -Depth 3 -Compress
    exit 1
} finally {
    foreach ($source in $sources) {
        $source.image.Dispose()
        if ($source.temporary -and [IO.File]::Exists($source.temporary)) { [IO.File]::Delete($source.temporary) }
    }
}
exit 0

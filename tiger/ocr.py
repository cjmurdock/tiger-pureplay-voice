"""Read the words in a screenshot on the clipboard with Windows' built-in OCR
(Windows.Media.Ocr: no download, no graphics card). Used to add Pureplay release notes
from the launcher's Release Notes tab, which doesn't allow copying text."""
import os
import subprocess
import sys
import tempfile

PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$img = [System.Windows.Forms.Clipboard]::GetImage()
if (-not $img) { Write-Output 'TIGER-NO-IMAGE'; exit 0 }
# Small text reads better when the picture is bigger.
$scale = [Math]::Min(3.0, [Math]::Max(1.0, 2400.0 / $img.Width))
$w = [int]($img.Width * $scale); $h = [int]($img.Height * $scale)
$big = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($big)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($img, 0, 0, $w, $h); $g.Dispose()
$path = Join-Path $env:TEMP 'tiger_ocr.png'
$big.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $null = $t.Wait(-1); $t.Result }
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $eng) { Write-Output 'TIGER-NO-OCR'; exit 0 }
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$stream.Dispose()
Remove-Item $path -ErrorAction SilentlyContinue
foreach ($line in $res.Lines) { Write-Output $line.Text }
"""


class OcrError(Exception):
    pass


def clean_lines(lines):
    """OCR lines -> release-notes text: bullets the OCR misreads become "- "."""
    out = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        for b in ("\u2022 ", "\u00b7 ", "* ", "o ", "e ", "0 "):
            if s.startswith(b) and len(s) > 4 and s[2:3].isupper():
                s = "- " + s[2:]
                break
        if s[:1] in "\u2022\u00b7" and len(s) > 2:
            s = "- " + s[1:].strip()
        out.append(s)
    return "\n".join(out)


def clipboard_text(timeout=60):
    """The text in the screenshot on the clipboard. Raises OcrError with a message for
    the person if there's no picture, OCR isn't available, or PowerShell fails."""
    if sys.platform != "win32":
        raise OcrError("Reading screenshots needs Windows.")
    fd, script = tempfile.mkstemp(suffix=".ps1", prefix="tiger_ocr_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(PS_SCRIPT)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                            "-File", script], capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OcrError(f"Couldn't read the screenshot ({e}).")
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    out = r.stdout.decode("utf-8", "replace").strip()
    if "TIGER-NO-IMAGE" in out:
        raise OcrError("There's no picture on the clipboard. Press Windows+Shift+S, drag over the "
                       "release notes, then click this again.")
    if "TIGER-NO-OCR" in out:
        raise OcrError("Windows text recognition isn't installed for your language.")
    if r.returncode != 0 or not out:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrError("Couldn't read any words in the screenshot."
                       + (f" ({err[-1][:120]})" if err else ""))
    return clean_lines(out.splitlines())

"""Create the Windows shortcut for an installed copy."""

from __future__ import annotations

import base64
import os
from pathlib import Path
import subprocess
import sys


_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$target = $env:ENGLISH_PICK_SHORTCUT_TARGET
$directory = $env:ENGLISH_PICK_SHORTCUT_DIRECTORY
if (-not $directory) {
    $directory = [Environment]::GetFolderPath('DesktopDirectory')
}
if (-not [IO.Directory]::Exists($directory)) {
    throw 'The Windows Desktop folder is unavailable.'
}

$working = [IO.Path]::GetDirectoryName($target)
$description = '英语拾词 · 打开阅读器'
$shell = New-Object -ComObject WScript.Shell
for ($index = 1; $index -le 99; $index++) {
    $name = if ($index -eq 1) { '英语拾词.lnk' } else { "英语拾词 ($index).lnk" }
    $path = [IO.Path]::Combine($directory, $name)
    $replaceExisting = $false
    if ([IO.File]::Exists($path)) {
        try { $existing = $shell.CreateShortcut($path) } catch { continue }
        if ($existing.TargetPath -eq $target -and $existing.WorkingDirectory -eq $working -and -not $existing.Arguments) {
            Write-Output $path
            exit 0
        }
        if ($existing.Description -ne $description) { continue }
        $replaceExisting = $true
    } elseif ([IO.Directory]::Exists($path)) {
        continue
    }

    $staging = [IO.Path]::Combine($directory, '.english-pick-' + [Guid]::NewGuid().ToString('N') + '.lnk')
    try {
        $shortcut = $shell.CreateShortcut($staging)
        $shortcut.TargetPath = $target
        $shortcut.WorkingDirectory = $working
        $shortcut.Description = $description
        $shortcut.Save()
        if ($replaceExisting) {
            [IO.File]::Replace($staging, $path, [NullString]::Value)
        } else {
            [IO.File]::Move($staging, $path)
        }
        Write-Output $path
        exit 0
    } catch [IO.IOException] {
        if ($replaceExisting -or -not [IO.File]::Exists($path)) { throw }
        # Another process may have won this name since it was first checked.
        $index--
    } finally {
        if ([IO.File]::Exists($staging)) { [IO.File]::Delete($staging) }
    }
}
throw 'No shortcut name is available on the Desktop.'
"""


def ensure_desktop_shortcut(executable: Path, *, desktop: Path | None = None) -> Path:
    """Return the working .lnk path, using the current user's Desktop by default."""
    if sys.platform != "win32":
        raise OSError("桌面快捷方式仅支持 Windows。")
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file():
        raise OSError("快捷方式需要指向程序文件。")
    env = os.environ.copy()
    env["ENGLISH_PICK_SHORTCUT_TARGET"] = str(executable)
    env["ENGLISH_PICK_SHORTCUT_DIRECTORY"] = "" if desktop is None else str(Path(desktop).resolve(strict=True))
    windows_directory = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = windows_directory / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            env=env, capture_output=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=15,
        )
    except subprocess.TimeoutExpired as error:
        raise OSError("创建桌面快捷方式超时。") from error
    link = result.stdout.strip()
    if result.returncode or not link or not Path(link).is_file():
        raise OSError("无法创建桌面快捷方式。")
    return Path(link)

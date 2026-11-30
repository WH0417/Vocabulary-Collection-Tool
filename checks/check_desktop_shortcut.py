"""Verify Windows shortcuts in temporary folders without touching the Desktop."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_shortcut import ensure_desktop_shortcut


def read_link(link: Path) -> dict:
    script = r"""
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($env:ENGLISH_PICK_TEST_SHORTCUT)
    $shortcut | Select-Object TargetPath, WorkingDirectory, Arguments | ConvertTo-Json -Compress
    """
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=dict(os.environ, ENGLISH_PICK_TEST_SHORTCUT=str(link)),
        capture_output=True, encoding="utf-8", check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return json.loads(result.stdout)


def check_shortcut() -> None:
    with TemporaryDirectory(prefix="english-pick-shortcut-") as folder:
        root = Path(folder).resolve()
        desktop = root / "模拟的桌面"
        desktop.mkdir()
        occupied = desktop / "英语拾词.lnk"
        occupied.write_bytes(b"Existing unrelated file")

        previous = root / "旧路径" / "英语拾词.exe"
        moved = root / "新的安装目录" / "英语拾词.exe"
        for executable in (previous, moved):
            executable.parent.mkdir()
            executable.touch()

        link = ensure_desktop_shortcut(previous, desktop=desktop)
        assert link == desktop / "英语拾词 (2).lnk"
        assert read_link(link) == {
            "TargetPath": str(previous), "WorkingDirectory": str(previous.parent), "Arguments": "",
        }
        stamp = link.stat().st_mtime_ns
        assert ensure_desktop_shortcut(previous, desktop=desktop) == link
        assert link.stat().st_mtime_ns == stamp

        assert ensure_desktop_shortcut(moved, desktop=desktop) == link
        assert read_link(link) == {
            "TargetPath": str(moved), "WorkingDirectory": str(moved.parent), "Arguments": "",
        }
        assert occupied.read_bytes() == b"Existing unrelated file"
        assert set(desktop.iterdir()) == {occupied, link}

        empty_desktop = root / "并发启动测试"
        empty_desktop.mkdir()
        with ThreadPoolExecutor(max_workers=4) as pool:
            links = set(pool.map(lambda _: ensure_desktop_shortcut(moved, desktop=empty_desktop), range(4)))
        assert links == set(empty_desktop.iterdir()) == {empty_desktop / "英语拾词.lnk"}


if __name__ == "__main__":
    if sys.platform == "win32":
        check_shortcut()
        print("PASS: Desktop shortcut creation, Unicode paths, idempotence, replacement, and collision safety.")

"""Launch the bundled WebView2 translation view with a private input pipe."""

from pathlib import Path
import os
import subprocess
import sys
from threading import Thread


def open_youdao_popup(text: str, profile: Path, *, parent_hwnd: int) -> subprocess.Popen:
    if sys.platform != "win32":
        raise OSError("有道嵌入翻译需要 Windows。")
    root = Path(__file__).resolve().parent
    folder = root / "web_translation" if getattr(sys, "frozen", False) else root / "build" / "youdao-window"
    helper = folder / "YoudaoWindow.exe"
    if not helper.is_file():
        raise OSError("找不到有道翻译组件。请运行打包版，或先运行 build.ps1。")

    payload = text.encode("utf-8")
    process = subprocess.Popen(
        [str(helper), str(profile), str(os.getpid()), str(parent_hwnd)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=folder,
    )

    def send_text():
        try:
            with process.stdin as pipe:
                pipe.write(payload)
        except OSError:
            # The window may be closed before it finishes reading the request.
            pass

    Thread(target=send_text, daemon=True).start()
    return process

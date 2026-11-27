"""Connect to the on-device Ollama service without opening a console."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Lock
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


class LocalModel:
    def __init__(self):
        self.process = None
        self.lock = Lock()
        self.closed = False
        self.opener = build_opener(ProxyHandler({}))

    def _models(self):
        try:
            with self.opener.open("http://127.0.0.1:11434/api/tags", timeout=1) as response:
                return {entry["name"] for entry in json.load(response)["models"]}
        except (OSError, URLError, ValueError, KeyError, TypeError):
            return None

    def ensure(self, model):
        if not model.strip() or model.endswith(":cloud") or model.endswith("-cloud"):
            raise RuntimeError("请在设置中选择已安装的本地 Ollama 模型。")
        with self.lock:
            if self.closed:
                raise RuntimeError("应用已关闭。")
            models = self._models()
            if models is None:
                exe = shutil.which("ollama")
                if not exe:
                    candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
                    if candidate.is_file():
                        exe = str(candidate)
                if not exe:
                    raise RuntimeError("尚未安装 Ollama。安装后请添加本地模型，再重试翻译。")
                if self.process is None or self.process.poll() is not None:
                    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1")
                    self.process = subprocess.Popen(
                        [exe, "serve"], env=env,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if self.closed:
                        self.process.terminate()
                        raise RuntimeError("应用已关闭。")
                for _ in range(25):
                    models = self._models()
                    if models is not None or self.closed:
                        break
                    if self.process.poll() is not None:
                        break
                    time.sleep(0.2)
            if models is None:
                raise RuntimeError("连接本机 Ollama 失败。请打开 Ollama 后重试。")
            actual = model if ":" in model else f"{model}:latest"
            if actual not in models:
                raise RuntimeError(f"本机未安装 {actual}。请在设置中填写已安装的模型名。")
            return actual

    def close(self):
        self.closed = True
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()

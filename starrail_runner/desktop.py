"""桌面外壳辅助：pythonnet 中文路径镜像、pywebview 无边框窗口与原生目录选择。"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import APP_ID, WINDOW_TITLE, hub

BG_COLOR = "#080b14"  # CONTRACT.md v2.3 §8.1 统一初始底色


def mirror_pythonnet_runtime() -> None:
    """将 pythonnet/runtime 镜像至纯 ASCII 路径 %LOCALAPPDATA%\\StarRailHub\\pythonnet_rt（§7.1）。"""
    if os.name != "nt":
        return
    try:
        import pythonnet  # type: ignore

        src = Path(pythonnet.__file__).resolve().parent / "runtime"
        if not src.is_dir():
            return
        dst = hub.bootstrap_dir() / "pythonnet_rt"
        if not dst.is_dir() or not any(dst.iterdir()):
            dst.mkdir(parents=True, exist_ok=True)
            for item in src.iterdir():
                target = dst / item.name
                if item.is_dir():
                    shutil.copytree(item, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, target)
        os.environ.setdefault("PYTHONNET_RUNTIME_DIR", str(dst))
    except Exception:
        pass


def pick_directory_native(title: str = "选择文件夹", initial_dir: str = "") -> str:
    """跨模式原生文件夹选择器：使用 UTF-16LE EncodedCommand + UTF-8 输出，彻底避免中文路径乱码。"""
    if os.name == "nt":
        import base64

        safe_title = title.replace("'", "''")
        safe_init = initial_dir.replace("'", "''")
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$d.Description = '{safe_title}'; "
            "$d.UseDescriptionForTitle = $true; "
            f"if ('{safe_init}' -and (Test-Path -LiteralPath '{safe_init}')) {{ $d.SelectedPath = '{safe_init}' }}; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.SelectedPath) }"
        )
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-EncodedCommand", encoded],
                capture_output=True,
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw = res.stdout or b""
            try:
                return raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                return raw.decode("mbcs", errors="replace").strip()
        except Exception:
            return ""
    return ""


class WindowApi:
    """仅用于独立无边框窗口的最小化/最大化/关闭控制；前端内嵌态完全不依赖此对象。"""

    def __init__(self) -> None:
        self._window: Any = None
        self._maximized = False

    def bind(self, window: Any) -> None:
        self._window = window

    def minimize(self) -> None:
        if self._window:
            self._window.minimize()

    def toggle_maximize(self) -> bool:
        if not self._window:
            return False
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def close(self) -> None:
        if self._window:
            self._window.destroy()


def launch_window(url: str) -> None:
    """启动无边框暗色 pywebview 独立窗口（§7.1 & §8.3）。"""
    mirror_pythonnet_runtime()
    import webview  # type: ignore

    api = WindowApi()
    storage = hub.cache_dir(APP_ID) / "webview2"
    storage.mkdir(parents=True, exist_ok=True)

    window = webview.create_window(
        WINDOW_TITLE,
        url=url,
        width=1160,
        height=760,
        min_size=(860, 600),
        frameless=True,
        easy_drag=False,
        background_color=BG_COLOR,
        js_api=api,
    )
    api.bind(window)
    webview.start(
        gui="edgechromium",
        private_mode=False,
        storage_path=str(storage),
    )

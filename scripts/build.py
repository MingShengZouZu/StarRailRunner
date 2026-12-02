#!/usr/bin/env python3
"""StarRailRunner 打包脚本（严格遵循 CONTRACT.md v2.3.3 §7.1 与根目录布局规范）。

产物布局：
- 项目根目录直接落盘：StarRailRunner.exe + StarRailRunner.exe.config + _internal/
- release/ 目录产出双包与校验：
  1. release/StarRailRunner-<ver>-release.zip + .sha256（--onedir + --uac-admin）
  2. release/StarRailRunner-<ver>-app-patch.zip + .sha256（轻量增量程序本体补丁包）
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from starrail_runner import APP_NAME, __version__  # noqa: E402


def write_sha256(archive: Path) -> Path:
    h = hashlib.sha256()
    with open(archive, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    digest_file = archive.with_name(archive.name + ".sha256")
    digest_file.write_text(f"{h.hexdigest()}  {archive.name}\n", encoding="utf-8", newline="\n")
    return digest_file


def zip_dir(src_dir: Path, dst_zip: Path) -> None:
    with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src_dir).as_posix())


def build_patch_zip(dst_zip: Path) -> None:
    include_files = [
        "module.json",
        "StarRailRunner.exe.config",
        "LICENSE",
        "scripts/runner_app.py",
    ]
    include_dirs = ["starrail_runner", "web"]
    with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in include_files:
            fp = ROOT / rel
            if fp.is_file():
                zf.write(fp, rel)
        for dname in include_dirs:
            d = ROOT / dname
            for p in sorted(d.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith(".pyc"):
                    zf.write(p, p.relative_to(ROOT).as_posix())


def main() -> int:
    build_dir = ROOT / "build"
    stage_dir = build_dir / "stage"
    release_dir = ROOT / "release"
    shutil.rmtree(build_dir, ignore_errors=True)
    release_dir.mkdir(parents=True, exist_ok=True)

    icon_file = ROOT / "web" / "assets" / "app.ico"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onedir",
        "--windowed",
        "--uac-admin",
        "--name", APP_NAME,
        "--specpath", str(build_dir),
        "--distpath", str(stage_dir),
        "--add-data", f"{ROOT / 'web'};web",
        "--add-data", f"{ROOT / 'module.json'};.",
    ]
    if icon_file.is_file():
        cmd += ["--icon", str(icon_file)]
    cmd.append(str(ROOT / "scripts" / "runner_app.py"))

    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    out_app_dir = stage_dir / APP_NAME
    # 组装完整发行目录（根目录直放主程序 EXE + config + module.json + web/assets/app.svg）
    shutil.copy2(ROOT / "StarRailRunner.exe.config", out_app_dir / f"{APP_NAME}.exe.config")
    shutil.copy2(ROOT / "module.json", out_app_dir / "module.json")
    (out_app_dir / "web" / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "web" / "assets" / "app.svg", out_app_dir / "web" / "assets" / "app.svg")

    release_zip = release_dir / f"{APP_NAME}-{__version__}-release.zip"
    zip_dir(out_app_dir, release_zip)
    write_sha256(release_zip)

    patch_zip = release_dir / f"{APP_NAME}-{__version__}-app-patch.zip"
    build_patch_zip(patch_zip)
    write_sha256(patch_zip)

    # 将主程序 EXE 与 _internal 直接同步到项目根目录
    root_exe = ROOT / f"{APP_NAME}.exe"
    root_internal = ROOT / "_internal"
    if root_exe.exists():
        root_exe.unlink()
    if root_internal.exists():
        shutil.rmtree(root_internal)
    shutil.copy2(out_app_dir / f"{APP_NAME}.exe", root_exe)
    shutil.copytree(out_app_dir / "_internal", root_internal)

    # 清理构建中间目录，保持仓库根目录整洁
    shutil.rmtree(build_dir, ignore_errors=True)
    shutil.rmtree(ROOT / "dist", ignore_errors=True)

    print("Installed root executable:", root_exe)
    print("Built release assets in:", release_dir)
    for f in sorted(release_dir.iterdir()):
        print(f" - {f.name} ({f.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

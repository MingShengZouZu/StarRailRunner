#!/usr/bin/env python3
"""StarRailRunner 打包脚本（严格遵循 CONTRACT.md v2.5 §7.1 / §7.3）。

产物布局：
- dist/ 目录统一产出双包与校验（全生态统一输出目录）：
  1. dist/StarRailRunner-<ver>-release.zip + .sha256（--onedir + --uac-admin）
  2. dist/StarRailRunner-<ver>-app-patch.zip + .sha256（轻量增量程序本体补丁包，< 1 MB）
- 本地调试运行时同步更新根目录 StarRailRunner.exe + StarRailRunner.exe.config + _internal/（均已被 .gitignore 忽略）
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

EXE_CONFIG_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    "<configuration>\n"
    "  <runtime>\n"
    '    <loadFromRemoteSources enabled="true"/>\n'
    "  </runtime>\n"
    "</configuration>\n"
)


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
    dist_dir = ROOT / "dist"
    shutil.rmtree(build_dir, ignore_errors=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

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
    # 组装完整发行目录（根目录直放主程序 EXE + exe.config + module.json + web/assets/app.svg）
    exe_cfg_path = out_app_dir / f"{APP_NAME}.exe.config"
    exe_cfg_path.write_text(EXE_CONFIG_XML, encoding="utf-8", newline="\n")
    shutil.copy2(ROOT / "module.json", out_app_dir / "module.json")
    (out_app_dir / "web" / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "web" / "assets" / "app.svg", out_app_dir / "web" / "assets" / "app.svg")

    release_zip = dist_dir / f"{APP_NAME}-{__version__}-release.zip"
    zip_dir(out_app_dir, release_zip)
    write_sha256(release_zip)

    patch_zip = dist_dir / f"{APP_NAME}-{__version__}-app-patch.zip"
    build_patch_zip(patch_zip)
    write_sha256(patch_zip)

    # 同步本地根目录运行产物（均在 .gitignore 内，不入 Git）
    root_exe = ROOT / f"{APP_NAME}.exe"
    root_cfg = ROOT / f"{APP_NAME}.exe.config"
    root_internal = ROOT / "_internal"
    if root_exe.exists():
        root_exe.unlink()
    if root_internal.exists():
        shutil.rmtree(root_internal)
    shutil.copy2(out_app_dir / f"{APP_NAME}.exe", root_exe)
    root_cfg.write_text(EXE_CONFIG_XML, encoding="utf-8", newline="\n")
    shutil.copytree(out_app_dir / "_internal", root_internal)

    # 清理构建中间目录，保持仓库根目录整洁
    shutil.rmtree(build_dir, ignore_errors=True)

    print("Installed local executable:", root_exe)
    print("Built dist assets in:", dist_dir)
    for f in sorted(dist_dir.iterdir()):
        if f.is_file():
            print(f"  - {f.name} ({f.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

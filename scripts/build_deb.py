#!/usr/bin/env python3
"""Paron için Pardus 25 / Debian 13 `.deb` paketi derleme betiği."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEB_REVISION = "1"
BIN_LAUNCHER = (
    "#!/usr/bin/python3\n"
    "import sys\n"
    "from paron.__main__ import main\n"
    "sys.exit(main())\n"
)
CONFFILES = (
    "/etc/modprobe.d/paron-v4l2loopback.conf",
    "/etc/modules-load.d/paron-v4l2loopback.conf",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify_svg_sync(repo_root: Path) -> None:
    src_svg = repo_root / "assets" / "paron-logo.svg"
    hicolor_svg = repo_root / "data" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg"
    if not src_svg.is_file() or not hicolor_svg.is_file():
        raise FileNotFoundError("Logo SVG kaynak dosyalarından biri eksik.")
    if _sha256(src_svg) != _sha256(hicolor_svg):
        raise ValueError(
            "assets/paron-logo.svg ve data/icons/hicolor/scalable/apps/org.paron.App.svg bayt düzeyinde aynı değil."
        )


def _read_project_meta(repo_root: Path) -> tuple[str, str]:
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    return str(project["name"]), str(project["version"])


def _parse_debian_control(control_path: Path) -> tuple[dict[str, str], dict[str, str]]:
    text = control_path.read_text(encoding="utf-8").strip()
    stanzas = text.split("\n\n")
    if len(stanzas) < 2:
        raise ValueError("debian/control içinde Source ve Package stanzaları bekleniyor.")

    def _parse_stanza(raw: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        current_key: str | None = None
        for line in raw.splitlines():
            if line.startswith((" ", "\t")) and current_key is not None:
                fields[current_key] = f"{fields[current_key]}\n{line}"
            elif ":" in line:
                key, value = line.split(":", 1)
                current_key = key.strip()
                fields[current_key] = value.strip()
        return fields

    return _parse_stanza(stanzas[0]), _parse_stanza(stanzas[1])


def _copy_file(src: Path, dst: Path, mode: int = 0o644) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"Gerekli paket dosyası bulunamadı: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    dst.chmod(mode)


def _copy_python_package(src_pkg: Path, dst_pkg: Path) -> None:
    for item in sorted(src_pkg.rglob("*")):
        rel = item.relative_to(src_pkg)
        if "__pycache__" in rel.parts or item.suffix in {".pyc", ".pyo", ".md"}:
            continue
        target = dst_pkg / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            target.chmod(0o755)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            target.chmod(0o644)


def _write_text(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)


def _populate_stage(repo_root: Path, stage: Path, pkg_name: str, version: str) -> None:
    _copy_python_package(
        repo_root / "src" / "paron",
        stage / "usr" / "lib" / "python3" / "dist-packages" / "paron",
    )
    _write_text(stage / "usr" / "bin" / "paron", BIN_LAUNCHER, mode=0o755)

    static_files: tuple[tuple[Path, Path], ...] = (
        (repo_root / "assets" / "paron-logo.svg", stage / "usr" / "share" / "paron" / "assets" / "paron-logo.svg"),
        (repo_root / "assets" / "paron-tray.svg", stage / "usr" / "share" / "paron" / "assets" / "paron-tray.svg"),
        (
            repo_root / "data" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg",
            stage / "usr" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "org.paron.App.svg",
        ),
        (
            repo_root / "data" / "org.paron.App.desktop",
            stage / "usr" / "share" / "applications" / "org.paron.App.desktop",
        ),
        (
            repo_root / "data" / "org.paron.App.metainfo.xml",
            stage / "usr" / "share" / "metainfo" / "org.paron.App.metainfo.xml",
        ),
        (
            repo_root / "data" / "scrcpy-server",
            stage / "usr" / "share" / "paron" / "scrcpy-server",
        ),
        (
            repo_root / "data" / "locale" / "en" / "LC_MESSAGES" / "paron.mo",
            stage / "usr" / "share" / "locale" / "en" / "LC_MESSAGES" / "paron.mo",
        ),
        (repo_root / "debian" / "copyright", stage / "usr" / "share" / "doc" / pkg_name / "copyright"),
        (
            repo_root / "debian" / "etc" / "modprobe.d" / "paron-v4l2loopback.conf",
            stage / "etc" / "modprobe.d" / "paron-v4l2loopback.conf",
        ),
        (
            repo_root / "debian" / "etc" / "modules-load.d" / "paron-v4l2loopback.conf",
            stage / "etc" / "modules-load.d" / "paron-v4l2loopback.conf",
        ),
    )
    for src, dst in static_files:
        _copy_file(src, dst, mode=0o644)

    for path in stage.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        elif path.suffix.lower() == ".md":
            raise RuntimeError(f"Pakette yasaklı .md dosyası tespit edildi: {path}")

    installed_bytes = sum(
        p.stat().st_size for p in stage.rglob("*") if p.is_file() and "DEBIAN" not in p.relative_to(stage).parts
    )
    installed_kb = max(1, (installed_bytes + 1023) // 1024)

    src_fields, bin_fields = _parse_debian_control(repo_root / "debian" / "control")
    control_content = (
        f"Package: {bin_fields['Package']}\n"
        f"Version: {version}-{DEB_REVISION}\n"
        f"Section: {src_fields['Section']}\n"
        f"Priority: {src_fields['Priority']}\n"
        f"Architecture: {bin_fields['Architecture']}\n"
        f"Maintainer: {src_fields['Maintainer']}\n"
        f"Installed-Size: {installed_kb}\n"
        f"Depends: {bin_fields['Depends']}\n"
        f"Recommends: {bin_fields['Recommends']}\n"
        f"Description: {bin_fields['Description']}\n"
    )

    debian_dir = stage / "DEBIAN"
    debian_dir.mkdir(parents=True, exist_ok=True)
    debian_dir.chmod(0o755)
    _write_text(debian_dir / "control", control_content, mode=0o644)
    _write_text(debian_dir / "conffiles", "\n".join(CONFFILES) + "\n", mode=0o644)

    postinst_lines = [
        line
        for line in (repo_root / "debian" / "postinst").read_text(encoding="utf-8").splitlines()
        if line.strip() != "#DEBHELPER#"
    ]
    _write_text(debian_dir / "postinst", "\n".join(postinst_lines).rstrip() + "\n", mode=0o755)


def build_deb(output_dir: Path | None = None, repo_root: Path = REPO_ROOT) -> Path:
    """`dist/paron_<version>-1_all.deb` paketini üretir ve yolunu döndürür."""
    _verify_svg_sync(repo_root)
    pkg_name, version = _read_project_meta(repo_root)
    _, bin_fields = _parse_debian_control(repo_root / "debian" / "control")
    arch = bin_fields["Architecture"]

    target_dir = (output_dir or (repo_root / "dist")).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    deb_path = target_dir / f"{pkg_name}_{version}-{DEB_REVISION}_{arch}.deb"

    with tempfile.TemporaryDirectory(prefix="paron-deb-") as tmp:
        stage = Path(tmp) / f"{pkg_name}_{version}-{DEB_REVISION}_{arch}"
        stage.mkdir(parents=True, exist_ok=True)
        stage.chmod(0o755)
        _populate_stage(repo_root, stage, pkg_name, version)
        subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", str(stage), str(deb_path)],
            check=True,
        )

    return deb_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paron Debian (.deb) paketi derleme aracı.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Üretilen .deb paketinin yazılacağı dizin (varsayılan: dist/).",
    )
    args = parser.parse_args(argv)
    deb_path = build_deb(output_dir=args.output_dir)
    print(f"Paket oluşturuldu: {deb_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

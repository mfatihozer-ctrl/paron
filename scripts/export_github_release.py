#!/usr/bin/env python3
"""Paron projesi için temiz public GitHub export ve sızıntı denetimi betiği.

Yerel geliştirme sırasında kullanılan dahili dokümantasyonların (`GEMINI.md`,
`implements.md`, `status.md`, `denetimrapor.md`, `docs/*`) ve `.agents/`
dizinlerinin GitHub deposuna veya Git geçmişine sızmamasını sıkı beyaz liste
(allowlist) kopyalama ve otomatik sızıntı denetimi ile garanti eder.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ALLOWLIST_DIRS: tuple[str, ...] = (
    "src",
    "tests",
    "assets",
    "data",
    "debian",
    "scripts",
)

ALLOWLIST_FILES: tuple[str, ...] = (
    "pyproject.toml",
    "LICENSE",
    ".gitignore",
)

IGNORE_PATTERNS = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".pytest_cache",
)

FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "gemini.md",
        "implements.md",
        "status.md",
        "denetimrapor.md",
        "docs",
        ".agents",
        "scratch",
    }
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Komut satırı argümanlarını ayrıştırır."""
    parser = argparse.ArgumentParser(
        description="Paron public GitHub yayını için sızıntısız temiz export oluşturur.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Export hedef dizini (varsayılan: <proje-kökü>/dist/paron-github).",
    )
    parser.add_argument(
        "--no-readme",
        action="store_true",
        help="README.md dosyasını da hariç tutar (hedef dizinde 0 adet .md dosyası olur).",
    )
    parser.add_argument(
        "--init-git",
        action="store_true",
        help="Hedef dizinde temiz tek-commit'li yeni bir Git deposu (main dalı) oluşturur.",
    )
    return parser.parse_args(argv)


def _validate_target_path(repo_root: Path, target_dir: Path) -> Path:
    """Hedef dizinin proje kökünü veya üst dizinlerini ezmediğini doğrular."""
    resolved_root = repo_root.resolve()
    resolved_target = target_dir.resolve()
    if resolved_target == resolved_root or resolved_target in resolved_root.parents:
        raise ValueError(
            f"Geçersiz hedef dizin: '{resolved_target}' proje kökünü veya üst dizinini ezemez."
        )
    return resolved_target


def copy_allowlisted_tree(
    repo_root: Path,
    target_dir: Path,
    *,
    include_readme: bool,
    preserve_git: bool = True,
) -> tuple[list[str], list[str]]:
    """Sıkı beyaz listedeki dosya ve dizinleri hedef konuma kopyalar."""
    if target_dir.exists():
        if preserve_git:
            for child in target_dir.iterdir():
                if child.name == ".git":
                    continue
                if child.is_symlink() or not child.is_dir():
                    child.unlink()
                else:
                    shutil.rmtree(child)
        else:
            shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    copied: list[str] = []
    skipped_missing: list[str] = []

    for rel_dir in ALLOWLIST_DIRS:
        src_dir = repo_root / rel_dir
        if not src_dir.is_dir():
            skipped_missing.append(rel_dir)
            continue
        shutil.copytree(
            src_dir,
            target_dir / rel_dir,
            symlinks=False,
            ignore=IGNORE_PATTERNS,
        )
        copied.append(f"{rel_dir}/")

    files_to_copy = list(ALLOWLIST_FILES)
    if include_readme:
        files_to_copy.append("README.md")

    for rel_file in files_to_copy:
        src_file = repo_root / rel_file
        if not src_file.is_file():
            skipped_missing.append(rel_file)
            continue
        shutil.copy2(src_file, target_dir / rel_file, follow_symlinks=True)
        copied.append(rel_file)

    return copied, skipped_missing


def run_leak_audit(target_dir: Path, *, include_readme: bool) -> None:
    """Hedef dizinde yasaklı dosya/klasör veya beklenmeyen .md sızıntısı arar."""
    allowed_md_paths: set[Path] = set()
    if include_readme and (target_dir / "README.md").is_file():
        allowed_md_paths.add(Path("README.md"))

    violations: list[str] = []
    for item in sorted(target_dir.rglob("*")):
        rel_path = item.relative_to(target_dir)
        if rel_path.parts and rel_path.parts[0] == ".git":
            continue

        lowered_parts = {part.lower() for part in rel_path.parts}
        forbidden_hit = sorted(lowered_parts & FORBIDDEN_NAMES)
        if forbidden_hit:
            violations.append(
                f"Yasaklı dosya/dizin tespit edildi ({', '.join(forbidden_hit)}): {rel_path}"
            )
            continue

        if item.is_file() and item.suffix.lower() == ".md":
            if rel_path not in allowed_md_paths:
                violations.append(f"Beklenmeyen Markdown dosyası tespit edildi: {rel_path}")

    if violations:
        details = "\n - ".join(violations)
        raise RuntimeError(
            "Sızıntı denetimi başarısız oldu! Export işlemi iptal edildi:\n - " + details
        )


def _read_project_version(target_dir: Path) -> str:
    pyproject_path = target_dir / "pyproject.toml"
    if not pyproject_path.is_file():
        return "0.1.1"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    return str(data.get("project", {}).get("version", "0.1.1"))


def init_clean_git_repo(target_dir: Path) -> None:
    """Hedef dizinde geçmişten tamamen bağımsız tek-commit'li Git deposu başlatır."""
    version = _read_project_version(target_dir)
    commands = (
        ["git", "init", "-b", "main"],
        ["git", "add", "."],
        ["git", "commit", "-m", f"Initial public release of Paron v{version}"],
    )
    for cmd in commands:
        subprocess.run(cmd, cwd=target_dir, check=True)


def main(argv: list[str] | None = None) -> int:
    """Export sürecini yürütür ve sonucu konsola yazar."""
    args = parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    raw_target = args.output if args.output is not None else repo_root / "dist" / "paron-github"
    target_dir = _validate_target_path(repo_root, raw_target)
    include_readme = not args.no_readme

    copied, skipped_missing = copy_allowlisted_tree(
        repo_root,
        target_dir,
        include_readme=include_readme,
        preserve_git=not args.init_git,
    )
    run_leak_audit(target_dir, include_readme=include_readme)

    if args.init_git:
        init_clean_git_repo(target_dir)
        run_leak_audit(target_dir, include_readme=include_readme)

    print(f"Export başarılı: {target_dir}")
    print(f"Kopyalanan öğeler ({len(copied)}): {', '.join(copied)}")
    if skipped_missing:
        print(f"Kaynakta bulunmadığı için atlananlar: {', '.join(skipped_missing)}")
    print(f"Sızıntı denetimi: GEÇTİ (include_readme={include_readme})")
    if args.init_git:
        print("Git deposu: 'main' dalında temiz ilk commit oluşturuldu.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        raise SystemExit(1)

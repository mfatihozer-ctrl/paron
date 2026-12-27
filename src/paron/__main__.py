"""Paron uygulaması komut satırı giriş noktası."""

from __future__ import annotations

import argparse
import inspect
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from paron import APP_NAME, __version__
from paron.i18n import _


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paron",
        description=_("Pardus 25 için Android–Bilgisayar köprüsü ve akıllı yedekleme yöneticisi."),
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help=_("Uygulamayı sistem tepsisine küçültülmüş olarak başlatır."),
    )
    parser.add_argument(
        "--send",
        nargs="+",
        metavar="DOSYA",
        default=[],
        help=_("Belirtilen dosya yollarını telefona gönderilmek üzere sıraya alır."),
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help=_("Uygulama sürümünü yazdırır ve çıkar."),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Paron GTK 3.0 uygulamasını başlatır."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args, remaining = _build_parser().parse_known_args(raw_argv)

    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0

    from paron.ui.app import ParonApplication

    send_files = [str(Path(item).expanduser()) for item in args.send]
    init_params = inspect.signature(ParonApplication.__init__).parameters
    app_kwargs: dict[str, Any] = {"start_minimized": args.minimized}
    if "send_files" in init_params:
        app_kwargs["send_files"] = send_files

    app = ParonApplication(**app_kwargs)
    if send_files and "send_files" not in init_params:
        setattr(app, "pending_send_files", send_files)

    prog_name = sys.argv[0] if sys.argv else "paron"
    run_args = [prog_name, *remaining]
    if send_files:
        from gi.repository import Gio

        if app.get_flags() & Gio.ApplicationFlags.HANDLES_COMMAND_LINE:
            run_args.extend(["--send", *send_files])

    return int(app.run(run_args))


if __name__ == "__main__":
    raise SystemExit(main())

"""Command line: run the extractor over a folder and write the reports.

    python -m src.cli
    python -m src.cli --input input/pdfs --keywords input/keywords.txt
    python -m src.cli --formats json csv --no-recursive
    python -m src.cli --serve            # start the upload UI instead

Arguments win over ``config/settings.yaml``; anything not given keeps the
configured (or default) value. Exit codes:

    0  every document was read
    1  at least one document failed (the others were still reported)
    2  the run could not start (bad config, missing keywords file, bad folder)

Nothing about extraction or matching lives here: this module only reads
arguments, calls ``run_pipeline()`` and prints what came back.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # run as a plain script: add the project root
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import argparse
import dataclasses

from src.config import Settings, load_settings
from src.models import RunResult
from src.pipeline import TOOL_VERSION, run_pipeline
from src.report.tabular import write_reports

EXIT_OK = 0
EXIT_DOCUMENT_FAILED = 1
EXIT_CONFIG_ERROR = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-extractor",
        description="Extract text from PDFs and report where keywords appear.",
    )
    parser.add_argument("--config", help="settings file (default: config/settings.yaml)")
    parser.add_argument("--input", help="folder of PDFs (default from settings)")
    parser.add_argument("--keywords", help="keywords file (default from settings)")
    parser.add_argument("--output", help="output folder, replacing output_dir")
    parser.add_argument(
        "--formats",
        nargs="+",
        choices=["json", "csv", "xlsx"],
        help="report formats to write (default from settings)",
    )
    parser.add_argument("--no-recursive", action="store_true", help="do not search sub-folders")
    parser.add_argument("--fuzzy-threshold", type=float, help="score a ~keyword must reach")
    parser.add_argument("--max-hits", type=int, help="cap per keyword per page")
    parser.add_argument("--context", type=int, help="characters of context around a hit")
    parser.add_argument("--ocr", action="store_true", help="try OCR on pages without text")
    parser.add_argument("--serve", action="store_true", help="start the local upload UI")
    parser.add_argument("--port", type=int, default=8000, help="port for --serve (default 8000)")
    return parser


def _apply_overrides(settings: Settings, args: argparse.Namespace) -> Settings:
    """Return ``settings`` with the command line arguments applied."""
    changes: dict = {}

    if args.input:
        target = Path(args.input).expanduser()
        changes["input_dir"] = target if target.is_absolute() else (settings.project_root / target)
    if args.keywords:
        target = Path(args.keywords).expanduser()
        changes["keywords_file"] = target if target.is_absolute() else (settings.project_root / target)
    if args.output:
        target = Path(args.output).expanduser()
        output_dir = (target if target.is_absolute() else settings.project_root / target).resolve()
        changes["output_dir"] = output_dir
        changes["extracted_dir"] = output_dir / "extracted"
        changes["results_dir"] = output_dir / "results"
    if args.formats:
        changes["formats"] = list(dict.fromkeys(args.formats))
    if args.no_recursive:
        changes["recursive"] = False
    if args.fuzzy_threshold is not None:
        if not 0.0 <= args.fuzzy_threshold <= 100.0:
            raise ValueError("--fuzzy-threshold must be between 0 and 100")
        changes["fuzzy_threshold"] = args.fuzzy_threshold
    if args.max_hits is not None:
        if args.max_hits < 1:
            raise ValueError("--max-hits must be at least 1")
        changes["max_hits_per_page"] = args.max_hits
    if args.context is not None:
        if args.context < 0:
            raise ValueError("--context must not be negative")
        changes["context_chars"] = args.context
    if args.ocr:
        changes["ocr_enabled"] = True

    return dataclasses.replace(settings, **changes)


def _print_run(run: RunResult, settings: Settings, written: list[Path]) -> None:
    print(f"PDF text extractor {TOOL_VERSION}")
    print(f"input:    {run.input_dir}")

    modes: dict[str, int] = {}
    exclusions = 0
    for keyword in run.keywords:
        if keyword.exclude:
            exclusions += 1
        else:
            modes[keyword.mode] = modes.get(keyword.mode, 0) + 1
    breakdown = ", ".join(f"{mode} {count}" for mode, count in sorted(modes.items()))
    if exclusions:
        breakdown = (breakdown + ", " if breakdown else "") + f"{exclusions} exclusion(s)"
    rules = f"{len(run.keywords)} rule(s)" + (f" ({breakdown})" if breakdown else "")
    print(f"keywords: {rules} from {settings.keywords_file}")
    print()

    for doc in run.docs:
        name = Path(doc.path).name
        if doc.error:
            print(f"  FAIL  {name}: {doc.error}")
            continue
        hits = len(doc.matches)
        print(f"  ok    {name}  {doc.page_count} page(s), {hits} hit(s)")

    failed = sum(1 for doc in run.docs if doc.error)
    total_hits = sum(len(doc.matches) for doc in run.docs)
    print()
    print(
        f"{len(run.docs)} document(s), {failed} failed, "
        f"{sum(doc.page_count for doc in run.docs)} page(s), {total_hits} hit(s)"
    )

    for note in run.errors:
        print(f"  note: {note}")
    for doc in run.docs:
        for note in doc.warnings:
            print(f"  note: {note}")

    if written:
        print()
        for path in written:
            print(f"wrote {path}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.serve:
        from webapp.server import main as serve

        return serve(["--port", str(args.port)])

    try:
        settings = load_settings(args.config or None)
        settings = _apply_overrides(settings, args)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    try:
        run = run_pipeline(settings)
    except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    try:
        written = write_reports(run, settings)
    except (OSError, ImportError) as exc:
        print(f"error: could not write the reports: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    _print_run(run, settings, written)
    return EXIT_OK if all(not doc.error for doc in run.docs) else EXIT_DOCUMENT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())

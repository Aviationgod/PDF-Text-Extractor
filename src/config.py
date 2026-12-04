"""Load ``config/settings.yaml`` into a flat, resolved ``Settings`` object.

Every stage takes its knobs from here rather than reading YAML itself. Paths in
the YAML are relative to the project root (the folder containing ``src/``), never
relative to the current working directory, so the CLI behaves the same wherever
it is launched from.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# The project root is the parent of ``src/`` -- this file lives in src/config.py.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Defaults mirror config/settings.yaml. The YAML is merged ON TOP of this, so a
# missing file or a partial file still yields a complete, usable Settings.
DEFAULTS: dict[str, Any] = {
    "paths": {
        "input_dir": "input/pdfs",
        "keywords_file": "input/keywords.txt",
        "output_dir": "output",
        "extracted_dir": None,  # derived: <output_dir>/extracted
        "results_dir": None,    # derived: <output_dir>/results
    },
    "ingest": {
        "recursive": True,
    },
    "extract": {
        "min_native_chars": 20,
        "ocr_enabled": False,
        "ocr_language": "eng",
        "aggressive_rejoin": False,
        "boilerplate_edge_lines": 3,
        "boilerplate_min_page_ratio": 0.5,
    },
    "keywords": {
        "fuzzy_threshold": 85.0,
    },
    "match": {
        "max_hits_per_page": 50,
        "context_chars": 60,
    },
    "report": {
        "formats": ["json", "csv", "xlsx"],
        "summary_sheet": True,
    },
}


@dataclass
class Settings:
    """Resolved settings: every path is absolute, every value is typed."""

    project_root: Path
    config_path: Path
    config_found: bool

    input_dir: Path
    keywords_file: Path
    output_dir: Path
    extracted_dir: Path
    results_dir: Path

    recursive: bool

    min_native_chars: int
    ocr_enabled: bool
    ocr_language: str
    aggressive_rejoin: bool
    boilerplate_edge_lines: int
    boilerplate_min_page_ratio: float

    fuzzy_threshold: float

    max_hits_per_page: int
    context_chars: int

    formats: list[str]
    summary_sheet: bool

    raw: dict


def _deep_update(base: dict, overlay: dict) -> dict:
    """Merge ``overlay`` into ``base`` recursively; lists replace wholesale."""
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value
    return base


def _resolve(root: Path, value: str | Path) -> Path:
    """Resolve a config path against the project root (absolute stays as-is)."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def _as_int(where: str, value: Any, minimum: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{where} must be an integer, got {value!r}") from exc
    if number < minimum:
        raise ValueError(f"{where} must be >= {minimum}, got {number}")
    return number


def _as_float(where: str, value: Any, minimum: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{where} must be a number, got {value!r}") from exc
    if number < minimum:
        raise ValueError(f"{where} must be >= {minimum}, got {number}")
    return number


def _as_bool(where: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError(f"{where} must be true/false, got {value!r}")


def _as_formats(where: str, value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where} must be a non-empty list of formats")
    allowed = {"json", "csv", "xlsx"}
    formats = []
    for item in value:
        name = str(item).strip().lower()
        if name not in allowed:
            raise ValueError(f"{where} has unknown format {item!r}; use {sorted(allowed)}")
        if name not in formats:
            formats.append(name)
    return formats


def load_settings(
    path: str | Path | None = None,
    project_root: str | Path | None = None,
) -> Settings:
    """Load, validate and resolve settings.

    ``path`` defaults to ``<root>/config/settings.yaml``. A missing YAML is not an
    error: the built-in defaults are used and ``config_found`` is False.
    """
    root = Path(project_root).resolve() if project_root else PROJECT_ROOT
    config_path = _resolve(root, path) if path else (root / "config" / "settings.yaml")
    config_found = config_path.is_file()

    data = copy.deepcopy(DEFAULTS)
    if config_found:
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{config_path} must contain a mapping at the top level")
        _deep_update(data, loaded)

    try:
        paths = data["paths"] or {}
        output_dir = _resolve(root, paths.get("output_dir", "output"))
        # Sub-folders default UNDER output_dir, so they follow a custom output_dir.
        extracted = _resolve(output_dir, paths.get("extracted_dir") or "extracted")
        results = _resolve(output_dir, paths.get("results_dir") or "results")

        ingest = data["ingest"] or {}
        extract = data["extract"] or {}
        keywords = data["keywords"] or {}
        match = data["match"] or {}
        report = data["report"] or {}

        edge_lines = _as_int("extract.boilerplate_edge_lines", extract.get("boilerplate_edge_lines", 3), 0)
        ratio = _as_float(
            "extract.boilerplate_min_page_ratio",
            extract.get("boilerplate_min_page_ratio", 0.5),
        )
        if not 0.0 < ratio <= 1.0:
            raise ValueError("extract.boilerplate_min_page_ratio must be in (0, 1]")

        fuzzy = _as_float("keywords.fuzzy_threshold", keywords.get("fuzzy_threshold", 85.0))
        if fuzzy > 100.0:
            raise ValueError("keywords.fuzzy_threshold must be <= 100")

        return Settings(
            project_root=root,
            config_path=config_path,
            config_found=config_found,
            input_dir=_resolve(root, paths.get("input_dir", "input/pdfs")),
            keywords_file=_resolve(root, paths.get("keywords_file", "input/keywords.txt")),
            output_dir=output_dir,
            extracted_dir=extracted,
            results_dir=results,
            recursive=_as_bool("ingest.recursive", ingest.get("recursive", True)),
            min_native_chars=_as_int(
                "extract.min_native_chars", extract.get("min_native_chars", 20), 0
            ),
            ocr_enabled=_as_bool("extract.ocr_enabled", extract.get("ocr_enabled", False)),
            ocr_language=str(extract.get("ocr_language", "eng")),
            aggressive_rejoin=_as_bool(
                "extract.aggressive_rejoin", extract.get("aggressive_rejoin", False)
            ),
            boilerplate_edge_lines=edge_lines,
            boilerplate_min_page_ratio=ratio,
            fuzzy_threshold=fuzzy,
            max_hits_per_page=_as_int(
                "match.max_hits_per_page", match.get("max_hits_per_page", 50), 1
            ),
            context_chars=_as_int("match.context_chars", match.get("context_chars", 60), 0),
            formats=_as_formats("report.formats", report.get("formats", ["json", "csv", "xlsx"])),
            summary_sheet=_as_bool("report.summary_sheet", report.get("summary_sheet", True)),
            raw=data,
        )
    except (KeyError, TypeError) as exc:  # malformed sections (e.g. a list where a map is expected)
        raise ValueError(f"invalid settings in {config_path}: {exc}") from exc

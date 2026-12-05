"""Automated truthfulness, anti-hardcoding, secret-leak, and provenance guard."""

from __future__ import annotations

import json
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Patterns that must never appear in production harness code or deliverables
SECRET_PATTERNS = [
    re.compile(r"sk-(?:proj|ant|live)-[A-Za-z0-9_-]{12,}"),
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
]

PLACEHOLDER_PATTERNS = [
    re.compile(r"\bLorem ipsum\b", re.IGNORECASE),
    re.compile(r"\bfake_tx\b|\bmock_signature\b", re.IGNORECASE),
]

# Official Fair Play rule: core harness/verifier must NEVER branch on PLE task IDs or suite IDs
HARNESS_CORE_FILES = [
    "serve.py",
    "ple_checkable/extractor.py",
    "ple_checkable/verifier.py",
    "ple_checkable/harness_loop.py",
    "ple_checkable/ple_container_adapter.py",
    "ple_checkable/units.py",
]

FORBIDDEN_TASK_IDS = [
    "data-hall-mep-routing",
    "fire-test-validation-memo",
    "eor-review-corrections",
    "foundation-strategy",
    "wind-diaphragm-shear",
    "seismic-diaphragm-shear",
    "roof-deck-design",
    "lv-cable-sizing",
    "struct-wind-diaphragm-shear",
    "civil-footing-consolidation-settlement",
    "elec-3ph-feeder-voltage-drop",
    "mech-data-hall-chiller-hydronic",
]


def run_verify_truth(root: pathlib.Path = REPO_ROOT) -> list[str]:
    """Scans the repository for secret leaks, placeholders, task-ID hardcoding, and provenance."""
    errors: list[str] = []

    # 1. Scan all tracked source files (excluding .venv, node_modules, .git)
    scan_exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml", ".md", ".css", ".html"}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in {".venv", "node_modules", ".git", "__pycache__", "dist"} for part in path.parts):
            continue
        if path.suffix.lower() not in scan_exts:
            continue
        if rel == "scripts/verify_truth.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                errors.append(f"Potential leaked credential in `{rel}` matching {pat.pattern}")
        for pat in PLACEHOLDER_PATTERNS:
            if pat.search(text):
                errors.append(f"Placeholder marker in `{rel}` matching {pat.pattern}")

    # 2. Fair-play anti-hardcoding check on core harness files
    for rel in HARNESS_CORE_FILES:
        p = root / rel
        if not p.exists():
            errors.append(f"Missing core harness file `{rel}`")
            continue
        text = p.read_text(encoding="utf-8")
        for tid in FORBIDDEN_TASK_IDS:
            if tid in text:
                errors.append(
                    f"Fair-play violation: core harness `{rel}` references specific task ID `{tid}`"
                )

    # 3. Ensure .env is NOT committed and .env.example exists
    if (root / ".env").exists():
        errors.append("Root `.env` must not be present in clean open-source repo")
    if not (root / ".env.example").exists():
        errors.append("Missing `.env.example`")

    # 4. Validate provenance tags on any generated results/*.json
    results_dir = root / "results"
    if results_dir.exists():
        for jp in results_dir.glob("*.json"):
            data = json.loads(jp.read_text(encoding="utf-8"))
            if "provenance" not in data or "dataset_label" not in data:
                errors.append(f"Result file `{jp.name}` missing explicit `provenance` or `dataset_label`")

    return errors


def main() -> int:
    errors = run_verify_truth()
    if errors:
        print("verify_truth FAILED:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("verify_truth PASSED: zero secrets, zero placeholders, zero task-ID hardcoding, provenance intact.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

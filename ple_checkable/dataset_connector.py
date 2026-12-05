"""Dataset connector for Kaggle PLE, HuggingFace gated dev set, and Public Verification Suite."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import urllib.error
import urllib.request
from typing import Any

COMPETITION_SLUG = "physical-engineerings-last-exam"
HF_DATASET_REPO = "google/physical-engineerings-last-exam"
HF_DATASET_URL = f"https://huggingface.co/datasets/{HF_DATASET_REPO}"
KAGGLE_COMPETITION_URL = f"https://www.kaggle.com/competitions/{COMPETITION_SLUG}"

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_PUBLIC_SUITE = REPO_ROOT / "benchmarks" / "public_engineering_suite.json"
DEFAULT_OFFICIAL_REF = REPO_ROOT / "benchmarks" / "official_ple_dev_reference.json"


def load_public_verification_suite(path: pathlib.Path | None = None) -> dict[str, Any]:
    """Loads the local public physical-engineering verification suite."""
    target = path or DEFAULT_PUBLIC_SUITE
    return json.loads(target.read_text(encoding="utf-8"))


def load_official_dev_reference(path: pathlib.Path | None = None) -> dict[str, Any]:
    """Loads the official public PLE dev metadata & pi-opus template reference."""
    target = path or DEFAULT_OFFICIAL_REF
    return json.loads(target.read_text(encoding="utf-8"))


def probe_dataset_access() -> dict[str, Any]:
    """Checks local availability of Docker, Kaggle CLI, HuggingFace token, and gated endpoint."""
    docker_bin = shutil.which("docker")
    kaggle_bin = shutil.which("kaggle")
    hf_bin = shutil.which("hf") or shutil.which("huggingface-cli")
    hf_token_set = bool(os.environ.get("HF_TOKEN", "").strip())
    kaggle_json = pathlib.Path.home() / ".kaggle" / "kaggle.json"
    kaggle_auth = kaggle_json.exists() or bool(
        os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY")
    )

    hf_http_status: int | None = None
    try:
        req = urllib.request.Request(
            f"{HF_DATASET_URL}/resolve/main/eval.yaml",
            method="HEAD",
            headers=(
                {"Authorization": f"Bearer {os.environ['HF_TOKEN']}"}
                if hf_token_set
                else {}
            ),
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            hf_http_status = resp.status
    except urllib.error.HTTPError as exc:
        hf_http_status = exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        hf_http_status = None

    return {
        "competition_slug": COMPETITION_SLUG,
        "kaggle_url": KAGGLE_COMPETITION_URL,
        "hf_dataset_repo": HF_DATASET_REPO,
        "hf_dataset_url": HF_DATASET_URL,
        "docker_installed": docker_bin is not None,
        "kaggle_cli_installed": kaggle_bin is not None,
        "kaggle_auth_configured": kaggle_auth,
        "hf_cli_installed": hf_bin is not None,
        "hf_token_configured": hf_token_set,
        "hf_gated_eval_yaml_http_status": hf_http_status,
        "official_dev_set_accessible_now": hf_http_status == 200,
        "human_takeover_command": (
            f"1) Accept dataset terms at {HF_DATASET_URL} & export HF_TOKEN=<token>; "
            f"2) Install Docker + Harbor (`uv tool install harbor==0.20.0 --with websockets`); "
            f"3) Run `uv run python eval/run.py ../ple-agent-harness` from google-research/ple "
            f"(or `kaggle competitions download -c {COMPETITION_SLUG}` if downloading Kaggle bundle)."
        ),
    }


def download_kaggle_dataset(dest_dir: pathlib.Path) -> dict[str, Any]:
    """Executes standard `kaggle competitions download` when CLI & credentials are present."""
    kaggle_bin = shutil.which("kaggle")
    if kaggle_bin is None:
        return {
            "ok": False,
            "reason": "kaggle CLI not installed (`pip install kaggle` / `uv tool install kaggle`)",
            "command": f"kaggle competitions download -c {COMPETITION_SLUG} -p {dest_dir}",
        }
    kaggle_json = pathlib.Path.home() / ".kaggle" / "kaggle.json"
    if not kaggle_json.exists() and not (
        os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY")
    ):
        return {
            "ok": False,
            "reason": "Kaggle credentials missing (~/.kaggle/kaggle.json or KAGGLE_USERNAME/KAGGLE_KEY). Login required.",
            "command": f"kaggle competitions download -c {COMPETITION_SLUG} -p {dest_dir}",
        }

    dest_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [kaggle_bin, "competitions", "download", "-c", COMPETITION_SLUG, "-p", str(dest_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }

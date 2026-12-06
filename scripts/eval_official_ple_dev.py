"""Zero-Docker Hugging Face dataset downloader & local evaluator for official 29 PLE Dev tasks."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from datetime import UTC, datetime
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ple_checkable.dataset_connector import (  # noqa: E402
    HF_DATASET_REPO,
    HF_DATASET_URL,
    OFFICIAL_PLE_TASKS_REVISION,
    _check_no_symlinks_to,
    download_official_ple_dev_tasks,
    load_official_dev_reference,
    probe_dataset_access,
    resolve_hf_token,
    resolve_model_endpoint,
)
from ple_checkable.ple_container_adapter import solve_container_task  # noqa: E402

_SECRET_ENV_PREFIXES = (
    "HF_",
    "HUGGING",
    "OPENAI_",
    "GEMINI_",
    "ANTHROPIC_",
    "MODEL_API_KEY",
    "MODEL_PROXY_KEY",
    "KAGGLE_",
    "AWS_",
    "GOOGLE_APPLICATION_CREDENTIALS",
)


def _filtered_subprocess_env(workdir: str) -> dict[str, str]:
    """Strips host API tokens from local bash subprocesses (not an OS sandbox)."""
    cleaned = {
        k: v
        for k, v in os.environ.items()
        if not any(k.upper().startswith(pref) for pref in _SECRET_ENV_PREFIXES)
    }
    cleaned["PLE_TASK_WORKDIR"] = workdir
    return cleaned


class LocalTaskSession:
    """Unsandboxed local `taskbridge.Session`-compatible workspace runner (non-Docker).

    Creates a fresh per-task directory seeded only from `tasks/<id>/environment/` and strips
    API/token env vars from child shells, but does NOT enforce OS/container filesystem isolation.
    Use Docker + Harbor (`google-research/ple` `eval/run.py`) for untrusted execution isolation.
    """

    def __init__(
        self,
        *,
        task_id: str,
        instruction: str,
        workdir: pathlib.Path,
        agent_timeout_sec: float = 3600.0,
        exec_timeout_sec: float = 120.0,
    ) -> None:
        self.task_id = task_id
        self.instruction = instruction
        self.workdir = str(workdir.resolve())
        self._root = workdir.resolve()
        self._start = time.monotonic()
        self._deadline = self._start + max(1.0, float(agent_timeout_sec))
        self._exec_timeout_sec = max(1.0, float(exec_timeout_sec))
        self.final_message = ""
        self.verified_passed: bool | None = None
        self.logs: list[str] = []
        self.token_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
        self.model_calls = 0
        self.usage_events = 0

    def time_left(self) -> float | None:
        return max(0.0, self._deadline - time.monotonic())

    def _confine_path(self, raw_path: str) -> pathlib.Path:
        req = pathlib.Path(raw_path)
        candidate = req if req.is_absolute() else (self._root / req)
        if candidate.is_symlink():
            raise ValueError(f"Symlink path rejected: {raw_path!r}")
        resolved = candidate.resolve()
        if resolved != self._root and self._root not in resolved.parents:
            # Map container-style paths (`/app/...`, `/filesystem/...`) into local workdir mirror
            stripped = raw_path.lstrip("/")
            if stripped.startswith(("app/", "filesystem/")):
                mirrored = (self._root / stripped).resolve()
                if mirrored == self._root or self._root in mirrored.parents:
                    return mirrored
            raise ValueError(f"Path escapes local task workdir: {raw_path!r}")
        return resolved

    async def exec(self, command: str) -> dict[str, Any]:
        left = self.time_left()
        eff_timeout = min(self._exec_timeout_sec, left) if left is not None else self._exec_timeout_sec
        if eff_timeout <= 0.1:
            return {
                "ok": False,
                "exit_code": -9,
                "output": "[... task deadline exhausted before bash exec ...]",
                "truncated": False,
                "timed_out": True,
            }
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-lc",
            command,
            cwd=self.workdir,
            env=_filtered_subprocess_env(self.workdir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        max_bytes = 512 * 1024
        chunks: list[bytes] = []
        total_len = 0
        truncated = False

        async def _drain_async(stream: asyncio.StreamReader | None) -> None:
            nonlocal total_len, truncated
            if stream is None:
                return
            while True:
                blk = await stream.read(16384)
                if not blk:
                    break
                rem = max_bytes - total_len
                if rem > 0:
                    take = blk[:rem]
                    chunks.append(take)
                    total_len += len(take)
                    if len(blk) > rem:
                        truncated = True
                else:
                    truncated = True

        timed_out = False
        drain_task = asyncio.gather(_drain_async(proc.stdout), _drain_async(proc.stderr))
        try:
            await asyncio.wait_for(proc.wait(), timeout=max(0.5, eff_timeout))
            await asyncio.wait_for(drain_task, timeout=2.0)
        except TimeoutError:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except (TimeoutError, asyncio.CancelledError, OSError):
                pass
            try:
                await asyncio.wait_for(drain_task, timeout=2.0)
            except (TimeoutError, asyncio.CancelledError, Exception):
                drain_task.cancel()
        except asyncio.CancelledError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            drain_task.cancel()
            raise
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass

        out = b"".join(chunks).decode("utf-8", errors="replace")
        if truncated:
            out += "\n[... truncated at 512 KiB ...]"
        if timed_out:
            out += f"\n[... timed out after {eff_timeout:.1f}s ...]"
        return {
            "ok": not timed_out,
            "exit_code": -9 if timed_out else (proc.returncode if proc.returncode is not None else -1),
            "output": out,
            "truncated": truncated,
            "timed_out": timed_out,
        }

    async def read_file(self, path: str) -> bytes:
        target = self._confine_path(path)
        if not target.is_file():
            raise FileNotFoundError(f"File not found inside workdir: {path}")
        return target.read_bytes()

    async def write_file(self, path: str, content: str) -> int:
        target = self._confine_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        target.write_bytes(raw)
        return len(raw)

    async def usage(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> None:
        self.model_calls += 1
        self.usage_events += 1
        self.token_usage["prompt_tokens"] += int(prompt_tokens)
        self.token_usage["completion_tokens"] += int(completion_tokens)
        self.token_usage["cached_tokens"] += int(cached_tokens)

    async def log(self, message: str) -> None:
        self.logs.append(message)


def _seed_workspace_from_task(task_dir: pathlib.Path, workdir: pathlib.Path) -> None:
    """Copies public `environment/` assets into `workdir`, rejecting symlinks and pruning nested `tests`/`.git`."""
    env_dir = task_dir / "environment"
    workdir.mkdir(parents=True, exist_ok=True)
    if not env_dir.is_dir():
        return
    if env_dir.is_symlink():
        raise ValueError(f"Symlink rejected for task environment root: {env_dir}")
    env_resolved = env_dir.resolve()
    for cur_root, dir_names, file_names in os.walk(env_dir, topdown=True, followlinks=False):
        cur_path = pathlib.Path(cur_root)
        # Prune tests/.git at any depth AND fail closed if any subdirectory is a symlink
        kept_dirs: list[str] = []
        for d in sorted(dir_names):
            dp = cur_path / d
            if dp.is_symlink():
                raise ValueError(f"Symlink directory rejected inside task environment: {dp}")
            if d in (".git", "tests"):
                continue
            kept_dirs.append(d)
        dir_names[:] = kept_dirs

        rel_dir = cur_path.relative_to(env_dir)
        dst_dir = workdir / rel_dir
        dst_dir.mkdir(parents=True, exist_ok=True)
        for f in sorted(file_names):
            if f in ("Dockerfile", ".git"):
                continue
            fp = cur_path / f
            if fp.is_symlink():
                raise ValueError(f"Symlink file rejected inside task environment: {fp}")
            if env_resolved not in fp.resolve().parents:
                raise ValueError(f"Environment file escapes root: {fp}")
            shutil.copy2(fp, dst_dir / f)


def _prepare_clean_artifacts_root(artifacts_dir: pathlib.Path) -> pathlib.Path:
    """Enforces exclusive atomic ownership of a clean non-symlink artifacts directory."""
    _check_no_symlinks_to(artifacts_dir)
    if artifacts_dir.exists():
        if not artifacts_dir.is_dir():
            raise ValueError(f"Artifacts path is not a directory: {artifacts_dir}")
        if any(artifacts_dir.iterdir()):
            raise FileExistsError(
                f"Refusing to overwrite non-empty artifacts directory: {artifacts_dir}; "
                "specify a fresh --artifacts-dir or omit it to allocate an exclusive run directory."
            )
    else:
        artifacts_dir.parent.mkdir(parents=True, exist_ok=True)
        artifacts_dir.mkdir(exist_ok=False)
    resolved = artifacts_dir.resolve()
    # Atomic exclusive marker prevents concurrent starters from racing into the same empty dir
    lock_fd = os.open(resolved / ".ple_run_owner", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(lock_fd)
    return resolved


def _export_task_artifacts(
    task_id: str,
    workdir: pathlib.Path,
    artifacts_dir: pathlib.Path,
    final_message: str,
    deliverable_specs: list[str],
) -> tuple[list[str], dict[str, str]]:
    """Exports exact contained deliverable files into a clean `artifacts/<task_id>/` directory with SHA-256 digests."""
    safe_task_id = pathlib.PurePosixPath(task_id).name
    if safe_task_id != task_id or task_id in ("", ".", ".."):
        raise ValueError(f"Unsafe task_id for artifact export: {task_id!r}")
    _check_no_symlinks_to(artifacts_dir)
    work_root = workdir.resolve()
    art_root = artifacts_dir.resolve()
    req_art = artifacts_dir / safe_task_id
    if req_art.is_symlink():
        raise ValueError(f"Symlink artifact path rejected before cleanup: {req_art}")
    task_art = req_art.resolve()
    if art_root not in task_art.parents:
        raise ValueError(f"Artifact directory escapes root: {task_id!r}")
    if task_art.exists():
        shutil.rmtree(task_art)
    files_root = (task_art / "files").resolve()
    files_root.mkdir(parents=True, exist_ok=True)
    final_msg_path = task_art / "final_message.md"
    final_msg_bytes = (final_message or "").encode("utf-8")
    final_msg_path.write_bytes(final_msg_bytes)

    exported: list[str] = []
    file_hashes: dict[str, str] = {
        "final_message.md": hashlib.sha256(final_msg_bytes).hexdigest(),
    }
    for spec in deliverable_specs:
        posix = pathlib.PurePosixPath(str(spec))
        if ".." in posix.parts:
            continue
        rel_str = str(spec).lstrip("/")
        if not rel_str:
            continue
        rel = pathlib.Path(rel_str)
        cand_raw = work_root / rel
        if cand_raw.is_symlink():
            continue
        cand = cand_raw.resolve()
        if cand != work_root and work_root not in cand.parents:
            continue
        if cand.is_file():
            dst = (files_root / rel).resolve()
            if files_root not in dst.parents:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cand, dst)
            exported.append(spec)
            file_hashes[spec] = hashlib.sha256(dst.read_bytes()).hexdigest()
        elif cand.is_dir():
            for fp in sorted(cand.rglob("*")):
                if fp.is_symlink() or ".git" in fp.parts or not fp.is_file():
                    continue
                fp_res = fp.resolve()
                if work_root not in fp_res.parents:
                    continue
                sub_rel = fp_res.relative_to(work_root)
                dst = (files_root / sub_rel).resolve()
                if files_root not in dst.parents:
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fp_res, dst)
                key = "/" + sub_rel.as_posix()
                exported.append(key)
                file_hashes[key] = hashlib.sha256(dst.read_bytes()).hexdigest()
    return sorted(set(exported)), file_hashes


def _load_env_file_into_environ(env_file: pathlib.Path | None) -> None:
    if env_file is None or not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _classify_internal_verification(
    final_msg: str,
    err_msg: str,
    *,
    exec_failed: bool = False,
    missing_deliverables: list[str] | None = None,
    verified_passed: bool | None = None,
) -> str:
    if exec_failed or err_msg:
        return "error"
    stripped = (final_msg or "").strip()
    if not stripped:
        return "empty_output"
    if "[Verification Status:" in stripped or verified_passed is False:
        return "best_effort_unverified"
    if missing_deliverables:
        return "deliverables_incomplete"
    if verified_passed is True:
        return "verified_local"
    return "completed_unverified"


def _normalize_export_match(spec: str, exported: list[str]) -> bool:
    exp_set = set(exported)
    if spec in exp_set:
        return True
    if spec.endswith("/"):
        return any(e.startswith(spec) or e.startswith("/" + spec.lstrip("/")) for e in exported)
    norm = "/" + spec.lstrip("/")
    return norm in exp_set or spec.lstrip("/") in exp_set


async def evaluate_official_tasks(
    *,
    tasks_dir: pathlib.Path,
    ref_manifest: dict[str, Any],
    requested_ids: list[str],
    artifacts_dir: pathlib.Path,
    timeout_override_sec: float | None = None,
) -> list[dict[str, Any]]:
    """Executes requested official PLE dev tasks through `solve_container_task` over `LocalTaskSession`."""
    _prepare_clean_artifacts_root(artifacts_dir)
    ref_by_id = {t["id"]: t for t in ref_manifest.get("tasks") or []}
    results: list[dict[str, Any]] = []
    manifest_entries: list[dict[str, Any]] = []

    for tid in requested_ids:
        tdir = tasks_dir / tid
        meta = ref_by_id.get(tid, {})
        if not tdir.is_dir() or tdir.is_symlink():
            results.append(
                {
                    "task_id": tid,
                    "domain": meta.get("domain", ""),
                    "grading": meta.get("grading", ""),
                    "status": "MISSING_TASK_DIR",
                    "internal_verification_status": "missing",
                    "error": f"Task directory missing or symlink under {tasks_dir}",
                    "elapsed_sec": 0.0,
                    "model_calls": 0,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0},
                    "usage_measured": False,
                    "deliverables_exported": [],
                    "missing_deliverables": list(meta.get("deliverables") or []),
                    "artifact_sha256": {},
                }
            )
            continue

        instr_path = tdir / "instruction.md"
        if not instr_path.is_file() or instr_path.is_symlink():
            results.append(
                {
                    "task_id": tid,
                    "domain": meta.get("domain", ""),
                    "grading": meta.get("grading", ""),
                    "status": "FAIL_MISSING_INSTRUCTION",
                    "internal_verification_status": "error",
                    "error": "Missing or symlinked instruction.md",
                    "elapsed_sec": 0.0,
                    "model_calls": 0,
                    "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0},
                    "usage_measured": False,
                    "deliverables_exported": [],
                    "missing_deliverables": list(meta.get("deliverables") or []),
                    "artifact_sha256": {},
                }
            )
            continue

        with tempfile.TemporaryDirectory(prefix=f"ple_local_{tid}_") as tmp:
            workdir = pathlib.Path(tmp) / "workspace"
            t0 = time.monotonic()
            err_msg = ""
            final_msg = ""
            exec_failed = False
            expected_delivs = list(meta.get("deliverables") or [])
            missing_delivs = list(expected_delivs)
            verified_passed: bool | None = None
            session: LocalTaskSession | None = None
            exported: list[str] = []
            file_hashes: dict[str, str] = {}
            try:
                toml_data: dict[str, Any] = {}
                toml_path = tdir / "task.toml"
                if toml_path.is_symlink():
                    raise ValueError(f"Symlink rejected for task.toml: {toml_path}")
                if toml_path.is_file():
                    toml_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
                timeout_sec = float(
                    timeout_override_sec
                    or (toml_data.get("agent") or {}).get("timeout_sec")
                    or (float(meta.get("time_limit_min", 360)) * 60.0)
                )
                instruction = instr_path.read_text(encoding="utf-8")
                _seed_workspace_from_task(tdir, workdir)
                session = LocalTaskSession(
                    task_id=tid,
                    instruction=instruction,
                    workdir=workdir,
                    agent_timeout_sec=timeout_sec,
                )
                final_msg = await asyncio.wait_for(
                    solve_container_task(session),
                    timeout=max(1.0, timeout_sec + 1.0),
                )
                status = "ATTEMPTED"
                verified_passed = getattr(session, "verified_passed", None)
                exported, file_hashes = _export_task_artifacts(
                    tid,
                    workdir,
                    artifacts_dir,
                    final_msg or session.final_message,
                    expected_delivs,
                )
                missing_delivs = [
                    spec for spec in expected_delivs if not _normalize_export_match(spec, exported)
                ]
            except Exception as exc:  # pragma: no cover - live API / seeding / TOML errors
                exec_failed = True
                status = f"ERROR:{type(exc).__name__}"
                err_msg = str(exc)[:300] or type(exc).__name__
                exported, file_hashes = [], {}
                task_art = artifacts_dir / tid
                if task_art.is_dir() and not task_art.is_symlink():
                    shutil.rmtree(task_art)
            calls_used = session.model_calls if session is not None else 0
            tok_usage = (
                dict(session.token_usage)
                if session is not None
                else {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
            )
            usage_measured = session is not None and session.usage_events > 0
            usage_partial = bool(exec_failed and session is not None and session.usage_events > 0)
            elapsed = round(time.monotonic() - t0, 3)

            int_ver = _classify_internal_verification(
                final_msg,
                err_msg,
                exec_failed=exec_failed,
                missing_deliverables=missing_delivs,
                verified_passed=verified_passed,
            )
            row = {
                "task_id": tid,
                "domain": meta.get("domain", ""),
                "grading": meta.get("grading", ""),
                "status": "ERROR" if (exec_failed or int_ver == "error") else status,
                "internal_verification_status": int_ver,
                "error": err_msg or None,
                "elapsed_sec": elapsed,
                "model_calls": calls_used,
                "token_usage": tok_usage,
                "usage_measured": usage_measured,
                "usage_partial": usage_partial,
                "deliverables_exported": exported,
                "missing_deliverables": missing_delivs,
                "artifact_sha256": file_hashes,
                "pi_opus_reference_reward": meta.get("pi_opus_reference_reward"),
            }
            results.append(row)
            if row["status"] == "ATTEMPTED":
                manifest_entries.append(
                    {
                        "task_id": tid,
                        "deliverables_exported": exported,
                        "artifact_sha256": file_hashes,
                    }
                )
    manifest_payload = {
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "artifacts_dir": str(artifacts_dir.resolve()),
        "requested_ids": requested_ids,
        "exported_tasks": manifest_entries,
    }
    manifest_bytes = json.dumps(manifest_payload, indent=2).encode("utf-8")
    (artifacts_dir / "artifacts_manifest.json").write_bytes(manifest_bytes)
    return results


def build_status_report(
    *,
    probe: dict[str, Any],
    model_cfg: dict[str, Any],
    gate_status: str,
    revision: str = OFFICIAL_PLE_TASKS_REVISION,
    requested_count: int = 29,
    download_info: dict[str, Any] | None = None,
    task_results: list[dict[str, Any]] | None = None,
    artifacts_dir: pathlib.Path | None = None,
    provenance: str = "OFFICIAL_PLE_DEV_EVAL",
    official_source_attested: bool = True,
) -> dict[str, Any]:
    """Builds a provenance-strict PLE evaluation report distinguishing HF-downloaded vs unattested local inputs."""
    rows = task_results or []
    exact_rev = revision == OFFICIAL_PLE_TASKS_REVISION
    attempted = [r for r in rows if r.get("status") in ("ATTEMPTED", "COMPLETED")]
    verified_local = [r for r in rows if r.get("internal_verification_status") == "verified_local"]
    completed_unverified = [r for r in rows if r.get("internal_verification_status") == "completed_unverified"]
    missing_rows = [r["task_id"] for r in rows if r.get("status") == "MISSING_TASK_DIR"]
    missing = missing_rows or list((download_info or {}).get("missing_tasks") or [])
    errors = [r for r in rows if r.get("status") not in ("ATTEMPTED", "COMPLETED")]
    dl_total = int((download_info or {}).get("tasks_downloaded", 0))
    manifest_file = (artifacts_dir.resolve() / "artifacts_manifest.json") if artifacts_dir is not None else None
    manifest_sha = (
        hashlib.sha256(manifest_file.read_bytes()).hexdigest()
        if manifest_file is not None and manifest_file.is_file()
        else None
    )
    return {
        "provenance": provenance,
        "dataset_label": HF_DATASET_REPO,
        "dataset_url": HF_DATASET_URL,
        "tasks_revision": revision,
        "exact_official_revision": exact_rev,
        "hf_eval_yaml_accessible": bool(probe.get("official_dev_set_accessible_now")),
        "official_source_attested": official_source_attested,
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gate_status": gate_status,
        "zero_docker_mode": True,
        "execution_isolation": "unsandboxed_local_subprocess_filtered_env",
        "model_api": model_cfg["model_api"],
        "model_name": model_cfg["model_name"],
        "endpoint_provider": model_cfg["provider"],
        "endpoint_configured": model_cfg["api_key_configured"],
        "hf_token_configured": probe["hf_token_configured"],
        "hf_token_source": probe["hf_token_source"],
        "hf_gated_eval_yaml_http_status": probe["hf_gated_eval_yaml_http_status"],
        "official_dev_tasks_total": 29,
        "requested_count": requested_count,
        "tasks_downloaded_total": dl_total,
        "official_dev_tasks_downloaded": dl_total if exact_rev else 0,
        "attempted_count": len(attempted),
        "internally_verified_count": len(verified_local),
        "completed_unverified_count": len(completed_unverified),
        "officially_graded_count": 0,  # Authoritative grading runs via PLE Harbor/judge verifiers
        "official_dev_tasks_evaluated": len(attempted) if official_source_attested else 0,
        "error_count": len(errors),
        "missing_tasks": missing,
        "artifacts_manifest_path": str(manifest_file) if manifest_sha else None,
        "artifacts_manifest_sha256": manifest_sha,
        "official_mean_reward": None,
        "task_results": rows,
        "notes": [
            "Zero-Docker local runner uses LocalTaskSession (unsandboxed host subprocess with credential env vars stripped); use Docker+Harbor for container isolation.",
            "Fail-closed guarantee: missing HF_TOKEN, HTTP 401/403, unknown task IDs, or per-task errors exit non-zero and never fabricate 29/29 scores.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-Docker HF downloader & local evaluator for official 29 PLE Dev tasks."
    )
    parser.add_argument("--env-file", type=pathlib.Path, default=None, help="Optional .env file containing HF_TOKEN and model keys.")
    parser.add_argument("--hf-token", default="", help="Optional explicit Hugging Face read token override.")
    parser.add_argument("--model", default="", help="Optional bare model name override (default: from submission.yaml).")
    parser.add_argument("--revision", default=OFFICIAL_PLE_TASKS_REVISION, help="Pinned Hugging Face dataset revision/commit SHA.")
    parser.add_argument(
        "--cache-dir",
        type=pathlib.Path,
        default=pathlib.Path.home() / ".cache" / "plebench" / "hf_dev",
        help="Local cache directory for downloaded Hugging Face tasks.",
    )
    parser.add_argument(
        "--tasks-dir",
        type=pathlib.Path,
        default=None,
        help="Use an already-downloaded tasks/ directory instead of fetching from Hugging Face.",
    )
    parser.add_argument(
        "--tasks",
        default="",
        help="Comma-separated subset of official task IDs (default: all 29 Dev tasks).",
    )
    parser.add_argument("--limit", type=int, default=0, help="Optional cap on number of tasks to execute.")
    parser.add_argument("--timeout-sec", type=float, default=0.0, help="Optional per-task timeout override in seconds.")
    parser.add_argument(
        "--artifacts-dir",
        type=pathlib.Path,
        default=None,
        help="Fresh/empty destination directory for run exports (default: exclusive artifacts/run_<utc>_<id>).",
    )
    parser.add_argument("--out", type=pathlib.Path, default=None, help="Optional output JSON report path.")
    parser.add_argument("--check-only", action="store_true", help="Probe HF token, gated endpoint, and model endpoint config without running tasks.")
    parser.add_argument("--download-only", action="store_true", help="Download official Dev tasks from Hugging Face and exit without calling model.")
    args = parser.parse_args(argv)

    _load_env_file_into_environ(args.env_file)
    if args.hf_token.strip():
        os.environ["HF_TOKEN"] = args.hf_token.strip()
    if args.model.strip():
        os.environ["MODEL_NAME"] = args.model.strip()

    hf_token, token_source = resolve_hf_token(args.env_file)
    if hf_token and "HF_TOKEN" not in os.environ:
        os.environ["HF_TOKEN"] = hf_token

    probe = probe_dataset_access(args.env_file, revision=args.revision)
    model_cfg = resolve_model_endpoint(args.env_file)
    if args.model.strip():
        model_cfg["model_name"] = args.model.strip()

    ref_manifest = load_official_dev_reference()
    all_ref_ids = [t["id"] for t in ref_manifest.get("tasks") or []]
    ref_id_set = set(all_ref_ids)
    if args.tasks.strip():
        requested_ids = list(dict.fromkeys(t.strip() for t in args.tasks.split(",") if t.strip()))
    else:
        requested_ids = list(all_ref_ids)

    unknown_ids = [tid for tid in requested_ids if tid not in ref_id_set]
    if unknown_ids:
        report = build_status_report(
            probe=probe,
            model_cfg=model_cfg,
            gate_status="FAIL_CLOSED_UNKNOWN_TASK_IDS",
            revision=args.revision,
            requested_count=len(requested_ids),
            provenance="LOCAL_TASKS_UNATTESTED",
            official_source_attested=False,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(
            f"FAIL_CLOSED: Unknown official task ID(s) rejected: {unknown_ids}",
            file=sys.stderr,
        )
        return 4

    if args.limit > 0:
        requested_ids = requested_ids[: args.limit]

    exact_official_rev = args.revision == OFFICIAL_PLE_TASKS_REVISION

    if args.check_only:
        accessible = bool(probe["official_dev_set_accessible_now"]) and bool(hf_token)
        gate_status = (
            "READY_FOR_OFFICIAL_29_TASK_EVAL"
            if (accessible and model_cfg["api_key_configured"] and exact_official_rev)
            else "FAIL_CLOSED_UNPINNED_REVISION"
            if not exact_official_rev
            else "FAIL_CLOSED_AUTH_REQUIRED"
            if not hf_token or probe["hf_gated_eval_yaml_http_status"] in (401, 403)
            else "FAIL_CLOSED_ENDPOINT_UNCONFIGURED"
        )
        report = build_status_report(
            probe=probe,
            model_cfg=model_cfg,
            gate_status=gate_status,
            revision=args.revision,
            requested_count=len(requested_ids),
            provenance="OFFICIAL_PLE_DEV_EVAL" if exact_official_rev else "LOCAL_TASKS_UNATTESTED",
            # Only report full source attestation after verified download/pinning, never from HEAD eval.yaml alone
            official_source_attested=False,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        if not exact_official_rev:
            print(
                f"FAIL_CLOSED: Revision {args.revision!r} does not match pinned official revision {OFFICIAL_PLE_TASKS_REVISION!r}.",
                file=sys.stderr,
            )
            return 4
        if not accessible:
            print(
                f"FAIL_CLOSED: Cannot access {HF_DATASET_REPO} (token_source={token_source}, "
                f"http_status={probe['hf_gated_eval_yaml_http_status']}). "
                "Supply HF_TOKEN after accepting dataset terms; refusing to fabricate 29/29 scores.",
                file=sys.stderr,
            )
            return 2
        if not model_cfg["api_key_configured"]:
            print(
                f"FAIL_CLOSED: Model endpoint key missing for {model_cfg['model_api']} "
                "(set MODEL_PROXY_URL/MODEL_PROXY_KEY, GEMINI_API_KEY, or OPENAI_API_KEY).",
                file=sys.stderr,
            )
            return 3
        return 0

    if not requested_ids:
        print("FAIL_CLOSED: Zero tasks requested.", file=sys.stderr)
        return 4

    tasks_dir = args.tasks_dir
    official_attested = (tasks_dir is None) and exact_official_rev
    report_provenance = "OFFICIAL_PLE_DEV_EVAL" if official_attested else "LOCAL_TASKS_UNATTESTED"
    if tasks_dir is None:
        dl_info = download_official_ple_dev_tasks(
            args.cache_dir,
            token=hf_token,
            task_ids=requested_ids,
            revision=args.revision,
        )
        if not dl_info.get("ok"):
            report = build_status_report(
                probe=probe,
                model_cfg=model_cfg,
                gate_status=str(dl_info.get("status") or "FAIL_CLOSED_DOWNLOAD_FAILED"),
                revision=args.revision,
                requested_count=len(requested_ids),
                download_info=dl_info,
                provenance=report_provenance,
                official_source_attested=False,
            )
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(dl_info, indent=2), file=sys.stderr)
            return 2
        tasks_dir = pathlib.Path(dl_info["tasks_dir"])
    else:
        present: set[str] = set()
        if tasks_dir.is_dir():
            for p in tasks_dir.iterdir():
                if (
                    p.is_dir()
                    and not p.is_symlink()
                    and p.name in ref_id_set
                    and (p / "instruction.md").is_file()
                    and not (p / "instruction.md").is_symlink()
                ):
                    present.add(p.name)
        missing = [tid for tid in requested_ids if tid not in present]
        dl_info = {
            "ok": len(present) > 0 and len(missing) == 0,
            "status": "LOCAL_TASKS_DIR_UNATTESTED" if not missing else "FAIL_CLOSED_MISSING_LOCAL_TASKS",
            "tasks_downloaded": 0,  # Local pre-staged files were not fetched from HF Hub in this run
            "local_valid_tasks": len([tid for tid in requested_ids if tid in present]),
            "missing_tasks": missing,
        }
        if not dl_info["ok"]:
            report = build_status_report(
                probe=probe,
                model_cfg=model_cfg,
                gate_status=str(dl_info["status"]),
                revision=args.revision,
                requested_count=len(requested_ids),
                download_info=dl_info,
                provenance=report_provenance,
                official_source_attested=False,
            )
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(dl_info, indent=2), file=sys.stderr)
            return 4

    if args.download_only:
        report = build_status_report(
            probe=probe,
            model_cfg=model_cfg,
            gate_status="DOWNLOADED_OFFICIAL_TASKS" if official_attested else "FAIL_CLOSED_DOWNLOAD_REQUIRES_REMOTE_HF",
            revision=args.revision,
            requested_count=len(requested_ids),
            download_info=dl_info,
            provenance=report_provenance,
            official_source_attested=official_attested,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0 if official_attested else 4

    if not model_cfg["api_key_configured"]:
        report = build_status_report(
            probe=probe,
            model_cfg=model_cfg,
            gate_status="FAIL_CLOSED_MODEL_KEY_MISSING",
            revision=args.revision,
            requested_count=len(requested_ids),
            download_info=dl_info,
            provenance=report_provenance,
            official_source_attested=official_attested,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(
            f"FAIL_CLOSED: Configure MODEL_PROXY_URL/MODEL_PROXY_KEY, GEMINI_API_KEY, or OPENAI_API_KEY for {model_cfg['model_api']}.",
            file=sys.stderr,
        )
        return 3

    if args.artifacts_dir is not None:
        run_artifacts_dir = args.artifacts_dir
    else:
        base_art = REPO_ROOT / "artifacts"
        base_art.mkdir(parents=True, exist_ok=True)
        run_artifacts_dir = pathlib.Path(
            tempfile.mkdtemp(prefix=f"run_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_", dir=base_art)
        )
    os.environ["MODEL_NAME"] = model_cfg["model_name"]
    task_results = asyncio.run(
        evaluate_official_tasks(
            tasks_dir=tasks_dir,
            ref_manifest=ref_manifest,
            requested_ids=requested_ids,
            artifacts_dir=run_artifacts_dir,
            timeout_override_sec=args.timeout_sec if args.timeout_sec > 0 else None,
        )
    )
    has_failures = any(r.get("status") not in ("ATTEMPTED", "COMPLETED") for r in task_results)
    report = build_status_report(
        probe=probe,
        model_cfg=model_cfg,
        gate_status="EVALUATED_WITH_ERRORS" if has_failures else "EVALUATED_ZERO_DOCKER_LOCAL_EXECUTION",
        revision=args.revision,
        requested_count=len(requested_ids),
        download_info=dl_info,
        task_results=task_results,
        artifacts_dir=run_artifacts_dir,
        provenance=report_provenance,
        official_source_attested=official_attested,
    )
    out_path = args.out or (REPO_ROOT / "results" / "official_ple_dev_eval.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 4 if has_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

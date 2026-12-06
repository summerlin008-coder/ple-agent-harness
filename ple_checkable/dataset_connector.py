"""Dataset connector for Kaggle PLE, HuggingFace gated dev set, and Public Verification Suite."""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

COMPETITION_SLUG = "physical-engineerings-last-exam"
HF_DATASET_REPO = "google/physical-engineerings-last-exam"
OFFICIAL_PLE_TASKS_REVISION = "b3857a3fea39a695e18f845d4a88f29442e96e75"
HF_DATASET_URL = f"https://huggingface.co/datasets/{HF_DATASET_REPO}"
HF_API_BASE = f"https://huggingface.co/api/datasets/{HF_DATASET_REPO}"
KAGGLE_COMPETITION_URL = f"https://www.kaggle.com/competitions/{COMPETITION_SLUG}"

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_PUBLIC_SUITE = REPO_ROOT / "benchmarks" / "public_engineering_suite.json"
DEFAULT_OFFICIAL_REF = REPO_ROOT / "benchmarks" / "official_ple_dev_reference.json"
DEFAULT_SUBMISSION_YAML = REPO_ROOT / "submission.yaml"
DEFAULT_WORKSPACE_HF_ENV = REPO_ROOT.parent / ".secrets" / "hf.env"


def _parse_env_file(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        cleaned = v.strip().strip('"').strip("'")
        if cleaned:
            values[k.strip()] = cleaned
    return values


def resolve_hf_token(env_file: pathlib.Path | None = None) -> tuple[str, str]:
    """Resolves Hugging Face read token from env, .secrets/hf.env, or ~/.cache/huggingface/token.

    Never synthesizes or bypasses credentials. Returns `(token, source_label)`.
    """
    for env_key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val, f"env:{env_key}"

    candidate_env_files: list[tuple[pathlib.Path, str]] = []
    if env_file is not None:
        candidate_env_files.append((env_file, f"env_file:{env_file.name}"))
    candidate_env_files.append((DEFAULT_WORKSPACE_HF_ENV, "workspace:.secrets/hf.env"))
    for p, label in candidate_env_files:
        parsed = _parse_env_file(p)
        for env_key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
            if parsed.get(env_key):
                return parsed[env_key], label

    for cache_path, label in (
        (pathlib.Path.home() / ".cache" / "huggingface" / "token", "cache:~/.cache/huggingface/token"),
        (pathlib.Path.home() / ".huggingface" / "token", "cache:~/.huggingface/token"),
    ):
        if cache_path.is_file():
            tok = cache_path.read_text(encoding="utf-8", errors="ignore").strip()
            if tok:
                return tok, label

    return "", "missing"


def resolve_model_endpoint(env_file: pathlib.Path | None = None) -> dict[str, Any]:
    """Resolves configured `google-cloud/gemini-4-neon` or OpenAI-compatible evaluation endpoint."""
    env_map = dict(os.environ)
    if env_file is not None:
        for k, v in _parse_env_file(env_file).items():
            env_map.setdefault(k, v)

    model_api = env_map.get("MODEL_API", "").strip()
    if not model_api and DEFAULT_SUBMISSION_YAML.is_file():
        for line in DEFAULT_SUBMISSION_YAML.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("model_api:"):
                model_api = line.split(":", 1)[1].strip().strip('"').strip("'")
                break
    model_api = model_api or "google-cloud/gemini-4-neon"
    model_name = env_map.get("MODEL_NAME", "").strip() or model_api.split("/", 1)[-1]

    proxy_url = env_map.get("MODEL_PROXY_URL", "").strip()
    proxy_key = env_map.get("MODEL_PROXY_KEY", "").strip()
    gemini_url = env_map.get("GOOGLE_GEMINI_BASE_URL", "").strip()
    gemini_key = env_map.get("GEMINI_API_KEY", "").strip()
    model_base = env_map.get("MODEL_BASE_URL", "").strip()
    model_key = env_map.get("MODEL_API_KEY", "").strip()
    openai_url = env_map.get("OPENAI_BASE_URL", "").strip()
    openai_key = env_map.get("OPENAI_API_KEY", "").strip()

    if openai_key:
        provider, base_url, api_key = "openai_compatible", (openai_url or "https://api.openai.com/v1"), openai_key
    elif model_base and model_key:
        provider, base_url, api_key = "model_base_url", model_base, model_key
    elif proxy_url and proxy_key:
        raw_proxy = proxy_url.rstrip("/")
        provider, base_url, api_key = "vertex_model_proxy", (raw_proxy if raw_proxy.endswith("/v1") else f"{raw_proxy}/v1"), proxy_key
    elif gemini_key:
        raw_gem = (gemini_url or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
        base_url = raw_gem if "openai" in raw_gem else f"{raw_gem}/openai"
        provider, api_key = "gemini_api_key", gemini_key
    else:
        provider = "unconfigured"
        base_url = proxy_url or openai_url or "http://localhost:4000/v1"
        api_key = ""

    return {
        "model_api": model_api,
        "model_name": model_name,
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "api_key_configured": bool(api_key),
    }


def load_public_verification_suite(path: pathlib.Path | None = None) -> dict[str, Any]:
    """Loads the local public physical-engineering verification suite."""
    target = path or DEFAULT_PUBLIC_SUITE
    return json.loads(target.read_text(encoding="utf-8"))


def load_official_dev_reference(path: pathlib.Path | None = None) -> dict[str, Any]:
    """Loads the official public PLE dev metadata & pi-opus template reference."""
    target = path or DEFAULT_OFFICIAL_REF
    return json.loads(target.read_text(encoding="utf-8"))


def _is_exact_hf_token_origin(url: str) -> bool:
    """Binds bearer credentials strictly to exact `https://huggingface.co` or `https://hf.co` origin."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and host in ("huggingface.co", "hf.co")
        and parsed.port in (None, 443)
    )


def _is_trusted_hf_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and parsed.port in (None, 443)
        and (
            host == "huggingface.co"
            or host.endswith(".huggingface.co")
            or host == "hf.co"
            or host.endswith(".hf.co")
        )
    )


class _SafeHFRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Requires HTTPS redirects and strips bearer tokens outside exact HF API origins."""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> urllib.request.Request | None:
        parsed_new = urllib.parse.urlparse(newurl)
        if parsed_new.scheme != "https" or not parsed_new.hostname:
            raise urllib.error.URLError(f"Refusing non-HTTPS redirect from Hugging Face: {newurl!r}")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and not _is_exact_hf_token_origin(newurl):
            new_req.headers.pop("Authorization", None)
            new_req.unredirected_hdrs.pop("Authorization", None)
        return new_req


_HF_OPENER = urllib.request.build_opener(_SafeHFRedirectHandler())


def _hf_urlopen(req: urllib.request.Request, *, timeout: float) -> Any:
    return _HF_OPENER.open(req, timeout=timeout)


def probe_dataset_access(
    env_file: pathlib.Path | None = None,
    revision: str = OFFICIAL_PLE_TASKS_REVISION,
) -> dict[str, Any]:
    """Checks local availability of Docker, Kaggle CLI, HuggingFace token, model endpoint, and gated endpoint."""
    docker_bin = shutil.which("docker")
    kaggle_bin = shutil.which("kaggle")
    hf_bin = shutil.which("hf") or shutil.which("huggingface-cli")
    hf_token, hf_token_source = resolve_hf_token(env_file)
    hf_token_set = bool(hf_token)
    model_cfg = resolve_model_endpoint(env_file)

    kaggle_json = pathlib.Path.home() / ".kaggle" / "kaggle.json"
    kaggle_auth = kaggle_json.exists() or bool(
        os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY")
    )

    hf_http_status: int | None = None
    hf_probe_error = ""
    try:
        req = urllib.request.Request(
            f"{HF_DATASET_URL}/resolve/{urllib.parse.quote(revision)}/eval.yaml",
            method="HEAD",
            headers={"Authorization": f"Bearer {hf_token}"} if hf_token_set else {},
        )
        with _hf_urlopen(req, timeout=8) as resp:
            hf_http_status = resp.status
    except urllib.error.HTTPError as exc:
        hf_http_status = exc.code
        hf_probe_error = f"HTTP {exc.code} {exc.reason}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        hf_http_status = None
        hf_probe_error = str(exc)

    return {
        "competition_slug": COMPETITION_SLUG,
        "kaggle_url": KAGGLE_COMPETITION_URL,
        "hf_dataset_repo": HF_DATASET_REPO,
        "hf_dataset_url": HF_DATASET_URL,
        "tasks_revision": revision,
        "docker_installed": docker_bin is not None,
        "kaggle_cli_installed": kaggle_bin is not None,
        "kaggle_auth_configured": kaggle_auth,
        "hf_cli_installed": hf_bin is not None,
        "hf_token_configured": hf_token_set,
        "hf_token_source": hf_token_source,
        "hf_gated_eval_yaml_http_status": hf_http_status,
        "hf_probe_error": hf_probe_error,
        "official_dev_set_accessible_now": hf_http_status in (200, 302),
        "zero_docker_evaluator": "scripts/eval_official_ple_dev.py",
        "kaggle_notebook": "notebooks/ple_stage1_kaggle_eval.ipynb",
        "model_endpoint": {
            "model_api": model_cfg["model_api"],
            "model_name": model_cfg["model_name"],
            "provider": model_cfg["provider"],
            "api_key_configured": model_cfg["api_key_configured"],
            "auth_check_mode": "config_key_only",
        },
        "human_takeover_command": (
            f"1) Accept dataset terms at {HF_DATASET_URL} & export HF_TOKEN=<token> (or save to ../.secrets/hf.env); "
            f"2) Zero-Docker local eval: .venv/bin/python scripts/eval_official_ple_dev.py --out results/official_ple_dev_eval.json; "
            f"3) Or run notebooks/ple_stage1_kaggle_eval.ipynb in Kaggle, or Docker+Harbor `uv run python eval/run.py ../ple-agent-harness`."
        ),
    }


def _hf_get_json_paginated(url: str, token: str, timeout_sec: float = 20.0) -> list[Any]:
    """Fetches Hugging Face Hub tree JSON fail-closed against origin drift, malformed pages, and loops."""
    items: list[Any] = []
    next_url: str | None = url
    seen: set[str] = set()
    while next_url:
        if next_url in seen:
            raise ValueError(f"Cyclic Hugging Face pagination URL rejected: {next_url!r}")
        if not _is_exact_hf_token_origin(next_url):
            raise ValueError(f"Refusing to send HF_TOKEN to untrusted non-HF origin: {next_url!r}")
        seen.add(next_url)
        req = urllib.request.Request(
            next_url,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with _hf_urlopen(req, timeout=timeout_sec) as resp:
            page = json.loads(resp.read().decode("utf-8"))
            if not isinstance(page, list):
                raise ValueError(f"Expected JSON list page from Hugging Face Tree API, got {type(page).__name__}")
            items.extend(page)
            link = resp.headers.get("Link") or ""
            nxt = None
            for part in link.split(","):
                rel_m = re.search(r'(?:;|^)\s*rel\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s,;]+))', part, re.I)
                rel_val = (rel_m.group(1) or rel_m.group(2) or rel_m.group(3) or "").lower() if rel_m else ""
                if "next" in rel_val.split():
                    target_m = re.match(r'^\s*<([^>\s]+)>\s*(?:;.*)?$', part)
                    if not target_m:
                        raise ValueError(f"Malformed pagination Link header for rel=next: {part!r}")
                    nxt = urllib.parse.urljoin(next_url, target_m.group(1))
                    break
            next_url = nxt
    return items


def _safe_rel_path(rel_path: str, base_dir: pathlib.Path) -> pathlib.Path:
    rel = pathlib.PurePosixPath(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"Unsafe Hugging Face archive path rejected: {rel_path!r}")
    target = (base_dir / pathlib.Path(*rel.parts)).resolve()
    resolved_base = base_dir.resolve()
    if target != resolved_base and resolved_base not in target.parents:
        raise ValueError(f"Path traversal rejected: {rel_path!r}")
    return target


def _check_no_symlinks_to(raw_path: pathlib.Path, *, stop_at: pathlib.Path | None = None) -> None:
    """Rejects symlinks on `raw_path` BEFORE `.resolve()` follows targets."""
    if raw_path.is_symlink():
        raise ValueError(f"Symlink destination rejected before resolution: {raw_path}")
    cur = raw_path
    stop_res = stop_at.resolve() if stop_at is not None else None
    while cur != cur.parent:
        if cur.is_symlink():
            raise ValueError(f"Symlink ancestor rejected before resolution: {cur}")
        if stop_res is not None and not cur.is_symlink() and cur.resolve() == stop_res:
            break
        cur = cur.parent


def _validate_downloaded_tasks(
    tasks_root: pathlib.Path,
    selected: list[str],
    expected_files_by_task: dict[str, set[str]] | None = None,
) -> tuple[list[str], list[str]]:
    if not tasks_root.is_dir() or tasks_root.is_symlink():
        return [], list(selected)
    present_dirs = {p.name: p for p in tasks_root.iterdir() if p.is_dir() and not p.is_symlink()}
    if selected:
        candidates = selected
    elif expected_files_by_task is not None:
        candidates = sorted(set(present_dirs.keys()) | set(expected_files_by_task.keys()))
    else:
        candidates = sorted(present_dirs.keys())
    valid: list[str] = []
    missing: list[str] = []
    for tid in candidates:
        tdir = present_dirs.get(tid)
        if tdir is None or not (tdir / "instruction.md").is_file() or (tdir / "instruction.md").is_symlink():
            missing.append(tid)
            continue
        has_symlink = any(p.is_symlink() for p in tdir.rglob("*"))
        if has_symlink:
            missing.append(tid)
            continue
        if expected_files_by_task is not None:
            exp_files = expected_files_by_task.get(tid) or set()
            if not exp_files:
                missing.append(tid)
                continue
            ok_inventory = True
            for rpath in exp_files:
                # rpath starts with tasks/<tid>/...
                sub_rel = pathlib.Path(*pathlib.PurePosixPath(rpath).parts[2:])
                fp = tdir / sub_rel
                if not fp.is_file() or fp.is_symlink():
                    ok_inventory = False
                    break
            if not ok_inventory:
                missing.append(tid)
                continue
        valid.append(tid)
    return valid, missing


def _publish_verified_tasks_generation(
    stage_tasks: pathlib.Path,
    gen_root: pathlib.Path,
    cache_base: pathlib.Path,
    valid_ids: list[str],
    revision: str,
) -> pathlib.Path:
    """Publishes an immutable, complete generation tree without mutating sibling live task directories."""
    _check_no_symlinks_to(cache_base)
    _check_no_symlinks_to(gen_root, stop_at=cache_base)
    cache_res = cache_base.resolve()
    gen_res = gen_root.resolve()
    if cache_res not in gen_res.parents:
        raise ValueError(f"Generation directory escapes cache root: {gen_root}")
    stage_gen_root = cache_res / f".pub_{gen_root.name}_{uuid.uuid4().hex[:6]}"
    if stage_gen_root.is_symlink():
        raise ValueError(f"Symlink staging publish path rejected: {stage_gen_root}")
    stage_gen_root.mkdir(parents=True, exist_ok=True)
    try:
        tasks_out = stage_gen_root / "tasks"
        shutil.move(str(stage_tasks), str(tasks_out))
        manifest = {
            "revision": revision,
            "task_count": len(valid_ids),
            "task_ids": list(valid_ids),
        }
        (stage_gen_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.replace(stage_gen_root, gen_res)
    except Exception:
        shutil.rmtree(stage_gen_root, ignore_errors=True)
        raise
    return gen_res / "tasks"


def download_official_ple_dev_tasks(
    dest_dir: pathlib.Path,
    *,
    token: str = "",
    task_ids: list[str] | None = None,
    revision: str = OFFICIAL_PLE_TASKS_REVISION,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    """Downloads official `google/physical-engineerings-last-exam` tasks into an immutable generation directory.

    Pins `revision` to the official dev commit by default, checks symlinks BEFORE resolving paths,
    validates complete task inventories, and fails closed when `token` is missing or HTTP errors occur.
    """
    tok = token.strip()
    if not tok:
        return {
            "ok": False,
            "status": "FAIL_CLOSED_AUTH_REQUIRED",
            "http_status": 401,
            "revision": revision,
            "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
            "tasks_downloaded": 0,
            "missing_tasks": list(task_ids or []),
            "reason": (
                f"HF_TOKEN is missing; refusing to bypass gated {HF_DATASET_REPO} "
                "or fabricate official 29/29 Dev scores."
            ),
        }

    _check_no_symlinks_to(dest_dir)
    dest_dir_res = dest_dir.resolve()
    dest_dir_res.mkdir(parents=True, exist_ok=True)
    selected = sorted(dict.fromkeys(task_ids or []))
    safe_rev = re.sub(r"[^A-Za-z0-9._-]", "_", revision)[:32] or "pinned"
    gen_name = f"rev_{safe_rev}_gen_{uuid.uuid4().hex[:10]}"
    gen_raw = dest_dir_res / gen_name
    stage_raw = dest_dir_res / f".stage_{safe_rev}_{uuid.uuid4().hex[:8]}"
    _check_no_symlinks_to(gen_raw, stop_at=dest_dir_res)
    _check_no_symlinks_to(stage_raw, stop_at=dest_dir_res)
    stage_root = stage_raw.resolve()
    if dest_dir_res not in stage_root.parents:
        raise ValueError(f"Staging directory escapes cache root: {stage_raw}")
    stage_root.mkdir(parents=True, exist_ok=True)
    try:
        tree_url = f"{HF_API_BASE}/tree/{urllib.parse.quote(revision)}/tasks?recursive=true"
        expected_files_by_task: dict[str, set[str]] = {}
        try:
            import huggingface_hub  # type: ignore[import-not-found]

            entries = _hf_get_json_paginated(tree_url, tok, timeout_sec=timeout_sec)
            selected_set = set(selected)
            for item in entries:
                if not isinstance(item, dict) or item.get("type") != "file":
                    continue
                rpath = str(item.get("path") or "")
                parts = pathlib.PurePosixPath(rpath).parts
                if len(parts) >= 3 and parts[0] == "tasks":
                    tid = parts[1]
                    if not selected_set or tid in selected_set:
                        expected_files_by_task.setdefault(tid, set()).add(rpath)

            allow = [f"tasks/{tid}/**" for tid in selected] if selected else ["tasks/**", "eval.yaml"]
            huggingface_hub.snapshot_download(
                repo_id=HF_DATASET_REPO,
                repo_type="dataset",
                revision=revision,
                token=tok,
                local_dir=str(stage_root),
                allow_patterns=allow,
            )
            valid_ids, missing = _validate_downloaded_tasks(
                stage_root / "tasks",
                selected,
                expected_files_by_task=expected_files_by_task,
            )
            gen_tasks: pathlib.Path | None = None
            if valid_ids and not missing:
                gen_tasks = _publish_verified_tasks_generation(
                    stage_root / "tasks", gen_raw, dest_dir_res, valid_ids, revision
                )
            ok = gen_tasks is not None
            return {
                "ok": ok,
                "status": "DOWNLOADED_VIA_HF_HUB" if ok else "FAIL_CLOSED_INCOMPLETE_DOWNLOAD",
                "http_status": 200,
                "revision": revision,
                "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
                "dest_dir": str(gen_raw) if ok else "",
                "tasks_dir": str(gen_tasks) if gen_tasks is not None else "",
                "tasks_downloaded": len(valid_ids) if ok else 0,
                "missing_tasks": missing,
                "task_ids": valid_ids if ok else [],
            }
        except ImportError:
            pass
        except Exception as exc:  # pragma: no cover - network/hub error
            code = getattr(getattr(exc, "response", None), "status_code", None)
            return {
                "ok": False,
                "status": "FAIL_CLOSED_DOWNLOAD_ERROR",
                "http_status": code,
                "revision": revision,
                "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
                "tasks_downloaded": 0,
                "missing_tasks": selected,
                "reason": f"{type(exc).__name__}: {exc}",
            }

        # Zero-dependency fallback via paginated Hugging Face Tree API + complete inventory verification
        try:
            entries = _hf_get_json_paginated(tree_url, tok, timeout_sec=timeout_sec)
            files_downloaded = 0
            selected_set = set(selected)
            expected_files_by_task: dict[str, set[str]] = {}
            for item in entries:
                if not isinstance(item, dict) or item.get("type") != "file":
                    continue
                rpath = str(item.get("path") or "")
                parts = pathlib.PurePosixPath(rpath).parts
                if len(parts) < 3 or parts[0] != "tasks":
                    continue
                tid = parts[1]
                if selected_set and tid not in selected_set:
                    continue
                expected_files_by_task.setdefault(tid, set()).add(rpath)
                out_file = _safe_rel_path(rpath, stage_root)
                out_file.parent.mkdir(parents=True, exist_ok=True)
                file_url = f"{HF_DATASET_URL}/resolve/{urllib.parse.quote(revision)}/{urllib.parse.quote(rpath)}"
                if not _is_exact_hf_token_origin(file_url):
                    raise ValueError(f"Untrusted file download URL rejected: {file_url!r}")
                req = urllib.request.Request(file_url, headers={"Authorization": f"Bearer {tok}"})
                with _hf_urlopen(req, timeout=timeout_sec) as resp:
                    out_file.write_bytes(resp.read())
                files_downloaded += 1

            valid_ids, missing = _validate_downloaded_tasks(
                stage_root / "tasks",
                selected,
                expected_files_by_task=expected_files_by_task,
            )
            ok = len(valid_ids) > 0 and len(missing) == 0
            gen_tasks = None
            if ok:
                gen_tasks = _publish_verified_tasks_generation(
                    stage_root / "tasks", gen_raw, dest_dir_res, valid_ids, revision
                )
            return {
                "ok": ok and gen_tasks is not None,
                "status": "DOWNLOADED_VIA_HF_API" if (ok and gen_tasks is not None) else "FAIL_CLOSED_INCOMPLETE_DOWNLOAD",
                "http_status": 200,
                "revision": revision,
                "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
                "dest_dir": str(gen_raw) if gen_tasks is not None else "",
                "tasks_dir": str(gen_tasks) if gen_tasks is not None else "",
                "tasks_downloaded": len(valid_ids) if gen_tasks is not None else 0,
                "files_downloaded": files_downloaded,
                "missing_tasks": missing,
                "task_ids": valid_ids if gen_tasks is not None else [],
            }
        except urllib.error.HTTPError as exc:
            return {
                "ok": False,
                "status": "FAIL_CLOSED_AUTH_REQUIRED" if exc.code in (401, 403) else "FAIL_CLOSED_HTTP_ERROR",
                "http_status": exc.code,
                "revision": revision,
                "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
                "tasks_downloaded": 0,
                "missing_tasks": selected,
                "reason": f"Hugging Face HTTP {exc.code} {exc.reason} on {HF_DATASET_REPO}",
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return {
                "ok": False,
                "status": "FAIL_CLOSED_NETWORK_ERROR",
                "http_status": None,
                "revision": revision,
                "exact_official_revision": revision == OFFICIAL_PLE_TASKS_REVISION,
                "tasks_downloaded": 0,
                "missing_tasks": selected,
                "reason": f"{type(exc).__name__}: {exc}",
            }
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)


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

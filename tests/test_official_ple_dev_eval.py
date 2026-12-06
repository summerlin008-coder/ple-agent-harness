"""Tests for zero-Docker HF official PLE dev evaluator and Kaggle Stage 1 notebook."""

from __future__ import annotations

import ast
import json
import pathlib
from types import SimpleNamespace

import pytest

from ple_checkable.dataset_connector import (
    _safe_rel_path,
    download_official_ple_dev_tasks,
    resolve_hf_token,
)
from scripts.eval_official_ple_dev import (
    LocalTaskSession,
    evaluate_official_tasks,
    main as eval_main,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_resolve_hf_token_precedence_and_fail_closed(tmp_path, monkeypatch):
    for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)

    # 1. Missing token everywhere -> fail-closed empty
    import ple_checkable.dataset_connector as dc

    monkeypatch.setattr(dc, "DEFAULT_WORKSPACE_HF_ENV", tmp_path / "missing_hf.env")
    tok, src = resolve_hf_token()
    assert tok == "" and src == "missing"

    # 2. ~/.cache/huggingface/token discovery
    cache_tok = tmp_path / ".cache" / "huggingface" / "token"
    cache_tok.parent.mkdir(parents=True)
    cache_tok.write_text("hf_cached_dummy_value_not_real\n", encoding="utf-8")
    tok2, src2 = resolve_hf_token()
    assert tok2 == "hf_cached_dummy_value_not_real" and "cache:" in src2

    # 3. .secrets/hf.env takes precedence over cache
    sec_env = tmp_path / "hf.env"
    sec_env.write_text('HF_TOKEN="hf_secret_file_dummy"\n', encoding="utf-8")
    monkeypatch.setattr(dc, "DEFAULT_WORKSPACE_HF_ENV", sec_env)
    tok3, src3 = resolve_hf_token()
    assert tok3 == "hf_secret_file_dummy" and src3 == "workspace:.secrets/hf.env"

    # 4. Explicit HF_TOKEN env overrides all files
    monkeypatch.setenv("HF_TOKEN", "hf_env_override_dummy")
    tok4, src4 = resolve_hf_token()
    assert tok4 == "hf_env_override_dummy" and src4 == "env:HF_TOKEN"


def test_download_official_ple_dev_tasks_fails_closed_without_token(tmp_path):
    res = download_official_ple_dev_tasks(tmp_path, token="")
    assert res["ok"] is False
    assert res["status"] == "FAIL_CLOSED_AUTH_REQUIRED"
    assert res["tasks_downloaded"] == 0
    with pytest.raises(ValueError):
        _safe_rel_path("../../etc/passwd", tmp_path)


def test_eval_official_check_only_fails_closed_without_hf_token(tmp_path, monkeypatch):
    for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    import ple_checkable.dataset_connector as dc

    monkeypatch.setattr(dc, "DEFAULT_WORKSPACE_HF_ENV", tmp_path / "no_hf.env")
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        dc,
        "probe_dataset_access",
        lambda env_file=None, revision="": {
            "competition_slug": "physical-engineerings-last-exam",
            "kaggle_url": "https://www.kaggle.com/competitions/physical-engineerings-last-exam",
            "hf_dataset_repo": "google/physical-engineerings-last-exam",
            "hf_dataset_url": "https://huggingface.co/datasets/google/physical-engineerings-last-exam",
            "docker_installed": False,
            "kaggle_cli_installed": False,
            "kaggle_auth_configured": False,
            "hf_cli_installed": False,
            "hf_token_configured": False,
            "hf_token_source": "missing",
            "hf_gated_eval_yaml_http_status": 401,
            "hf_probe_error": "HTTP 401 Unauthorized",
            "official_dev_set_accessible_now": False,
            "human_takeover_command": "",
        },
    )
    out_json = tmp_path / "gate.json"
    rc = eval_main(["--check-only", "--out", str(out_json)])
    assert rc == 2
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["provenance"] == "OFFICIAL_PLE_DEV_EVAL"
    assert data["gate_status"] == "FAIL_CLOSED_AUTH_REQUIRED"
    assert data["official_dev_tasks_evaluated"] == 0
    assert data["official_mean_reward"] is None


@pytest.mark.asyncio
async def test_local_zero_docker_task_runner_isolates_tests_and_exports_artifacts(tmp_path, monkeypatch):
    import ple_checkable.ple_container_adapter as pca

    # Build a realistic HF task folder layout with isolated `tests/` that MUST NOT leak to workdir
    tasks_dir = tmp_path / "hf_tasks"
    t1 = tasks_dir / "data-hall-mep-routing"
    (t1 / "environment" / "app" / "files" / "dc_model__hall_seed000_d000__mep_routing" / "output").mkdir(parents=True)
    (t1 / "environment" / "input_notes.txt").write_text("Clearance >= 0.15m", encoding="utf-8")
    (t1 / "tests").mkdir()
    (t1 / "tests" / "secret_grader.py").write_text("SECRET_ORACLE = 1", encoding="utf-8")
    (t1 / "task.toml").write_text('[agent]\ntimeout_sec = 300\n', encoding="utf-8")
    (t1 / "instruction.md").write_text(
        "Route MEP boxes cleanly and write /app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py",
        encoding="utf-8",
    )

    artifacts_dir = tmp_path / "artifacts"
    seen_tests_leaked = []

    async def fake_solve(session: LocalTaskSession) -> str:
        # Verify tests/ is NOT copied into workdir, while environment/ assets ARE present
        wd = pathlib.Path(session.workdir)
        seen_tests_leaked.append((wd / "tests").exists() or (wd / "secret_grader.py").exists())
        assert (wd / "input_notes.txt").is_file()
        await session.write_file(
            "/app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py",
            "print('routed')\n",
        )
        session.verified_passed = True
        await session.usage("gemini-4-neon", 120, 45, 0)
        return "Completed routing deliverable."

    import scripts.eval_official_ple_dev as eop

    monkeypatch.setattr(eop, "solve_container_task", fake_solve)
    ref = {
        "tasks": [
            {
                "id": "data-hall-mep-routing",
                "domain": "Mechanical engineering",
                "grading": "checks",
                "time_limit_min": 360,
                "deliverables": ["/app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py"],
                "pi_opus_reference_reward": 0.0,
            }
        ]
    }
    res = await evaluate_official_tasks(
        tasks_dir=tasks_dir,
        ref_manifest=ref,
        requested_ids=["data-hall-mep-routing"],
        artifacts_dir=artifacts_dir,
    )
    assert seen_tests_leaked == [False]
    assert len(res) == 1
    assert res[0]["status"] == "ATTEMPTED"
    assert res[0]["internal_verification_status"] == "verified_local"
    assert res[0]["model_calls"] == 1
    exported_file = (
        artifacts_dir
        / "data-hall-mep-routing"
        / "files"
        / "app"
        / "files"
        / "dc_model__hall_seed000_d000__mep_routing"
        / "output"
        / "solution.py"
    )
    assert exported_file.is_file()
    import hashlib
    expected_sha = hashlib.sha256(exported_file.read_bytes()).hexdigest()
    assert res[0]["artifact_sha256"]["/app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py"] == expected_sha
    assert (artifacts_dir / "data-hall-mep-routing" / "final_message.md").read_text(encoding="utf-8") == "Completed routing deliverable."
    assert pca._active_model_name() == "gemini-4-neon"


@pytest.mark.asyncio
async def test_local_task_session_strips_secrets_and_fail_closed_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_leak_test")
    monkeypatch.setenv("OPENAI_API_KEY", "sk_leak_test")
    monkeypatch.setenv("GEMINI_API_KEY", "gm_leak_test")
    sess = LocalTaskSession(task_id="t1", instruction="hi", workdir=tmp_path)
    out = await sess.exec("python3 -c \"import os; print([k for k in os.environ if k in ('HF_TOKEN','OPENAI_API_KEY','GEMINI_API_KEY')])\"")
    assert out["exit_code"] == 0
    assert out["output"].strip() == "[]"

    # Missing requested local task ID fails closed with exit code 4
    empty_dir = tmp_path / "empty_tasks"
    empty_dir.mkdir()
    assert eval_main(["--tasks-dir", str(empty_dir), "--tasks", "nonexistent-task"]) == 4

    # --download-only fails closed (exit 2) when HF download fails
    import scripts.eval_official_ple_dev as eop

    monkeypatch.setattr(eop, "download_official_ple_dev_tasks", lambda *a, **kw: {"ok": False, "status": "FAIL_CLOSED_AUTH_REQUIRED"})
    monkeypatch.setattr(
        eop,
        "probe_dataset_access",
        lambda env_file=None, revision="": {
            "competition_slug": "physical-engineerings-last-exam",
            "kaggle_url": "https://www.kaggle.com/competitions/physical-engineerings-last-exam",
            "hf_dataset_repo": "google/physical-engineerings-last-exam",
            "hf_dataset_url": "https://huggingface.co/datasets/google/physical-engineerings-last-exam",
            "docker_installed": False,
            "kaggle_cli_installed": False,
            "kaggle_auth_configured": False,
            "hf_cli_installed": False,
            "hf_token_configured": False,
            "hf_token_source": "missing",
            "hf_gated_eval_yaml_http_status": 401,
            "hf_probe_error": "HTTP 401 Unauthorized",
            "official_dev_set_accessible_now": False,
            "human_takeover_command": "",
        },
    )
    assert eval_main(["--download-only"]) == 2

    # Unverified best-effort message does not count as internally_verified
    tdir = empty_dir / "data-hall-mep-routing"
    (tdir / "environment").mkdir(parents=True)
    (tdir / "instruction.md").write_text("do work", encoding="utf-8")

    async def fake_unverified(session):
        return "Partial summary.\n\n[Verification Status: best_effort_unverified; error=no_committed_snapshot]"

    monkeypatch.setattr(eop, "solve_container_task", fake_unverified)
    res_unv = await evaluate_official_tasks(
        tasks_dir=empty_dir,
        ref_manifest={"tasks": [{"id": "data-hall-mep-routing"}]},
        requested_ids=["data-hall-mep-routing"],
        artifacts_dir=tmp_path / "art2",
    )
    assert res_unv[0]["internal_verification_status"] == "best_effort_unverified"
    rep = eop.build_status_report(
        probe=eop.probe_dataset_access(),
        model_cfg={"model_api": "google-cloud/gemini-4-neon", "model_name": "gemini-4-neon", "provider": "test", "base_url": "", "api_key_configured": True, "auth_source": "test", "reasoning_effort": "medium"},
        gate_status="EVALUATED_ZERO_DOCKER_LOCAL_EXECUTION",
        revision="main",
        requested_count=1,
        download_info={"ok": True, "tasks_downloaded": 1},
        task_results=res_unv,
    )
    assert rep["attempted_count"] == 1
    assert rep["internally_verified_count"] == 0
    assert rep["officially_graded_count"] == 0


@pytest.mark.asyncio
async def test_round3_unattested_local_provenance_contained_artifacts_untrusted_pagination_and_empty_exc(tmp_path, monkeypatch):
    import urllib.error
    import ple_checkable.dataset_connector as dc
    import scripts.eval_official_ple_dev as eop

    # 1. Pagination refuses sending HF bearer token to untrusted URL
    class FakeResp:
        headers = {"Link": '<https://evil.example.com/steal>; rel="next"'}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self):
            return b"[]"

    monkeypatch.setattr(dc, "_hf_urlopen", lambda req, timeout=20.0: FakeResp())
    with pytest.raises(ValueError, match="untrusted"):
        dc._hf_get_json_paginated("https://huggingface.co/api/datasets/google/physical-engineerings-last-exam/tree/main", "hf_secret")

    # 1b. Redirect handler strips Authorization header before following cross-origin redirects
    import urllib.request
    handler = dc._SafeHFRedirectHandler()
    orig_req = urllib.request.Request(
        "https://huggingface.co/datasets/google/physical-engineerings-last-exam/resolve/main/a.txt",
        headers={"Authorization": "Bearer hf_secret"},
    )
    red_ext = handler.redirect_request(orig_req, None, 302, "Found", {}, "https://s3.amazonaws.com/signed-bucket/a.txt")
    assert red_ext is not None
    assert "Authorization" not in red_ext.headers and "Authorization" not in red_ext.unredirected_hdrs

    # 2. Staged artifact export wipes stale files, rejects `..`, and never uses wrong-dir basename fallback
    wd = tmp_path / "wd"
    wd.mkdir()
    (wd / "wrong_dir").mkdir()
    (wd / "wrong_dir" / "solution.py").write_text("WRONG", encoding="utf-8")
    art = tmp_path / "artifacts"
    stale_dir = art / "data-hall-mep-routing" / "files"
    stale_dir.mkdir(parents=True)
    (stale_dir / "stale.txt").write_text("OLD", encoding="utf-8")

    exported, _ = eop._export_task_artifacts(
        "data-hall-mep-routing",
        wd,
        art,
        "done",
        ["/app/output/solution.py", "../escape.txt"],
    )
    assert exported == []
    assert not (stale_dir / "stale.txt").exists()

    # 3. _seed_workspace_from_task rejects symlinks & prunes nested tests/
    t_nest = tmp_path / "nest_task"
    (t_nest / "environment" / "sub" / "tests").mkdir(parents=True)
    (t_nest / "environment" / "sub" / "tests" / "leak.py").write_text("LEAK", encoding="utf-8")
    (t_nest / "environment" / "sub" / "good.txt").write_text("OK", encoding="utf-8")
    out_wd = tmp_path / "out_wd"
    eop._seed_workspace_from_task(t_nest, out_wd)
    assert (out_wd / "sub" / "good.txt").is_file()
    assert not (out_wd / "sub" / "tests").exists()

    (t_nest / "environment" / "bad_link").symlink_to(out_wd / "sub" / "good.txt")
    with pytest.raises(ValueError, match="Symlink"):
        eop._seed_workspace_from_task(t_nest, tmp_path / "out_wd2")

    # 4. Empty exception message still marks ERROR (never verified_local!)
    t_err = tmp_path / "err_tasks" / "data-hall-mep-routing"
    (t_err / "environment").mkdir(parents=True)
    (t_err / "instruction.md").write_text("ok", encoding="utf-8")

    async def boom_empty(session):
        raise RuntimeError("")

    monkeypatch.setattr(eop, "solve_container_task", boom_empty)
    res_err = await evaluate_official_tasks(
        tasks_dir=tmp_path / "err_tasks",
        ref_manifest={"tasks": [{"id": "data-hall-mep-routing"}]},
        requested_ids=["data-hall-mep-routing"],
        artifacts_dir=tmp_path / "art_err",
    )
    assert res_err[0]["status"] == "ERROR"
    assert res_err[0]["internal_verification_status"] == "error"


def test_local_tasks_dir_reports_unattested_provenance_and_rejects_unknown_ids(tmp_path, monkeypatch):
    import scripts.eval_official_ple_dev as eop

    t_local = tmp_path / "local_tasks" / "data-hall-mep-routing"
    (t_local / "environment").mkdir(parents=True)
    (t_local / "instruction.md").write_text("ok", encoding="utf-8")

    async def ok_solve(session):
        return "Completed locally."

    monkeypatch.setattr(eop, "solve_container_task", ok_solve)
    monkeypatch.setattr(
        eop,
        "probe_dataset_access",
        lambda env_file=None, revision="": {
            "hf_token_configured": False,
            "hf_token_source": "missing",
            "hf_gated_eval_yaml_http_status": 401,
        },
    )
    monkeypatch.setattr(
        eop,
        "resolve_model_endpoint",
        lambda env_file=None: {
            "model_api": "google-cloud/gemini-4-neon",
            "model_name": "gemini-4-neon",
            "provider": "test",
            "base_url": "",
            "api_key": "k",
            "api_key_configured": True,
        },
    )
    unatt_out = tmp_path / "unatt.json"
    rc = eval_main([
        "--tasks-dir", str(tmp_path / "local_tasks"),
        "--tasks", "data-hall-mep-routing",
        "--artifacts-dir", str(tmp_path / "art_unatt"),
        "--out", str(unatt_out),
    ])
    assert rc == 0
    rep_u = json.loads(unatt_out.read_text(encoding="utf-8"))
    assert rep_u["provenance"] == "LOCAL_TASKS_UNATTESTED"
    assert rep_u["official_source_attested"] is False
    assert rep_u["official_dev_tasks_evaluated"] == 0
    assert rep_u["attempted_count"] == 1
    # Incomplete manifest deliverables cannot be promoted to verified_local
    assert rep_u["internally_verified_count"] == 0
    assert rep_u["task_results"][0]["internal_verification_status"] == "deliverables_incomplete"

    # Symlink artifact directory inside artifacts_dir MUST be rejected before cleanup
    victim = tmp_path / "victim_dir"
    victim.mkdir()
    (victim / "keep.txt").write_text("KEEP", encoding="utf-8")
    art_root = tmp_path / "art_sym"
    art_root.mkdir()
    (art_root / "data-hall-mep-routing").symlink_to(victim)
    with pytest.raises(ValueError, match="Symlink"):
        eop._export_task_artifacts("data-hall-mep-routing", tmp_path, art_root, "done", [])
    assert (victim / "keep.txt").is_file()

    # Duplicate unknown ID check rejects unattested ID
    assert eval_main(["--tasks", "arbitrary-unrecognized-id"]) == 4


def test_kaggle_stage1_notebook_valid_json_and_python_syntax():
    nb_path = REPO_ROOT / "notebooks" / "ple_stage1_kaggle_eval.ipynb"
    assert nb_path.is_file()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    code_cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert len(code_cells) >= 4
    for idx, cell in enumerate(code_cells):
        src = "".join(cell["source"])
        ast.parse(src, filename=f"cell_{idx}")


@pytest.mark.asyncio
async def test_eval_round4_fail_closed_security_invariants(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request
    import ple_checkable.dataset_connector as dc
    import scripts.eval_official_ple_dev as eop

    # 1. Exact origin & HTTPS enforcement on redirects + pre-resolve symlink guard
    handler = dc._SafeHFRedirectHandler()
    req_sub = urllib.request.Request("https://cdn.huggingface.co/file", headers={"Authorization": "Bearer sec"})
    with pytest.raises(urllib.error.URLError):
        handler.redirect_request(req_sub, None, 302, "Found", {}, "http://cdn.huggingface.co/insecure")
    assert dc._is_exact_hf_token_origin("https://huggingface.co/api/datasets/foo")
    assert not dc._is_exact_hf_token_origin("https://evil.huggingface.co/api/datasets/foo")

    # Pre-resolve symlink check rejects rev directory symlink BEFORE .resolve() follows target
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (cache_dir / "rev_deadbeef").symlink_to(outside)
    stage_tasks = tmp_path / "stage_tasks"
    stage_tasks.mkdir()
    with pytest.raises(ValueError, match="Symlink"):
        dc._publish_verified_tasks_generation(stage_tasks, cache_dir / "rev_deadbeef", cache_dir, [], "deadbeef")

    # 2. LocalTaskSession bounded streaming & completed_unverified distinction when verified_passed is None
    sess = LocalTaskSession(task_id="t1", instruction="hi", workdir=tmp_path)
    big_out = await sess.exec("python3 -c \"print('A' * 700000)\"")
    assert big_out["truncated"] is True
    assert len(big_out["output"].encode("utf-8")) < 520 * 1024

    assert eop._classify_internal_verification("done", "", verified_passed=True, missing_deliverables=[]) == "verified_local"
    assert eop._classify_internal_verification("done", "", verified_passed=None, missing_deliverables=[]) == "completed_unverified"

    # Non-empty existing artifacts dir MUST be rejected without deleting caller files
    nonempty_art = tmp_path / "keep_art"
    nonempty_art.mkdir()
    (nonempty_art / "precious.txt").write_text("KEEP", encoding="utf-8")
    with pytest.raises(FileExistsError):
        eop._prepare_clean_artifacts_root(nonempty_art)
    assert (nonempty_art / "precious.txt").read_text(encoding="utf-8") == "KEEP"

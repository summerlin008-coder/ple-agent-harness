"""Tests for official PLE submission spec, protocol v1 wire framing, and verify_truth."""

import base64
import json
import pathlib

import pytest
import websockets
import yaml

import taskbridge
from scripts.verify_truth import run_verify_truth

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_submission_yaml_meets_official_ple_rules():
    spec = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert set(spec.keys()) <= {"name", "model_api", "model_base_url", "install", "serve", "env"}
    assert spec["model_api"].startswith("google-cloud/")
    assert "{src}/serve.py" in spec["serve"]
    for k, v in (spec.get("env") or {}).items():
        assert isinstance(v, str), f"env.{k} must be quoted string"


def test_verify_truth_passes_cleanly():
    errors = run_verify_truth(REPO_ROOT)
    assert errors == [], f"verify_truth failed: {errors}"


@pytest.mark.asyncio
async def test_taskbridge_serve_protocol_v1_roundtrip():
    """Verifies WebSocket serve protocol v1 handshake, exec/read/write, and done frame."""
    seen_commands: list[str] = []

    async def mini_solve(session: taskbridge.Session) -> str:
        res = await session.exec("echo ok")
        seen_commands.append(res["output"])
        await session.write_file("out/check.txt", "verified")
        raw = await session.read_file("out/check.txt")
        return f"Done: {raw.decode()}"

    server = await websockets.serve(
        lambda ws: taskbridge._session(ws, mini_solve),
        "127.0.0.1",
        0,
        max_size=16 * 2**20,
        ping_interval=None,
    )
    port = server.sockets[0].getsockname()[1]
    stored: dict[str, bytes] = {}
    final_msg = ""

    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(
                json.dumps(
                    {
                        "type": "task",
                        "protocol": 1,
                        "session": "test-session-1",
                        "instruction": "Test protocol v1",
                        "workdir": "/app",
                        "limits": {"agent_timeout_sec": 60, "exec_timeout_sec": 30},
                        "mcp_servers": [],
                    }
                )
            )
            while True:
                msg = json.loads(await ws.recv())
                mtype = msg.get("type")
                if mtype == "exec":
                    await ws.send(
                        json.dumps(
                            {
                                "type": "result",
                                "id": msg["id"],
                                "ok": True,
                                "exit_code": 0,
                                "output": "ok\n",
                                "truncated": False,
                                "timed_out": False,
                            }
                        )
                    )
                elif mtype == "write_file":
                    raw = base64.b64decode(msg["content_b64"])
                    stored[msg["path"]] = raw
                    await ws.send(
                        json.dumps({"type": "result", "id": msg["id"], "ok": True, "size": len(raw)})
                    )
                elif mtype == "read_file":
                    data = stored[msg["path"]]
                    await ws.send(
                        json.dumps(
                            {
                                "type": "result",
                                "id": msg["id"],
                                "ok": True,
                                "content_b64": base64.b64encode(data).decode(),
                                "size": len(data),
                                "truncated": False,
                            }
                        )
                    )
                elif mtype == "done":
                    final_msg = msg["final_message"]
                    break
    finally:
        server.close()
        await server.wait_closed()

    assert seen_commands == ["ok\n"]
    assert stored["out/check.txt"] == b"verified"
    assert final_msg == "Done: verified"


def test_container_adapter_phase1_unfenced_json_and_operator_validation():
    from ple_checkable.ple_container_adapter import parse_extracted_phase1

    unfenced = """Phase 1 extraction complete:
    {
      "deliverables": ["output/calc.json"],
      "given": {"L_ft": 12.0},
      "constraints": [
        {"id": "C1", "quantity": "M_u", "unit": "kip*in", "operator": ">=", "target_value": 100.0},
        {"id": "C_BAD", "quantity": "bad", "unit": "in", "operator": "BOGUS_OP", "target_value": 1.0}
      ]
    }"""
    preds, t_inputs, errs = parse_extracted_phase1(unfenced)
    ids = [p.id for p in preds]
    assert "C1" in ids
    assert "C_BAD" not in ids  # Invalid operator not silently coerced to <=
    assert len(errs) == 1  # Fail-closed error recorded
    assert "DELIV_1" in ids
    assert t_inputs["given"]["L_ft"] == 12.0


@pytest.mark.asyncio
async def test_container_adapter_read_only_blocks_bash_and_atomic_rollback_removes_added_files(tmp_path):
    from ple_checkable.models import ConstraintPredicate
    from ple_checkable.ple_container_adapter import (
        _restore_workspace,
        _run_container_tool,
        _snapshot_workspace,
        _verify_on_disk_deliverables,
    )

    class LocalFakeSession:
        def __init__(self, workdir):
            self.workdir = str(workdir)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

        async def read_file(self, path):
            return (pathlib.Path(self.workdir) / path).read_bytes()

        async def write_file(self, path, content):
            p = pathlib.Path(self.workdir) / path
            p.parent.mkdir(parents=True, exist_ok=True)
            data = content.encode("utf-8")
            p.write_bytes(data)
            return len(data)

    sess = LocalFakeSession(tmp_path)
    blocked = await _run_container_tool(sess, {"name": "bash", "arguments": '{"command":"rm -rf *"}'}, read_only=True)
    assert "disallowed in read-only" in blocked

    # Snapshot / add spurious file + corrupt existing file / atomic restore must match exact manifest
    out_file = tmp_path / "output" / "res.json"
    out_file.parent.mkdir(parents=True)
    out_file.write_text('{"ok": true}', encoding="utf-8")
    snap = str(tmp_path.parent / f"{tmp_path.name}_snap.tar")
    assert await _snapshot_workspace(sess, snap)
    preds = [
        ConstraintPredicate(id="D1", source_span="d", operator="present", quantity="deliverable:output/res.json", unit="", target_value="output/res.json"),
        ConstraintPredicate(id="D_ESC", source_span="d", operator="present", quantity="deliverable:../outside.json", unit="", target_value="../outside.json"),
    ]
    present, errs = await _verify_on_disk_deliverables(sess, preds[:1])
    assert present == ["output/res.json"] and errs == []

    # Path escape check
    _, esc_errs = await _verify_on_disk_deliverables(sess, preds[1:])
    assert len(esc_errs) == 1 and "path_escapes_workdir" in esc_errs[0]

    # Corrupt existing file AND add an unwanted repair artifact, then verify atomic restore deletes the added file
    out_file.write_text("{broken json", encoding="utf-8")
    spurious = tmp_path / "output" / "rogue_repair.txt"
    spurious.write_text("should be deleted by rollback", encoding="utf-8")
    present2, errs2 = await _verify_on_disk_deliverables(sess, preds[:1])
    assert present2 == [] and len(errs2) == 1
    assert await _restore_workspace(sess, snap)
    assert not spurious.exists()
    present3, errs3 = await _verify_on_disk_deliverables(sess, preds[:1])
    assert present3 == ["output/res.json"] and errs3 == []

    # Symlink rejection BEFORE resolution + corrupt snapshot staging preservation
    sym_p = tmp_path / "output" / "alias.json"
    sym_p.symlink_to(out_file)
    assert not await _snapshot_workspace(sess, snap)  # Workspace with symlink rejected before archive replace!
    pred_sym = [ConstraintPredicate(id="D_SYM", source_span="d", operator="present", quantity="deliverable:output/alias.json", unit="", target_value="output/alias.json")]
    _, sym_errs = await _verify_on_disk_deliverables(sess, pred_sym)
    assert len(sym_errs) == 1 and "symlink_rejected" in sym_errs[0]
    sym_p.unlink()

    # Corrupt tar snapshot MUST NOT wipe existing live workdir!
    bad_snap = tmp_path.parent / f"{tmp_path.name}_bad.tar"
    bad_snap.write_bytes(b"not a valid tar archive")
    assert not await _restore_workspace(sess, str(bad_snap))
    assert out_file.exists() and out_file.read_text(encoding="utf-8") == '{"ok": true}'

    # Lossless recovery on mid-swap backup failure AND mid-install failure
    orig_z = tmp_path / "z_untouched.txt"
    orig_z.write_text("keep_me_intact", encoding="utf-8")
    snap_two = str(tmp_path.parent / f"{tmp_path.name}_snap2.tar")
    assert await _snapshot_workspace(sess, snap_two)
    assert not await _restore_workspace(sess, snap_two, inject_backup_fail_after=1)
    assert orig_z.read_text(encoding="utf-8") == "keep_me_intact"
    assert out_file.read_text(encoding="utf-8") == '{"ok": true}'
    assert not await _restore_workspace(sess, snap_two, inject_install_fail=True)
    assert orig_z.read_text(encoding="utf-8") == "keep_me_intact"
    assert out_file.read_text(encoding="utf-8") == '{"ok": true}'


@pytest.mark.asyncio
async def test_deliverable_json_summary_cross_check_and_ooxml_reader(tmp_path):
    import zipfile
    from ple_checkable.models import CandidateDraft, ConstraintPredicate, QuantityClaim
    from ple_checkable.ple_container_adapter import _run_container_tool, _verify_on_disk_deliverables

    class LocalSess:
        def __init__(self, workdir):
            self.workdir = str(workdir)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

        async def read_file(self, path):
            return (pathlib.Path(self.workdir) / path).read_bytes()

    sess = LocalSess(tmp_path)
    jpath = tmp_path / "output" / "beam.json"
    jpath.parent.mkdir(parents=True)
    jpath.write_text('{"M_u": 10.0}', encoding="utf-8")
    pred = [ConstraintPredicate(id="D1", source_span="d", operator="present", quantity="deliverable:output/beam.json", unit="", target_value="output/beam.json")]
    contradictory = CandidateDraft(claims=[QuantityClaim(step_id="S1", variable="M_u", value=120.0, unit="kip*in")], design_variables={"M_u": 120.0})
    pres, errs = await _verify_on_disk_deliverables(sess, pred, contradictory)
    assert pres == [] and any("json_contradicts_summary" in e for e in errs)

    # OOXML structured XML extraction & mandatory workbook/document part enforcement
    xlsx = tmp_path / "output" / "calc.xlsx"
    with zipfile.ZipFile(xlsx, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet><row><c><v>120.5</v></c></row></worksheet>")
    pred_xlsx = [ConstraintPredicate(id="D2", source_span="d", operator="present", quantity="deliverable:output/calc.xlsx", unit="", target_value="output/calc.xlsx")]
    _, bad_ooxml_errs = await _verify_on_disk_deliverables(sess, pred_xlsx)
    assert any("missing_xlsx_workbook" in e for e in bad_ooxml_errs)

    with zipfile.ZipFile(xlsx, "a") as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")
    good_pres, good_errs = await _verify_on_disk_deliverables(sess, pred_xlsx)
    assert good_pres == ["output/calc.xlsx"] and good_errs == []
    out_txt = await _run_container_tool(sess, {"name": "read_file", "arguments": '{"path":"output/calc.xlsx"}'}, read_only=True)
    assert "ARCHIVE(output/calc.xlsx)" in out_txt and "120.5" in out_txt


@pytest.mark.asyncio
async def test_phase3_empty_verdict_and_snapshot_failure_fail_closed(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ple_checkable import ple_container_adapter as pca

    class FakeSession:
        def __init__(self, workdir):
            self.workdir = str(workdir)
            self.final_message = ""
            self.logs = []

        def time_left(self):
            return 3600.0

        async def log(self, msg):
            self.logs.append(msg)

        async def usage(self, *args, **kwargs):
            return None

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

        async def read_file(self, path):
            return (pathlib.Path(self.workdir) / path).read_bytes()

        async def write_file(self, path, content):
            p = pathlib.Path(self.workdir) / path
            p.parent.mkdir(parents=True, exist_ok=True)
            data = content.encode("utf-8")
            p.write_bytes(data)
            return len(data)

    # Scripted: empty Phase 3 verdict must NOT pass even when M_u=120 passes deterministic checks
    out_p = tmp_path / "output" / "calc.json"
    out_p.parent.mkdir(parents=True)
    out_p.write_text('{"M_u": 120.0}', encoding="utf-8")
    responses = iter([
        '{"deliverables": ["output/calc.json"], "constraints": [{"id": "C1", "quantity": "M_u", "unit": "kip*in", "operator": ">=", "target_value": 100.0}]}',
        '```json\n{"design_variables": {"M_u": 120.0}, "deliverables_written": ["output/calc.json"]}\n```',
        "",  # Empty verdict round 1
        "FAIL: empty check",  # Round 2 remains FAIL when snapshot failed
    ])

    class FakeCompletions:
        async def create(self, **kwargs):
            content = next(responses, "FAIL")
            return SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, prompt_tokens_details=None),
                choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content, tool_calls=None, model_dump=lambda **kw: {"role": "assistant", "content": content}))],
            )

    monkeypatch.setattr(pca.openai, "AsyncOpenAI", lambda **kw: SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())))
    monkeypatch.setattr(pca, "MAX_REPAIR_ROUNDS", 0)
    # Also simulate snapshot failure so final status MUST NOT silently claim verified
    async def fail_snap(*args, **kwargs):
        return False
    monkeypatch.setattr(pca, "_snapshot_workspace", fail_snap)

    sess = FakeSession(tmp_path)
    sess.instruction = "Compute M_u >= 100 kip*in"
    msg = await pca.solve_container_task(sess)
    assert any("empty verdict" in l.lower() or "commit aborted" in l.lower() for l in sess.logs)
    assert "best_effort_unverified" in msg
    assert "PASS" not in msg


@pytest.mark.asyncio
async def test_solve_container_task_scripted_phase2_write_and_atomic_rollback(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ple_checkable import ple_container_adapter as pca

    class FakeSession:
        def __init__(self, workdir):
            self.workdir = str(workdir)
            self.final_message = ""
            self.logs = []

        def time_left(self):
            return 3600.0

        async def log(self, msg):
            self.logs.append(msg)

        async def usage(self, *args, **kwargs):
            return None

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

        async def read_file(self, path):
            return (pathlib.Path(self.workdir) / path).read_bytes()

        async def write_file(self, path, content):
            p = pathlib.Path(self.workdir) / path
            p.parent.mkdir(parents=True, exist_ok=True)
            data = content.encode("utf-8")
            p.write_bytes(data)
            return len(data)

    def mk_msg(content="", tool_calls=None):
        tc_dicts = (
            [{"id": f"tc_{i}", "type": "function", "function": {"name": n, "arguments": a}} for i, (n, a) in enumerate(tool_calls)]
            if tool_calls
            else None
        )
        tc_objs = (
            [SimpleNamespace(id=f"tc_{i}", function=SimpleNamespace(name=n, arguments=a)) for i, (n, a) in enumerate(tool_calls)]
            if tool_calls
            else None
        )
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, prompt_tokens_details=None),
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        content=content,
                        tool_calls=tc_objs,
                        model_dump=lambda **kw: {"role": "assistant", "content": content, **({"tool_calls": tc_dicts} if tc_dicts else {})},
                    ),
                )
            ],
        )

    # Exact sequence: Phase 1 -> Phase 2 writes good calc.json & summarizes -> Phase 3 reads calc.json & FAILS on soft -> Repair writes rogue + regresses M_u -> Phase 3 FAIL -> Rollback!
    turns = iter([
        mk_msg('{"deliverables": ["output/calc.json"], "constraints": [{"id": "C1", "quantity": "M_u", "unit": "kip*in", "operator": ">=", "target_value": 100.0}]}'),
        mk_msg("", [("write_file", '{"path":"output/calc.json","content":"{\\"M_u\\": 120.0}"}')]),
        mk_msg('```json\n{"design_variables": {"M_u": 120.0}, "deliverables_written": ["output/calc.json"]}\n```'),
        mk_msg("", [("read_file", '{"path":"output/calc.json"}')]),
        mk_msg("1. Add missing narrative section"),  # Forces repair round 1 while M_u=120 is snapshotted
        mk_msg("", [
            ("write_file", '{"path":"output/calc.json","content":"{\\"M_u\\": 10.0}"}'),
            ("write_file", '{"path":"output/rogue.txt","content":"spurious"}'),
        ]),
        mk_msg('```json\n{"design_variables": {"M_u": 10.0}, "deliverables_written": ["output/calc.json"]}\n```'),
        mk_msg("1. M_u regressed below 100"),
    ])

    class _FakeComp:
        async def create(self, **kwargs):
            return next(turns, mk_msg("FAIL"))

    monkeypatch.setattr(pca.openai, "AsyncOpenAI", lambda **kw: SimpleNamespace(chat=SimpleNamespace(completions=_FakeComp())))
    monkeypatch.setattr(pca, "MAX_REPAIR_ROUNDS", 1)

    sess = FakeSession(tmp_path)
    sess.instruction = "Compute M_u >= 100 kip*in and write output/calc.json"
    final_msg = await pca.solve_container_task(sess)
    assert "120.0" in final_msg
    assert not (tmp_path / "output" / "rogue.txt").exists()
    assert json.loads((tmp_path / "output" / "calc.json").read_text(encoding="utf-8"))["M_u"] == 120.0
    assert any("rolled back container workspace" in l for l in sess.logs)


def test_identity_based_strict_non_regression_container_gate():
    from ple_checkable.models import CandidateDraft, ConstraintPredicate
    from ple_checkable.ple_container_adapter import _AcceptedContainerState, _is_better_container_state, _passed_hard_set
    from ple_checkable.verifier import verify_candidate

    preds = [
        ConstraintPredicate(id="C1", source_span="s", quantity="x", unit="m", operator=">=", target_value=1.0),
        ConstraintPredicate(id="C2", source_span="s", quantity="y", unit="m", operator=">=", target_value=1.0),
        ConstraintPredicate(id="C3", source_span="s", quantity="z", unit="m", operator=">=", target_value=1.0),
    ]
    best_rep = verify_candidate(CandidateDraft(design_variables={"x": 2.0, "y": 0.0, "z": 0.0}), preds)
    cand_rep = verify_candidate(CandidateDraft(design_variables={"x": 0.0, "y": 2.0, "z": 2.0}), preds)
    assert best_rep.hard_passed == 1 and cand_rep.hard_passed == 2
    best_state = _AcceptedContainerState(
        snapshot_path="/tmp/none",
        summary="s",
        report=best_rep,
        passed_hard_ids=_passed_hard_set(best_rep),
    )
    # Candidate passes 2/3 (C2+C3) by breaking UNRELATED passing C1 — MUST NOT be accepted while infeasible!
    assert not _is_better_container_state(
        cand_rep, 0, 0, False, best_state, predicates=preds, task_inputs={}, strict_non_regression=True
    )


@pytest.mark.asyncio
async def test_container_adapter_directory_deliverables_verify_nested_files(tmp_path):
    from ple_checkable.models import CandidateDraft, ConstraintPredicate
    from ple_checkable.ple_container_adapter import _verify_on_disk_deliverables

    class DirFakeSession:
        def __init__(self, workdir):
            self.workdir = str(workdir)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

    sess = DirFakeSession(tmp_path)
    pred = ConstraintPredicate(
        id="DELIV_DIR",
        source_span="phase1",
        law_category="deliverable",
        quantity="deliverable:app_output/",
        unit="",
        operator="present",
        target_value="app_output/",
    )

    # Empty directory must fail closed
    (tmp_path / "app_output").mkdir()
    pres0, errs0 = await _verify_on_disk_deliverables(sess, [pred], CandidateDraft())
    assert pres0 == [] and len(errs0) == 1

    # Valid non-empty file inside directory passes
    (tmp_path / "app_output" / "summary.json").write_text('{"V_total": 76.8}', encoding="utf-8")
    pres1, errs1 = await _verify_on_disk_deliverables(
        sess, [pred], CandidateDraft(design_variables={"V_total": 76.8})
    )
    assert pres1 == ["app_output/"] and errs1 == []

    # Contradictory JSON inside directory fails closed
    (tmp_path / "app_output" / "summary.json").write_text('{"V_total": 10.0}', encoding="utf-8")
    pres2, errs2 = await _verify_on_disk_deliverables(
        sess, [pred], CandidateDraft(design_variables={"V_total": 76.8})
    )
    assert pres2 == [] and any("json_contradicts_summary" in e for e in errs2)

    # Non-trailing-slash deliverable named like a file rejects a directory; empty JSON fails closed
    (tmp_path / "bad_dir.pdf").mkdir()
    p_notslash = ConstraintPredicate(
        id="DELIV_FILE", source_span="p", law_category="deliverable", quantity="deliverable:bad_dir.pdf", unit="", operator="present", target_value="bad_dir.pdf"
    )
    pres_f, errs_f = await _verify_on_disk_deliverables(sess, [p_notslash], CandidateDraft())
    assert pres_f == [] and any("not_regular_file" in e for e in errs_f)

    (tmp_path / "empty_obj.json").write_text("{}", encoding="utf-8")
    p_ejson = ConstraintPredicate(
        id="DELIV_JSON", source_span="p", law_category="deliverable", quantity="deliverable:empty_obj.json", unit="", operator="present", target_value="empty_obj.json"
    )
    pres_j, errs_j = await _verify_on_disk_deliverables(sess, [p_ejson], CandidateDraft())
    assert pres_j == [] and any("empty_json_deliverable" in e for e in errs_j)


@pytest.mark.asyncio
async def test_restore_workspace_preserves_backup_on_recovery_fail_and_committed_feedback_on_rollback(tmp_path):
    import glob
    import shutil
    from ple_checkable.ple_container_adapter import _restore_workspace, _snapshot_workspace

    class SnapSession:
        def __init__(self, workdir):
            self.workdir = str(workdir)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "good.txt").write_text("v1", encoding="utf-8")
    sess = SnapSession(ws)
    snap = str(tmp_path / "snap.tar")
    assert await _snapshot_workspace(sess, snap) is True

    before = set(glob.glob("/tmp/ple_restore_backup_*"))
    ok = await _restore_workspace(sess, snap, inject_install_fail=True, inject_recovery_fail=True)
    after = set(glob.glob("/tmp/ple_restore_backup_*"))
    created = after - before
    try:
        assert ok is False
        assert len(created) == 1
        bak_dir = pathlib.Path(next(iter(created)))
        assert (bak_dir / "good.txt").read_text(encoding="utf-8") == "v1"
    finally:
        for p in created:
            shutil.rmtree(p, ignore_errors=True)


@pytest.mark.asyncio
async def test_solve_container_task_sends_committed_feedback_after_rollback(tmp_path, monkeypatch):
    import ple_checkable.ple_container_adapter as pca
    from ple_checkable.models import HardGateStatus, VerificationFinding, VerificationReport

    class FakeContainerSess:
        def __init__(self, workdir):
            self.workdir = str(workdir)
            self.instruction = "Design within x <= 10."
            self.final_message = ""
            self.logs = []

        def time_left(self):
            return 600.0

        async def log(self, msg):
            self.logs.append(msg)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "out.txt").write_text("v1", encoding="utf-8")
    sess = FakeContainerSess(ws)

    seen_repair_prompts: list[str] = []
    call_idx = 0

    async def fake_loop(client, session, messages, tools, wrap_up_sec, *, read_only=False, final=False):
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return '```json\n{"constraints":[{"id":"C1","quantity":"x","unit":"m","operator":"<=","target_value":10.0,"law_category":"bound"}]}\n```'
        last_user = messages[-1]["content"]
        if "Targeted Repair Round" in last_user:
            seen_repair_prompts.append(last_user)
            return f"repair_attempt_{len(seen_repair_prompts)}"
        return "initial_draft"

    def _rep(passed_count: int) -> VerificationReport:
        f1 = VerificationFinding(
            predicate_id="P1",
            step_id="S1",
            law_category="bound",
            hard_or_soft="hard",
            status=HardGateStatus.PASS if passed_count >= 1 else HardGateStatus.FAIL,
            expected="<= 10",
            observed="5",
            message="check p1",
        )
        f2 = VerificationFinding(
            predicate_id="P2",
            step_id="S2",
            law_category="bound",
            hard_or_soft="hard",
            status=HardGateStatus.PASS if passed_count == 2 else HardGateStatus.FAIL,
            expected="<= 10",
            observed="12",
            message="check p2",
        )
        findings = [f1, f2]
        return VerificationReport(
            candidate_hash=f"hash_{passed_count}",
            all_hard_passed=(passed_count == 2),
            hard_passed=passed_count,
            hard_total=2,
            soft_passed=0,
            soft_total=0,
            unknown_count=0,
            total_normalized_residual=float(2 - passed_count),
            constraint_fraction_p=passed_count / 2.0,
            hard_gate_G=1 if passed_count == 2 else 0,
            findings=findings,
            conflicts=[f for f in findings if f.status != HardGateStatus.PASS],
            preserved_steps=[f.step_id for f in findings if f.status == HardGateStatus.PASS],
            violated_steps=[f.step_id for f in findings if f.status != HardGateStatus.PASS],
        )

    ver_idx = 0

    async def fake_verify(*args, **kwargs):
        nonlocal ver_idx
        ver_idx += 1
        if ver_idx == 1:
            return (False, "COMMITTED_FEEDBACK_V1", _rep(1), 1, 0)
        if ver_idx == 2:
            # Regresses from hard_passed=1 down to hard_passed=0 -> triggers rollback!
            return (False, "REJECTED_FEEDBACK_V2", _rep(0), 0, 1)
        return (True, "", _rep(2), 1, 0)

    monkeypatch.setattr(pca, "_build_container_openai_client", lambda: object())
    monkeypatch.setattr(pca, "_run_agent_loop", fake_loop)
    monkeypatch.setattr(pca, "_run_verification_pass", fake_verify)

    final_msg = await pca.solve_container_task(sess)
    assert "repair_attempt_2" in final_msg
    assert len(seen_repair_prompts) == 2
    assert "COMMITTED_FEEDBACK_V1" in seen_repair_prompts[0]
    assert "COMMITTED_FEEDBACK_V1" in seen_repair_prompts[1]
    assert "REJECTED_FEEDBACK_V2" not in seen_repair_prompts[1]
    assert "rolled back" in seen_repair_prompts[1]


@pytest.mark.asyncio
async def test_solve_container_task_restores_committed_workspace_on_loop_exception_and_list_files_confined(tmp_path, monkeypatch):
    import ple_checkable.ple_container_adapter as pca
    from ple_checkable.models import HardGateStatus, VerificationFinding, VerificationReport

    class ErrSess:
        def __init__(self, workdir):
            self.workdir = str(workdir)
            self.instruction = "Write good deliverable."
            self.final_message = ""
            self.logs = []

        def time_left(self):
            return 600.0

        async def log(self, msg):
            self.logs.append(msg)

        async def exec(self, command):
            import subprocess
            proc = subprocess.run(command, shell=True, cwd=self.workdir, capture_output=True, text=True)
            return {"exit_code": proc.returncode, "output": proc.stdout + proc.stderr}

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "deliverable.txt").write_text("COMMITTED_GOOD_V1", encoding="utf-8")
    sess = ErrSess(ws)

    # Confined list_files blocks reading outside workdir (real directory AND symlink parent)
    out_esc = await pca._run_container_tool(
        sess,
        {"name": "list_files", "arguments": json.dumps({"directory": str(tmp_path)})},
        read_only=True,
    )
    assert "path_escapes_workdir" in out_esc
    out_sym = await pca._run_container_tool(
        sess,
        {"name": "list_files", "arguments": json.dumps({"directory": "/etc"})},
        read_only=True,
    )
    assert ("symlink_rejected" in out_sym) or ("path_escapes_workdir" in out_sym)

    call_n = 0

    async def fake_loop(client, session, messages, tools, wrap_up_sec, *, read_only=False, final=False):
        nonlocal call_n
        call_n += 1
        if call_n == 1:
            return '```json\n{"constraints":[{"id":"C1","quantity":"x","unit":"m","operator":"<=","target_value":10.0,"law_category":"bound"}]}\n```'
        if call_n == 2:
            return "committed_v1_summary"
        # Corrupt workspace on disk during round 1 repair BEFORE crashing!
        (ws / "deliverable.txt").write_text("DIRTY_ABORTED_PATCH", encoding="utf-8")
        (ws / "uncommitted_junk.txt").write_text("SHOULD_NOT_SURVIVE", encoding="utf-8")
        raise RuntimeError("mid_repair_crash")

    f1 = VerificationFinding(
        predicate_id="C1", step_id="S1", law_category="bound", hard_or_soft="hard",
        status=HardGateStatus.FAIL, expected="<= 10", observed="12", message="fail c1"
    )
    rep1 = VerificationReport(
        candidate_hash="h1", all_hard_passed=False, hard_passed=0, hard_total=1,
        soft_passed=0, soft_total=0, unknown_count=0, total_normalized_residual=1.0,
        constraint_fraction_p=0.0, hard_gate_G=0, findings=[f1], conflicts=[f1],
        preserved_steps=[], violated_steps=["S1"],
    )

    async def fake_verify(*args, **kwargs):
        return (False, "FIX_C1", rep1, 1, 0)

    monkeypatch.setattr(pca, "_build_container_openai_client", lambda: object())
    monkeypatch.setattr(pca, "_run_agent_loop", fake_loop)
    monkeypatch.setattr(pca, "_run_verification_pass", fake_verify)

    final_msg = await pca.solve_container_task(sess)
    assert "committed_v1_summary" in final_msg
    assert "best_effort_unverified" in final_msg
    assert "loop_exception:RuntimeError" in final_msg
    # Dirty patch files MUST be rolled back cleanly!
    assert (ws / "deliverable.txt").read_text(encoding="utf-8") == "COMMITTED_GOOD_V1"
    assert not (ws / "uncommitted_junk.txt").exists()

    # Round 4 invariants: tampered archive detected before restore + parse_extracted_phase1 type checks
    preds, _, errs = pca.parse_extracted_phase1('{"deliverables":[{"name":"no_path"}],"conservation_laws":{"bad":true}}')
    assert len(errs) >= 2 and preds == []
    snap_digs: dict[str, str] = {}
    snap_p = str(tmp_path / "tamper.tar")
    assert await pca._snapshot_workspace(sess, snap_p, digest_out=snap_digs)
    assert len(snap_digs.get("tar_sha256", "")) == 64 and len(snap_digs.get("tree_sha256", "")) == 64
    pathlib.Path(snap_p).write_bytes(b"TAMPERED")
    assert await pca._restore_workspace(
        sess,
        snap_p,
        expected_tar_sha256=snap_digs["tar_sha256"],
        expected_tree_sha256=snap_digs["tree_sha256"],
    ) is False

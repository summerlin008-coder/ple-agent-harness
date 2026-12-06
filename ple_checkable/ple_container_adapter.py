"""Official PLE container runtime adapter bridging Checkable Harness to `taskbridge.Session`."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import io
import json
import os
import re
import shlex
import uuid
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import openai

import taskbridge
from ple_checkable.extractor import _try_parse_json_payload, extract_candidate_draft
from ple_checkable.models import CandidateDraft, ConstraintPredicate, HardGateStatus, VerificationReport
from ple_checkable.verifier import (
    build_conflict_certificate,
    expand_coupled_variables,
    verify_candidate,
)

MODEL = os.environ.get("MODEL_NAME", "gemini-4-neon")
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
MAX_REPAIR_ROUNDS = int(os.environ.get("MAX_REPAIR_ROUNDS", "3"))
STRICT_NON_REGRESSION = os.environ.get("STRICT_NON_REGRESSION", "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
CACHE_MARK = "claude" in MODEL.lower()
RESULT_CHARS = 24_000
WRAP_UP_SEC = 240
MIN_STEP_SEC = 120
RETRY_WAITS = (5, 15, 30, 60, 120)
CUT_KEEP = 1000
MAX_NUDGES = 3
ALLOWED_OPERATORS = {"<=", ">=", "==", "<", ">", "within_rel_tol", "no_clash", "present"}
ALLOWED_LAW_CATS = {
    "dimensional",
    "conservation",
    "equilibrium",
    "code_limit",
    "boundary",
    "clash",
    "deliverable",
    "convention",
}
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.IGNORECASE,
)
WRAP_UP_MSG = {
    "role": "user",
    "content": "Time limit reached for this step. Stop calling tools and summarize what you delivered.",
}


EXTRACTOR_SYSTEM = """You are Phase 1 (Constraint & Physical-Quantity Extractor) of a Checkable Engineering Harness inside a Linux container (workdir: {workdir}, no internet).
Use ONLY read-only tools (`list_files`, `read_file`) to inspect the task prompt and ALL files in {workdir}.
Do NOT create or modify files.
Return a compact JSON block listing:
1. `deliverables`: exact file paths and required formats (.ifc, .docx, .xlsx, .pdf, .py, .zip, etc.).
2. `given`: object of immutable numerical task inputs if explicit in the prompt.
3. `constraints`: array of governing physical, geometric, code, and unit constraints (`id`, `quantity`, `unit`, `operator`, `target_value`, `code_clause`, `description`).
4. `conservation_laws`: optional array of balance/equilibrium checks (`expression_equality` with `id`, `kind`, `lhs`, `rhs`, `unit`, `rel_tol`, optional `operand_units` map; or `static_equilibrium` with `id`, `kind`, `terms` non-empty array, `unit`, `rel_tol`, optional `operand_units`).
5. `plan`: ordered step-by-step calculation and verification plan."""

ENGINEER_SYSTEM = """You are Phase 2 (Solver & Deliverable Builder) of a Checkable Engineering Harness inside a Linux container (workdir: {workdir}, no internet).
Compute all numbers with Python scripts rather than by hand, check unit conversions explicitly (in vs ft, kips vs lbf, deltaF vs degF, 3-phase sqrt(3)), write every requested deliverable at its exact path, and verify each written file by reopening/reading it in bash.
When finished, reply with:
1. A ```json block containing `claims`, `design_variables`, `routing_boxes` (if spatial), and `deliverables_written` so our deterministic verifier can audit your values.
2. A concise summary of each deliverable path and verified result."""

CHECKER_SYSTEM = """You are Phase 3 (Independent Engineering Verifier) inside a Linux container (workdir: {workdir}).
Inspect the actual deliverable files on disk using ONLY read-only tools (`list_files`, `read_file`). Recompute key engineering checks and verify exact file paths, schema, non-placeholder completeness, units, equilibrium/conservation closure, and code bounds.
Reply ONLY with `PASS` if every check passes, or a numbered list of specific failing constraints/deliverables to fix."""


def _tool(name: str, description: str, **params: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {k: {"type": v} for k, v in params.items()},
                "required": list(params),
            },
        },
    }


TOOLS = [
    _tool("bash", "Run a bash command (120 s limit) in the task container.", command="string"),
    _tool("read_file", "Read a text file from the task container.", path="string"),
    _tool(
        "write_file",
        "Create or overwrite a file in the task container; parent folders are created.",
        path="string",
        content="string",
    ),
]
READ_ONLY_TOOLS = [
    _tool("list_files", "List files and byte sizes inside a container directory (read-only).", directory="string"),
    _tool("read_file", "Read a text file from the task container (read-only).", path="string"),
]


def _clip(text: str) -> str:
    if len(text) <= RESULT_CHARS:
        return text
    half = RESULT_CHARS // 2
    return f"{text[:half]}\n[... {len(text) - RESULT_CHARS} chars omitted ...]\n{text[-half:]}"


def _marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not CACHE_MARK:
        return messages
    out = list(messages)
    for idx in {0, len(out) - 1}:
        m = out[idx]
        content = m.get("content")
        if isinstance(content, str) and content:
            out[idx] = {
                **m,
                "content": [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}],
            }
        else:
            out[idx] = {**m, "cache_control": {"type": "ephemeral"}}
    return out


async def _run_container_tool(
    session: taskbridge.Session,
    fn: dict[str, Any],
    *,
    read_only: bool = False,
) -> str:
    name = fn["name"]
    try:
        args = json.loads(fn["arguments"] or "{}")
        if not isinstance(args, dict):
            raise TypeError("arguments must be a JSON object")
        fn["arguments"] = json.dumps(args, allow_nan=False)
    except (TypeError, ValueError) as exc:
        fn["arguments"] = "{}"
        return f"error: invalid JSON tool arguments ({exc})"

    if read_only and name not in ("list_files", "read_file"):
        return f"error: tool {name!r} disallowed in read-only inspection phase"

    try:
        if name == "list_files":
            target_dir = str(args.get("directory") or session.workdir)
            py_list = (
                "import os, sys; root=sys.argv[1]; out=[]; "
                "[out.append(f'{os.path.join(dp,f)}\\t{os.path.getsize(os.path.join(dp,f))}') "
                "for dp,_,fs in os.walk(root) for f in sorted(fs) if '.git' not in dp]; "
                "print('\\n'.join(out[:250]))"
            )
            res = await session.exec(f"python3 -c {shlex.quote(py_list)} {shlex.quote(target_dir)}")
            return _clip(f"exit code {res['exit_code']}\n{res['output']}")
        if name == "bash":
            res = await session.exec(args["command"])
            return _clip(f"exit code {res['exit_code']}\n{res['output']}")
        if name == "read_file":
            req_path = str(args["path"])
            data = await session.read_file(req_path)
            low_p = req_path.lower()
            if low_p.endswith((".xlsx", ".docx", ".zip")):
                try:
                    with zipfile.ZipFile(io.BytesIO(data)) as zf:
                        names = sorted(zf.namelist())
                        previews = [f"ARCHIVE({req_path}) entries={names[:40]}"]
                        for xml_name in names:
                            if xml_name.endswith(".xml") and (
                                xml_name.startswith(("xl/worksheets/", "word/document", "xl/sharedStrings"))
                                or xml_name == "[Content_Types].xml"
                            ):
                                root = ET.fromstring(zf.read(xml_name))
                                text_bits = [t.strip() for t in root.itertext() if t and t.strip()]
                                previews.append(f"[{xml_name}] {' | '.join(text_bits[:80])}")
                                if len(previews) >= 6:
                                    break
                        return _clip("\n".join(previews))
                except (zipfile.BadZipFile, ET.ParseError, KeyError) as exc:
                    return f"error: unreadable structured OOXML/zip archive {req_path}: {exc}"
            return _clip(data.decode("utf-8", "replace"))
        if name == "write_file":
            nbytes = await session.write_file(args["path"], args["content"])
            return f"wrote {nbytes} bytes to {args['path']}"
        return f"error: unknown tool {name}"
    except (taskbridge.TaskError, KeyError, ValueError) as exc:
        return f"error: {type(exc).__name__}: {exc}"


async def _shorten_context(session: taskbridge.Session, messages: list[dict[str, Any]]) -> bool:
    long_indices = [
        i for i, m in enumerate(messages) if m.get("role") == "tool" and len(m.get("content", "")) > 2 * CUT_KEEP
    ]
    if not long_indices:
        return False
    cut = long_indices[: max(1, len(long_indices) // 2)]
    for idx in cut:
        messages[idx]["content"] = (
            messages[idx]["content"][:CUT_KEEP] + "\n[... truncated for context window ...]"
        )
    await session.log(f"checkable-harness: truncated {len(cut)} older tool outputs")
    return True


async def _run_agent_loop(
    client: openai.AsyncOpenAI,
    session: taskbridge.Session,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    until_remaining_sec: float,
    *,
    final: bool = False,
    read_only: bool = False,
) -> str:
    nudges, head, waits = 0, "", iter(RETRY_WAITS)
    while True:
        left = session.time_left()
        wrap_up = left is not None and left < until_remaining_sec
        if wrap_up and messages[-1:] != [WRAP_UP_MSG]:
            messages.append(dict(WRAP_UP_MSG))
        timeout = None if left is None else (min(WRAP_UP_SEC, left) if wrap_up else max(1.0, left - until_remaining_sec))
        try:
            reply = await asyncio.wait_for(
                client.chat.completions.create(
                    model=MODEL,
                    messages=_marked(messages),
                    tools=tools,
                    tool_choice="none" if wrap_up else "auto",
                    reasoning_effort=EFFORT,
                    max_completion_tokens=MAX_OUTPUT_TOKENS,
                ),
                timeout,
            )
        except TimeoutError:
            if wrap_up:
                return head
            continue
        except openai.APIError as exc:
            status = getattr(exc, "status_code", None)
            if status == 400 and CONTEXT_FULL.search(str(exc)) and await _shorten_context(session, messages):
                continue
            wait = next(waits, None)
            if wait is None or not (status is None or status in (408, 409, 429) or status >= 500):
                raise
            if left is not None and left > until_remaining_sec:
                wait = min(wait, max(1.0, left - until_remaining_sec))
            await session.log(f"model retry in {wait:.0f}s after {str(exc)[:180]}")
            await asyncio.sleep(wait)
            continue

        waits = iter(RETRY_WAITS)
        if reply.usage:
            details = getattr(reply.usage, "prompt_tokens_details", None)
            await session.usage(
                MODEL,
                reply.usage.prompt_tokens,
                reply.usage.completion_tokens,
                getattr(details, "cached_tokens", 0) or 0,
            )
        msg = reply.choices[0].message
        cut = reply.choices[0].finish_reason == "length"
        text = head + (msg.content or "")
        if final and text:
            session.final_message = text

        turn = msg.model_dump(exclude_none=True)
        if wrap_up or not msg.tool_calls:
            turn.pop("tool_calls", None)
            if msg.content:
                messages.append(turn)
            if wrap_up or (msg.content and not cut) or nudges == MAX_NUDGES:
                return text
            nudges, head = nudges + 1, text
            messages.append(
                {
                    "role": "user",
                    "content": "Your reply hit the output limit; continue from where it stopped."
                    if cut
                    else "Continue and finish with your summary.",
                }
            )
            continue

        nudges, head = 0, ""
        messages.append(turn)
        for call in turn["tool_calls"]:
            await session.log(f"tool {call['function']['name']} {call['function']['arguments'][:180]}")
            result = await _run_container_tool(session, call["function"], read_only=read_only)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


def parse_extracted_phase1(
    plan_text: str,
) -> tuple[list[ConstraintPredicate], dict[str, Any], list[str]]:
    """Extracts Phase 1 predicates, task_inputs, and explicit extraction errors (fail-closed)."""
    raw = _try_parse_json_payload(plan_text)
    if not isinstance(raw, dict):
        return [], {}, ["Phase 1 output did not contain parseable JSON."]

    preds: list[ConstraintPredicate] = []
    errors: list[str] = []
    for idx, c in enumerate(raw.get("constraints") or []):
        if not isinstance(c, dict) or "quantity" not in c:
            errors.append(f"constraint[{idx}] missing `quantity`")
            continue
        raw_op = c.get("operator")
        if raw_op is None or str(raw_op).strip() not in ALLOWED_OPERATORS:
            errors.append(f"constraint[{idx}] ({c.get('id', idx)}) missing or unsupported operator {raw_op!r}")
            continue
        op = str(raw_op).strip()
        cat = str(c.get("law_category") or "code_limit").strip()
        preds.append(
            ConstraintPredicate(
                id=str(c.get("id") or f"C{idx + 1}"),
                source_span="phase1_extraction",
                hard_or_soft="hard",
                law_category=cat if cat in ALLOWED_LAW_CATS else "code_limit",
                quantity=str(c["quantity"]),
                unit=str(c.get("unit") or ""),
                operator=op,
                target_value=c.get("target_value"),
                code_clause=str(c.get("code_clause") or ""),
                description=str(c.get("description") or ""),
            )
        )
    for d_idx, path in enumerate(raw.get("deliverables") or []):
        p_str = path.get("path") if isinstance(path, dict) else str(path)
        p_str = p_str.strip()
        if not p_str:
            errors.append(f"deliverables[{d_idx}] empty path")
            continue
        preds.append(
            ConstraintPredicate(
                id=f"DELIV_{d_idx + 1}",
                source_span="phase1_deliverables",
                hard_or_soft="hard",
                law_category="deliverable",
                quantity=f"deliverable:{p_str}",
                unit="",
                operator="present",
                target_value=p_str,
            )
        )

    task_inputs = {
        "given": raw.get("given") if isinstance(raw.get("given"), dict) else {},
        "conservation_laws": raw.get("conservation_laws") if isinstance(raw.get("conservation_laws"), list) else [],
        "obstacles": raw.get("obstacles") if isinstance(raw.get("obstacles"), list) else [],
    }
    return preds, task_inputs, errors


async def _verify_on_disk_deliverables(
    session: taskbridge.Session,
    predicates: list[ConstraintPredicate],
    draft: CandidateDraft | None = None,
) -> tuple[list[str], list[str]]:
    """Checks non-symlink containment inside workdir, format headers, and JSON summary consistency."""
    present: list[str] = []
    format_errors: list[str] = []

    expected_vals: dict[str, float] = {}
    if draft is not None:
        for c in draft.claims:
            if c.value is not None:
                expected_vals[c.variable] = float(c.value)
        for k, v in draft.design_variables.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                expected_vals[str(k)] = float(v)
    expected_json = json.dumps(expected_vals, sort_keys=True)

    for pred in predicates:
        if pred.operator != "present" or not isinstance(pred.target_value, str):
            continue
        path = pred.target_value
        py_probe = "\n".join([
            "import ast, json, math, pathlib, sys, xml.etree.ElementTree as ET, zipfile",
            "root = pathlib.Path(sys.argv[1]).resolve()",
            "raw = pathlib.Path(sys.argv[2])",
            "expected_map = json.loads(sys.argv[3])",
            "req = raw if raw.is_absolute() else (root / raw)",
            "assert not req.is_symlink(), 'symlink_rejected'",
            "cur = req.parent",
            "while cur != root and cur != cur.parent:",
            "    assert not cur.is_symlink(), 'symlink_parent_rejected'",
            "    cur = cur.parent",
            "p = req.resolve()",
            "assert p == root or root in p.parents, 'path_escapes_workdir'",
            "assert p.is_file(), 'not_regular_file'",
            "assert p.stat().st_size > 0, 'empty_file'",
            "suf = req.suffix.lower()",
            "raw_bytes = p.read_bytes()",
            "def _walk_nums(obj, out):",
            "    if isinstance(obj, dict):",
            "        for kk, vv in obj.items():",
            "            if isinstance(vv, (int, float)) and not isinstance(vv, bool) and math.isfinite(vv):",
            "                out[str(kk)] = float(vv)",
            "            elif isinstance(vv, (dict, list)):",
            "                _walk_nums(vv, out)",
            "    elif isinstance(obj, list):",
            "        for item in obj: _walk_nums(item, out)",
            "if suf == '.json':",
            "    parsed = json.loads(raw_bytes.decode('utf-8'))",
            "    file_nums = {}",
            "    _walk_nums(parsed, file_nums)",
            "    for ek, ev in expected_map.items():",
            "        if ek in file_nums:",
            "            fv = file_nums[ek]",
            "            denom = max(abs(ev), abs(fv), 1e-6)",
            "            assert abs(fv - ev) / denom <= 0.015, f'json_contradicts_summary:{ek} file={fv} summary={ev}'",
            "if suf == '.py': ast.parse(raw_bytes.decode('utf-8'))",
            "assert (suf != '.pdf') or raw_bytes.startswith(b'%PDF-'), 'bad_pdf_header'",
            "assert (suf != '.ifc') or (b'ISO-10303-21' in raw_bytes[:256]), 'bad_ifc_header'",
            "assert (suf not in ('.zip', '.xlsx', '.docx')) or zipfile.is_zipfile(p), 'bad_zip_container'",
            "if suf in ('.xlsx', '.docx'):",
            "    with zipfile.ZipFile(p) as zf:",
            "        names = set(zf.namelist())",
            "        assert '[Content_Types].xml' in names, 'missing_ooxml_content_types'",
            "        ET.fromstring(zf.read('[Content_Types].xml'))",
            "        if suf == '.xlsx':",
            "            assert 'xl/workbook.xml' in names, 'missing_xlsx_workbook'",
            "            ET.fromstring(zf.read('xl/workbook.xml'))",
            "        if suf == '.docx':",
            "            assert 'word/document.xml' in names, 'missing_docx_document'",
            "            ET.fromstring(zf.read('word/document.xml'))",
            "print('OK')",
        ])
        cmd = (
            f"python3 -c {shlex.quote(py_probe)} "
            f"{shlex.quote(session.workdir)} {shlex.quote(path)} {shlex.quote(expected_json)} 2>&1"
        )
        chk = await session.exec(cmd)
        out = str(chk.get("output") or "").strip()
        if chk.get("exit_code") == 0 and "OK" in out:
            present.append(path)
        else:
            format_errors.append(f"{path}: {out or 'missing_or_invalid'}")
    return present, format_errors


async def _snapshot_workspace(session: taskbridge.Session, snap_path: str) -> bool:
    """Atomically captures the workspace file tree via staging tarball & verifies restorability."""
    tmp_snap = f"{snap_path}.tmp.{uuid.uuid4().hex[:8]}"
    py_snap = "\n".join([
        "import os, pathlib, sys, tarfile",
        "root = pathlib.Path(sys.argv[1]).resolve()",
        "dst = pathlib.Path(sys.argv[2]).resolve()",
        "tmp = pathlib.Path(sys.argv[3]).resolve()",
        "dst.parent.mkdir(parents=True, exist_ok=True)",
        "with tarfile.open(tmp, 'w') as tf:",
        "    for p in sorted(root.rglob('*')):",
        "        rel = p.relative_to(root)",
        "        if '.git' in rel.parts:",
        "            continue",
        "        assert not p.is_symlink(), f'symlink_in_workspace:{rel}'",
        "        tf.add(p, arcname=str(rel), recursive=False)",
        "with tarfile.open(tmp, 'r') as verify_tf:",
        "    for m in verify_tf.getmembers():",
        "        assert not m.issym() and not m.islnk(), 'unsafe_snapshot_link'",
        "os.replace(tmp, dst)",
        "print('SNAP_OK')",
    ])
    res = await session.exec(
        f"python3 -c {shlex.quote(py_snap)} {shlex.quote(session.workdir)} {shlex.quote(snap_path)} {shlex.quote(tmp_snap)} 2>&1"
    )
    return res.get("exit_code") == 0 and "SNAP_OK" in str(res.get("output") or "")


async def _restore_workspace(
    session: taskbridge.Session,
    snap_path: str,
    *,
    inject_backup_fail_after: int = 0,
    inject_install_fail: bool = False,
) -> bool:
    """Lossless staged atomic rollback: never deletes untouched originals on partial move failure."""
    uid = uuid.uuid4().hex[:8]
    stage_dir = f"/tmp/ple_restore_stage_{uid}"
    backup_dir = f"/tmp/ple_restore_backup_{uid}"
    py_restore = "\n".join([
        "import os, pathlib, shutil, sys, tarfile",
        "root = pathlib.Path(sys.argv[1]).resolve()",
        "src = pathlib.Path(sys.argv[2]).resolve()",
        "stage = pathlib.Path(sys.argv[3]).resolve()",
        "backup = pathlib.Path(sys.argv[4]).resolve()",
        "fail_bak_after = int(sys.argv[5])",
        "fail_inst = int(sys.argv[6])",
        "assert src.is_file(), 'missing_snapshot'",
        "stage.mkdir(parents=True, exist_ok=True)",
        "try:",
        "    with tarfile.open(src, 'r') as tf:",
        "        members = tf.getmembers()",
        "        for m in members:",
        "            assert not m.issym() and not m.islnk(), 'unsafe_tar_link'",
        "            target = (stage / m.name).resolve()",
        "            assert target == stage or stage in target.parents, 'unsafe_tar_member'",
        "            tf.extract(m, stage)",
        "    backup.mkdir(parents=True, exist_ok=True)",
        "    moved = []",
        "    installed = []",
        "    try:",
        "        for idx, child in enumerate(sorted(root.iterdir(), key=lambda c: c.name)):",
        "            if child.name == '.git':",
        "                continue",
        "            if fail_bak_after > 0 and idx >= fail_bak_after:",
        "                raise OSError('injected_backup_failure')",
        "            shutil.move(str(child), str(backup / child.name))",
        "            moved.append(child.name)",
        "        if fail_inst:",
        "            raise OSError('injected_install_failure')",
        "        for child in sorted(stage.iterdir(), key=lambda c: c.name):",
        "            shutil.move(str(child), str(root / child.name))",
        "            installed.append(child.name)",
        "    except Exception:",
        "        # Remove ONLY newly installed staged entries; never wipe untouched originals remaining in root",
        "        for name in installed:",
        "            p_inst = root / name",
        "            if p_inst.exists() or p_inst.is_symlink():",
        "                shutil.rmtree(p_inst) if (p_inst.is_dir() and not p_inst.is_symlink()) else p_inst.unlink()",
        "        for name in moved:",
        "            src_b = backup / name",
        "            if src_b.exists() and not (root / name).exists():",
        "                shutil.move(str(src_b), str(root / name))",
        "        raise",
        "finally:",
        "    shutil.rmtree(stage, ignore_errors=True)",
        "    shutil.rmtree(backup, ignore_errors=True)",
        "print('RESTORE_OK')",
    ])
    res = await session.exec(
        f"python3 -c {shlex.quote(py_restore)} "
        f"{shlex.quote(session.workdir)} {shlex.quote(snap_path)} {shlex.quote(stage_dir)} {shlex.quote(backup_dir)} "
        f"{int(inject_backup_fail_after)} {int(bool(inject_install_fail))} 2>&1"
    )
    return res.get("exit_code") == 0 and "RESTORE_OK" in str(res.get("output") or "")


@dataclass
class _AcceptedContainerState:
    """Single atomic bundle binding accepted workspace files, candidate, report, verdict, and messages."""

    snapshot_path: str
    summary: str
    report: VerificationReport | None = None
    present_count: int = 0
    fmt_errs: int = 0
    verdict_pass: bool = False
    passed_hard_ids: set[str] = field(default_factory=set)
    accepted_work_msgs: list[dict[str, Any]] = field(default_factory=list)
    verdict_status: str = "best_effort_unverified"


def _passed_hard_set(rep: VerificationReport | None) -> set[str]:
    if rep is None:
        return set()
    return {
        f.predicate_id
        for f in rep.findings
        if not f.is_auxiliary and f.hard_or_soft == "hard" and f.status == HardGateStatus.PASS
    }


def _is_better_container_state(
    cand_rep: VerificationReport | None,
    cand_present: int,
    cand_fmt_errs: int,
    cand_verdict_pass: bool,
    best: _AcceptedContainerState | None,
    predicates: list[ConstraintPredicate] | None = None,
    task_inputs: dict[str, Any] | None = None,
    strict_non_regression: bool = STRICT_NON_REGRESSION,
) -> bool:
    """Identity-aware container state comparator enforcing `STRICT_NON_REGRESSION`."""
    if best is None:
        return True

    cand_passed_ids = _passed_hard_set(cand_rep)
    if strict_non_regression and best.report is not None and cand_rep is not None:
        # Reject trading away previously passing unrelated hard constraints while remaining infeasible
        if not (cand_rep.all_hard_passed and not best.report.all_hard_passed):
            dropped = best.passed_hard_ids - cand_passed_ids
            if dropped:
                coupled = expand_coupled_variables(
                    best.report.conflicts, predicates or [], task_inputs or {}
                )
                failed_findings = {f.predicate_id: f for f in cand_rep.conflicts}
                unrelated_drops = [
                    pid
                    for pid in dropped
                    if not (
                        pid in failed_findings
                        and set(failed_findings[pid].dependent_variables) & coupled
                    )
                ]
                if unrelated_drops:
                    return False

    def _key(
        rep: VerificationReport | None, n_pres: int, n_err: int, v_pass: bool
    ) -> tuple[int, int, int, int, int, float, int]:
        return (
            1 if (rep is not None and rep.all_hard_passed and n_err == 0 and v_pass) else 0,
            1 if (rep is not None and rep.all_hard_passed) else 0,
            rep.hard_passed if rep is not None else 0,
            -(rep.unknown_count if rep is not None else 0),
            -n_err,
            n_pres,
            -(rep.total_normalized_residual if rep is not None else 0.0),
        )

    return _key(cand_rep, cand_present, cand_fmt_errs, cand_verdict_pass) > _key(
        best.report, best.present_count, best.fmt_errs, best.verdict_pass
    )


async def _run_verification_pass(
    client: openai.AsyncOpenAI,
    session: taskbridge.Session,
    extraction_plan: str,
    summary: str,
    predicates: list[ConstraintPredicate],
    task_inputs: dict[str, Any],
    phase1_errors: list[str],
    round_idx: int,
    until_remaining_sec: float,
) -> tuple[bool, str, VerificationReport | None, int, int]:
    """Executes authoritative on-disk deliverable check, deterministic verify_candidate, and Phase 3 checker."""
    draft: CandidateDraft = extract_candidate_draft(summary)
    present_paths, fmt_errors = await _verify_on_disk_deliverables(session, predicates, draft)
    draft.deliverables_written = present_paths

    # Require non-empty constraints/predicates OR conservation laws (givens alone cannot constitute a ledger)
    has_det_ledger = bool(predicates or task_inputs.get("conservation_laws"))
    det_report: VerificationReport | None = None
    det_feedback = ""
    if has_det_ledger:
        det_report = verify_candidate(draft, predicates, task_inputs)
        await session.log(
            f"checkable-harness det_verify round={round_idx}: hard={det_report.hard_passed}/{det_report.hard_total} unknown={det_report.unknown_count} fmt_errs={len(fmt_errors)}"
        )
        if det_report.conflicts:
            cert = build_conflict_certificate(round_idx, det_report, task_inputs=task_inputs)
            det_feedback = cert.repair_instruction
    else:
        det_feedback = "Phase 1 failed to extract non-empty predicates or conservation laws (empty ledger fails closed)."

    if phase1_errors:
        det_feedback = (
            "Phase 1 constraint extraction errors (cannot treat incomplete ledger as full deterministic verification):\n- "
            + "\n- ".join(phase1_errors[:5])
            + ("\n\n" + det_feedback if det_feedback else "")
        )
    if fmt_errors:
        det_feedback = (
            "On-disk deliverable format/presence failures:\n- "
            + "\n- ".join(fmt_errors)
            + ("\n\n" + det_feedback if det_feedback else "")
        )

    check_msgs = [
        {"role": "system", "content": CHECKER_SYSTEM.format(workdir=session.workdir)},
        {
            "role": "user",
            "content": (
                f"## Task\n{session.instruction}\n\n"
                f"## Extracted Constraints\n{extraction_plan}\n\n"
                f"## Engineer Summary\n{summary}\n\n"
                + (f"## Deterministic Verifier Findings\n{det_feedback}" if det_feedback else "")
            ),
        },
    ]
    verdict = await _run_agent_loop(
        client, session, check_msgs, READ_ONLY_TOOLS, until_remaining_sec, read_only=True
    )
    await session.log(f"checkable-harness phase3 verdict round={round_idx}: {verdict[:600]}")

    clean_verdict = verdict.strip("*_. \r\n\t").upper()
    checker_passed = clean_verdict == "PASS"
    det_ok = (
        has_det_ledger
        and not phase1_errors
        and not det_feedback
        and not fmt_errors
        and (det_report is None or det_report.all_hard_passed)
    )
    passed = checker_passed and det_ok

    feedback = "\n\n".join(
        p
        for p in [
            det_feedback,
            "" if checker_passed else (verdict or "Checker returned empty verdict (fail-closed)."),
        ]
        if p
    )
    return passed, feedback, det_report, len(present_paths), len(fmt_errors)


async def solve_container_task(session: taskbridge.Session) -> str:
    """Runs the 3-phase Checkable Harness with exact atomic workspace snapshot/rollback."""
    client = openai.AsyncOpenAI(max_retries=5, timeout=1800)
    total = session.time_left()

    def until(share: float) -> float:
        return 0.0 if total is None else total * share

    def has_time(wrap_up: float) -> bool:
        left = session.time_left()
        return left is None or left - wrap_up >= MIN_STEP_SEC

    # Phase 1: Read-Only Assumption & Constraint Extraction (fail-closed retry)
    phase1_msgs = [
        {"role": "system", "content": EXTRACTOR_SYSTEM.format(workdir=session.workdir)},
        {"role": "user", "content": session.instruction},
    ]
    extraction_plan = await _run_agent_loop(
        client, session, phase1_msgs, READ_ONLY_TOOLS, until(0.90), read_only=True
    )
    predicates, task_inputs, phase1_errors = parse_extracted_phase1(extraction_plan)
    if (not predicates and not task_inputs.get("conservation_laws")) or phase1_errors:
        phase1_msgs.append(
            {
                "role": "user",
                "content": "Return a valid JSON block containing `deliverables` and non-empty `constraints` (operators <=, >=, ==, <, >, within_rel_tol, no_clash, present).",
            }
        )
        extraction_plan = await _run_agent_loop(
            client, session, phase1_msgs, READ_ONLY_TOOLS, until(0.85), read_only=True
        )
        predicates, task_inputs, phase1_errors = parse_extracted_phase1(extraction_plan)
    await session.log(f"checkable-harness phase1 predicates={len(predicates)} errors={len(phase1_errors)}")

    # Phase 2: Engineering Solver & Deliverable Generation
    base_work_msgs = [
        {"role": "system", "content": ENGINEER_SYSTEM.format(workdir=session.workdir)},
        {
            "role": "user",
            "content": f"{session.instruction}\n\n## Extracted Constraints & Plan\n{extraction_plan}",
        },
    ]
    pending_work_msgs = list(base_work_msgs)
    summary = await _run_agent_loop(
        client, session, pending_work_msgs, TOOLS, until(0.25), final=True
    )

    best_snap = f"/tmp/ple_best_workspace_{uuid.uuid4().hex[:8]}.tar"
    best_state: _AcceptedContainerState | None = None
    rollback_note = ""
    transaction_error = ""

    # Phase 3: Deterministic + Independent Verification + Atomic Workspace Transaction Loop
    for rnd in range(1, MAX_REPAIR_ROUNDS + 2):
        passed, feedback, det_rep, n_present, n_fmt_errs = await _run_verification_pass(
            client,
            session,
            extraction_plan,
            summary,
            predicates,
            task_inputs,
            phase1_errors,
            rnd,
            until(0.12),
        )
        checker_ok = passed or (not feedback)
        is_better = _is_better_container_state(
            det_rep,
            n_present,
            n_fmt_errs,
            checker_ok,
            best_state,
            predicates=predicates,
            task_inputs=task_inputs,
            strict_non_regression=STRICT_NON_REGRESSION,
        )

        if is_better:
            snap_ok = await _snapshot_workspace(session, best_snap)
            if snap_ok:
                best_state = _AcceptedContainerState(
                    snapshot_path=best_snap,
                    summary=summary,
                    report=det_rep,
                    present_count=n_present,
                    fmt_errs=n_fmt_errs,
                    verdict_pass=checker_ok,
                    passed_hard_ids=_passed_hard_set(det_rep),
                    accepted_work_msgs=list(pending_work_msgs),
                    verdict_status="verified" if passed else "best_effort_unverified",
                )
                rollback_note = ""
            else:
                # Commit failed on snapshot failure: NEVER promote summary over uncaptured files!
                transaction_error = f"snapshot_failed_at_round_{rnd}"
                await session.log(f"checkable-harness commit aborted at round={rnd}: {transaction_error}")
                if best_state is not None:
                    restored = await _restore_workspace(session, best_state.snapshot_path)
                    if not restored:
                        transaction_error = f"rollback_failed_after_snapshot_error_round_{rnd}"
                        await session.log(f"checkable-harness {transaction_error}")
                        break
                    summary = best_state.summary
                    pending_work_msgs = list(best_state.accepted_work_msgs)
                    rollback_note = f"[Snapshot commit failed on round {rnd}; restored verified prior workspace.]\n\n"
                passed = False
        elif best_state is not None:
            restored = await _restore_workspace(session, best_state.snapshot_path)
            if not restored:
                transaction_error = f"atomic_restore_failed_at_round_{rnd}"
                await session.log(f"checkable-harness {transaction_error}")
                best_state.verdict_status = "best_effort_unverified"
                break
            summary = best_state.summary
            pending_work_msgs = list(best_state.accepted_work_msgs)
            session.final_message = best_state.summary
            rollback_note = f"[Previous repair round {rnd - 1} regressed and was rolled back to the accepted workspace snapshot.]\n\n"
            await session.log(f"checkable-harness rolled back container workspace at round={rnd} status={best_state.verdict_status}")

        if passed:
            break
        if rnd > MAX_REPAIR_ROUNDS or not has_time(WRAP_UP_SEC):
            break

        base_msgs = best_state.accepted_work_msgs if best_state is not None else pending_work_msgs
        repair_user = {
            "role": "user",
            "content": (
                f"{rollback_note}Targeted Repair Round {rnd} — fix ONLY the verified gaps below while preserving passing deliverables:\n"
                f"{feedback}\n\nUpdate the deliverables and return your updated summary."
            ),
        }
        attempt_msgs = [*base_msgs, repair_user]
        new_summary = await _run_agent_loop(
            client, session, attempt_msgs, TOOLS, WRAP_UP_SEC, final=True
        )
        if new_summary:
            summary = new_summary
            pending_work_msgs = attempt_msgs

    if best_state is not None:
        if transaction_error or best_state.verdict_status != "verified":
            session.final_message = (
                f"{best_state.summary}\n\n"
                f"[Verification Status: {best_state.verdict_status}"
                + (f"; error={transaction_error}]" if transaction_error else "]")
            )
        else:
            session.final_message = best_state.summary
    else:
        err_note = transaction_error or "no_committed_snapshot"
        session.final_message = (
            f"{summary}\n\n[Verification Status: best_effort_unverified; error={err_note}]"
        )
    return session.final_message

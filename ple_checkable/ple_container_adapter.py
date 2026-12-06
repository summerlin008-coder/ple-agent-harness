"""Official PLE container runtime adapter bridging Checkable Harness to `taskbridge.Session`."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import io
import json
import os
import pathlib
import re
import shlex
import uuid
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import openai

import taskbridge
from ple_checkable.dataset_connector import resolve_model_endpoint
from ple_checkable.extractor import _try_parse_json_payload, extract_candidate_draft
from ple_checkable.models import CandidateDraft, ConstraintPredicate, HardGateStatus, VerificationReport
from ple_checkable.verifier import (
    build_conflict_certificate,
    expand_coupled_variables,
    verify_candidate,
)

MODEL = os.environ.get("MODEL_NAME", "gemini-4-neon")
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
REASONING_EFFORT_MODELS = ("gemini", "claude", "glm", "gpt-5", "gpt-6", "o1", "o3", "o4", "deepseek", "kimi", "gpt-oss", "minimax")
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


def _active_model_name() -> str:
    return os.environ.get("MODEL_NAME", MODEL).strip() or "gemini-4-neon"


def _active_effort(model_name: str) -> str | None:
    if not any(tag in model_name.lower() for tag in REASONING_EFFORT_MODELS):
        return None
    env_eff = os.environ.get("REASONING_EFFORT", "").strip()
    if env_eff:
        return env_eff
    return "max" if any(m in model_name.lower() for m in MAX_EFFORT_MODELS) else "high"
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
    if "claude" not in _active_model_name().lower():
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
                "import os, pathlib, sys; "
                "root=pathlib.Path(sys.argv[1]).resolve(); "
                "req=pathlib.Path(sys.argv[2]); "
                "req=req if req.is_absolute() else (root / req); "
                "req.is_symlink() and (_ for _ in ()).throw(RuntimeError('symlink_rejected')); "
                "p=req.resolve(); "
                "(p == root or root in p.parents) or (_ for _ in ()).throw(RuntimeError('path_escapes_workdir')); "
                "out=[]; "
                "[out.append(f'{os.path.join(dp,f)}\\t{os.path.getsize(os.path.join(dp,f))}') "
                "for dp,_,fs in os.walk(str(p), followlinks=False) for f in sorted(fs) "
                "if '.git' not in dp and not os.path.islink(os.path.join(dp,f))]; "
                "print('\\n'.join(out[:250]))"
            )
            res = await session.exec(
                f"python3 -c {shlex.quote(py_list)} {shlex.quote(session.workdir)} {shlex.quote(target_dir)}"
            )
            return _clip(f"exit code {res['exit_code']}\n{res['output']}")
        if name == "bash":
            res = await session.exec(args["command"])
            return _clip(f"exit code {res['exit_code']}\n{res['output']}")
        if name == "read_file":
            req_path = str(args["path"])
            max_read_bytes = 2 * 1024 * 1024
            py_read = "\n".join([
                "import base64, pathlib, sys",
                "def _req(c, m):",
                "    if not c: raise RuntimeError(m)",
                "root = pathlib.Path(sys.argv[1]).resolve()",
                "raw_str = sys.argv[2]",
                "max_b = int(sys.argv[3])",
                "raw_p = pathlib.Path(raw_str)",
                "_req(not raw_p.is_symlink(), 'symlink_rejected')",
                "cand = raw_p if raw_p.is_absolute() else (root / raw_p)",
                "p = cand.resolve()",
                "ok = (p == root or root in p.parents)",
                "if not ok and raw_str.lstrip('/').startswith(('app/', 'filesystem/')):",
                "    cand = root / raw_str.lstrip('/')",
                "    _req(not cand.is_symlink(), 'symlink_rejected')",
                "    p = cand.resolve()",
                "    ok = (p == root or root in p.parents)",
                "_req(ok, 'read_file_escapes_workdir')",
                "_req(not cand.is_symlink(), 'symlink_rejected')",
                "_req(p.is_file(), f'not_regular_file:{raw_str}')",
                "sz = p.stat().st_size",
                "_req(sz <= max_b, f'file_exceeds_2mib:{sz}')",
                "with open(p, 'rb') as fh:",
                "    chunk = fh.read(max_b + 1)",
                "_req(len(chunk) <= max_b, 'file_grew_past_2mib')",
                "print(base64.b64encode(chunk).decode('ascii'))",
            ])
            exec_res = await session.exec(
                f"python3 -c {shlex.quote(py_read)} {shlex.quote(session.workdir)} {shlex.quote(req_path)} {max_read_bytes}"
            )
            if exec_res.get("exit_code") != 0:
                return f"error: read_file failed on container filesystem: {exec_res.get('output', '').strip()[:300]}"
            try:
                b64_line = str(exec_res.get("output") or "").strip().splitlines()[-1]
                data = base64.b64decode(b64_line, validate=True)
            except Exception as exc:
                return f"error: invalid base64 payload reading {req_path}: {exc}"

            low_p = req_path.lower()
            if low_p.endswith((".xlsx", ".docx", ".zip")):
                try:
                    with zipfile.ZipFile(io.BytesIO(data)) as zf:
                        infos = sorted(zf.infolist(), key=lambda i: i.filename)
                        if len(infos) > 250:
                            return f"error: archive {req_path} exceeds 250 entry limit ({len(infos)})"
                        names = [i.filename for i in infos]
                        previews = [f"ARCHIVE({req_path}) entries={names[:40]}"]
                        max_xml_bytes = 512 * 1024
                        for info in infos:
                            xml_name = info.filename
                            if xml_name.endswith(".xml") and (
                                xml_name.startswith(("xl/worksheets/", "word/document", "xl/sharedStrings"))
                                or xml_name == "[Content_Types].xml"
                            ):
                                if info.file_size > max_xml_bytes:
                                    previews.append(f"[{xml_name}] skipped (>512 KiB uncompressed)")
                                    continue
                                with zf.open(info, "r") as zmember:
                                    member_bytes = zmember.read(max_xml_bytes + 1)
                                if len(member_bytes) > max_xml_bytes:
                                    previews.append(f"[{xml_name}] skipped (>512 KiB read stream)")
                                    continue
                                root = ET.fromstring(member_bytes)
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
        active_model = _active_model_name()
        active_effort = _active_effort(active_model)
        create_kwargs: dict[str, Any] = {
            "model": active_model,
            "messages": _marked(messages) if "claude" in active_model.lower() else messages,
            "tools": tools,
            "tool_choice": "none" if wrap_up else "auto",
            "max_completion_tokens": int(os.environ.get("MAX_OUTPUT_TOKENS", str(MAX_OUTPUT_TOKENS))),
        }
        if active_effort is not None:
            create_kwargs["reasoning_effort"] = active_effort
        try:
            reply = await asyncio.wait_for(
                client.chat.completions.create(**create_kwargs),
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
                active_model,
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

    raw_constraints = raw.get("constraints")
    if raw_constraints is not None and not isinstance(raw_constraints, list):
        errors.append(f"`constraints` must be a JSON list (got {type(raw_constraints).__name__})")
        raw_constraints = []
    for idx, c in enumerate(raw_constraints or []):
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

    raw_delivs = raw.get("deliverables")
    if raw_delivs is not None and not isinstance(raw_delivs, list):
        errors.append(f"`deliverables` must be a JSON list (got {type(raw_delivs).__name__})")
        raw_delivs = []
    for d_idx, path in enumerate(raw_delivs or []):
        if isinstance(path, dict):
            raw_p = path.get("path")
            if not isinstance(raw_p, str):
                errors.append(f"deliverables[{d_idx}] object missing string `path`")
                continue
            p_str = raw_p.strip()
        elif isinstance(path, str):
            p_str = path.strip()
        else:
            errors.append(f"deliverables[{d_idx}] invalid deliverable entry type {type(path).__name__}")
            continue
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

    raw_given = raw.get("given")
    if raw_given is not None and not isinstance(raw_given, dict):
        errors.append(f"`given` must be a JSON object (got {type(raw_given).__name__})")
    raw_laws = raw.get("conservation_laws")
    if raw_laws is not None and not isinstance(raw_laws, list):
        errors.append(f"`conservation_laws` must be a JSON list (got {type(raw_laws).__name__})")
    raw_obs = raw.get("obstacles")
    if raw_obs is not None and not isinstance(raw_obs, list):
        errors.append(f"`obstacles` must be a JSON list (got {type(raw_obs).__name__})")

    task_inputs = {
        "given": raw_given if isinstance(raw_given, dict) else {},
        "conservation_laws": raw_laws if isinstance(raw_laws, list) else [],
        "obstacles": raw_obs if isinstance(raw_obs, list) else [],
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
        for fk, fv in draft.final_answer.items():
            if isinstance(fv, dict) and isinstance(fv.get("value"), (int, float)) and not isinstance(fv.get("value"), bool):
                expected_vals.setdefault(str(fk), float(fv["value"]))
            elif isinstance(fv, (int, float)) and not isinstance(fv, bool):
                expected_vals.setdefault(str(fk), float(fv))
    expected_json = json.dumps(expected_vals, sort_keys=True)

    for pred in predicates:
        if pred.operator != "present" or not isinstance(pred.target_value, str):
            continue
        path = pred.target_value
        py_probe = "\n".join([
            "import ast, json, math, pathlib, sys, xml.etree.ElementTree as ET, zipfile",
            "def _req(cond, msg):",
            "    if not cond: raise RuntimeError(msg)",
            "root = pathlib.Path(sys.argv[1]).resolve()",
            "raw_str = sys.argv[2]",
            "raw = pathlib.Path(raw_str)",
            "expected_map = json.loads(sys.argv[3])",
            "req = raw if raw.is_absolute() else (root / raw)",
            "_req(not req.is_symlink(), 'symlink_rejected')",
            "cur = req.parent",
            "while cur != root and cur != cur.parent:",
            "    _req(not cur.is_symlink(), 'symlink_parent_rejected')",
            "    cur = cur.parent",
            "p = req.resolve()",
            "_req(p == root or root in p.parents, 'path_escapes_workdir')",
            "def _walk_nums(obj, out, parent_key=''):",
            "    if isinstance(obj, dict):",
            "        v_raw = obj.get('value')",
            "        if parent_key and isinstance(v_raw, (int, float)) and not isinstance(v_raw, bool) and math.isfinite(v_raw):",
            "            out.setdefault(parent_key, []).append(float(v_raw))",
            "        for kk, vv in obj.items():",
            "            if kk == 'value' and parent_key and isinstance(vv, (int, float)):",
            "                continue",
            "            if isinstance(vv, (int, float)) and not isinstance(vv, bool) and math.isfinite(vv):",
            "                out.setdefault(str(kk), []).append(float(vv))",
            "            elif isinstance(vv, (dict, list)):",
            "                _walk_nums(vv, out, parent_key=str(kk))",
            "    elif isinstance(obj, list):",
            "        for item in obj: _walk_nums(item, out, parent_key='')",
            "def _check_file(fp):",
            "    sz = fp.stat().st_size",
            "    _req(sz > 0, f'empty_file:{fp.name}')",
            "    _req(sz <= 16 * 1024 * 1024, f'deliverable_too_large:{fp.name}:{sz}')",
            "    suf = fp.suffix.lower()",
            "    with open(fp, 'rb') as fh: raw_bytes = fh.read(min(sz, 16 * 1024 * 1024))",
            "    if suf == '.json':",
            "        parsed = json.loads(raw_bytes.decode('utf-8'))",
            "        _req(isinstance(parsed, (dict, list)) and len(parsed) > 0, f'empty_json_deliverable:{fp.name}')",
            "        file_nums = {}",
            "        _walk_nums(parsed, file_nums)",
            "        matched_keys = 0",
            "        for ek, ev in expected_map.items():",
            "            if ek in file_nums:",
            "                matched_keys += 1",
            "                for fv in file_nums[ek]:",
            "                    denom = max(abs(ev), abs(fv), 1e-6)",
            "                    _req(abs(fv - ev) / denom <= 0.015, f'json_contradicts_summary:{ek} file={fv} summary={ev}')",
            "        if expected_map:",
            "            _req(matched_keys > 0, f'json_summary_no_overlapping_keys:{fp.name}')",
            "    if suf == '.py': ast.parse(raw_bytes.decode('utf-8'))",
            "    _req((suf != '.pdf') or raw_bytes.startswith(b'%PDF-'), f'bad_pdf_header:{fp.name}')",
            "    _req((suf != '.ifc') or (b'ISO-10303-21' in raw_bytes[:256]), f'bad_ifc_header:{fp.name}')",
            "    _req((suf not in ('.zip', '.xlsx', '.docx')) or zipfile.is_zipfile(fp), f'bad_zip_container:{fp.name}')",
            "    if suf in ('.xlsx', '.docx'):",
            "        def _read_zip_xml(zf_obj, info_obj):",
            "            _req(info_obj.file_size <= 524288, f'zip_xml_too_large:{info_obj.filename}')",
            "            with zf_obj.open(info_obj, 'r') as zmf:",
            "                xb = zmf.read(524289)",
            "            _req(len(xb) <= 524288, f'zip_xml_stream_exceeded:{info_obj.filename}')",
            "            return ET.fromstring(xb)",
            "        with zipfile.ZipFile(fp) as zf:",
            "            by_name = {inf.filename: inf for inf in zf.infolist()}",
            "            _req('[Content_Types].xml' in by_name, f'missing_ooxml_content_types:{fp.name}')",
            "            _read_zip_xml(zf, by_name['[Content_Types].xml'])",
            "            if suf == '.xlsx':",
            "                _req('xl/workbook.xml' in by_name, f'missing_xlsx_workbook:{fp.name}')",
            "                _read_zip_xml(zf, by_name['xl/workbook.xml'])",
            "            if suf == '.docx':",
            "                _req('word/document.xml' in by_name, f'missing_docx_document:{fp.name}')",
            "                _read_zip_xml(zf, by_name['word/document.xml'])",
            "if raw_str.endswith('/'):",
            "    _req(p.is_dir(), 'not_directory')",
            "    files = [fp for fp in sorted(p.rglob('*')) if fp.is_file() and not fp.is_symlink() and '.git' not in fp.parts]",
            "    _req(len(files) > 0, 'empty_deliverable_dir')",
            "    _req(len(files) <= 2000, f'directory_exceeds_2000_files:{len(files)}')",
            "    for fp in files:",
            "        _check_file(fp)",
            "else:",
            "    _req(p.is_file(), 'not_regular_file')",
            "    _check_file(p)",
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


async def _snapshot_workspace(
    session: taskbridge.Session,
    snap_path: str,
    *,
    digest_out: dict[str, str] | None = None,
) -> bool:
    """Captures a staged tarball snapshot & returns host-retained archive + tree SHA-256 digests."""
    tmp_snap = f"{snap_path}.tmp.{uuid.uuid4().hex[:8]}"
    py_snap = "\n".join([
        "import hashlib, os, pathlib, sys, tarfile",
        "def _req(cond, msg):",
        "    if not cond: raise RuntimeError(msg)",
        "root = pathlib.Path(sys.argv[1]).resolve()",
        "dst = pathlib.Path(sys.argv[2]).resolve()",
        "tmp = pathlib.Path(sys.argv[3]).resolve()",
        "dst.parent.mkdir(parents=True, exist_ok=True)",
        "tree_hasher = hashlib.sha256()",
        "with tarfile.open(tmp, 'w') as tf:",
        "    for p in sorted(root.rglob('*')):",
        "        rel = p.relative_to(root)",
        "        if '.git' in rel.parts:",
        "            continue",
        "        _req(not p.is_symlink(), f'symlink_in_workspace:{rel}')",
        "        if p.is_file():",
        "            fh = hashlib.sha256(p.read_bytes()).hexdigest()",
        "            tree_hasher.update(f'{rel.as_posix()}:{fh}\\n'.encode('utf-8'))",
        "        elif p.is_dir():",
        "            tree_hasher.update(f'{rel.as_posix()}/\\n'.encode('utf-8'))",
        "        tf.add(p, arcname=str(rel), recursive=False)",
        "with tarfile.open(tmp, 'r') as verify_tf:",
        "    for m in verify_tf.getmembers():",
        "        _req(not m.issym() and not m.islnk(), 'unsafe_snapshot_link')",
        "tar_sha = hashlib.sha256(tmp.read_bytes()).hexdigest()",
        "tree_sha = tree_hasher.hexdigest()",
        "os.replace(tmp, dst)",
        "print(f'SNAP_OK {tar_sha} {tree_sha}')",
    ])
    res = await session.exec(
        f"python3 -c {shlex.quote(py_snap)} {shlex.quote(session.workdir)} {shlex.quote(snap_path)} {shlex.quote(tmp_snap)} 2>&1"
    )
    out = str(res.get("output") or "")
    m = re.search(r"SNAP_OK\s+([0-9a-f]{64})\s+([0-9a-f]{64})", out)
    ok = bool(res.get("exit_code") == 0 and m is not None)
    if ok and m is not None and digest_out is not None:
        digest_out["tar_sha256"] = m.group(1)
        digest_out["tree_sha256"] = m.group(2)
    return ok


async def _restore_workspace(
    session: taskbridge.Session,
    snap_path: str,
    *,
    expected_tar_sha256: str = "",
    expected_tree_sha256: str = "",
    require_digests: bool = False,
    inject_backup_fail_after: int = 0,
    inject_install_fail: bool = False,
    inject_recovery_fail: bool = False,
) -> bool:
    """Staged rollback verifying snapshot archive & restored tree digests against host-retained hashes."""
    if require_digests and (not expected_tar_sha256 or not expected_tree_sha256):
        return False
    uid = uuid.uuid4().hex[:8]
    stage_dir = f"/tmp/ple_restore_stage_{uid}"
    backup_dir = f"/tmp/ple_restore_backup_{uid}"
    py_restore = "\n".join([
        "import hashlib, os, pathlib, shutil, sys, tarfile",
        "def _req(cond, msg):",
        "    if not cond: raise RuntimeError(msg)",
        "root = pathlib.Path(sys.argv[1]).resolve()",
        "src = pathlib.Path(sys.argv[2]).resolve()",
        "stage = pathlib.Path(sys.argv[3]).resolve()",
        "backup = pathlib.Path(sys.argv[4]).resolve()",
        "fail_bak_after = int(sys.argv[5])",
        "fail_inst = int(sys.argv[6])",
        "fail_rec = int(sys.argv[7])",
        "exp_tar = sys.argv[8]",
        "exp_tree = sys.argv[9]",
        "_req(src.is_file(), 'missing_snapshot')",
        "if exp_tar:",
        "    actual_tar = hashlib.sha256(src.read_bytes()).hexdigest()",
        "    _req(actual_tar == exp_tar, f'snapshot_tampered:{actual_tar}!={exp_tar}')",
        "stage.mkdir(parents=True, exist_ok=True)",
        "restore_committed = False",
        "try:",
        "    with tarfile.open(src, 'r') as tf:",
        "        members = tf.getmembers()",
        "        for m in members:",
        "            _req(not m.issym() and not m.islnk(), 'unsafe_tar_link')",
        "            target = (stage / m.name).resolve()",
        "            _req(target == stage or stage in target.parents, 'unsafe_tar_member')",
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
        "        if exp_tree:",
        "            th = hashlib.sha256()",
        "            for p in sorted(root.rglob('*')):",
        "                rel = p.relative_to(root)",
        "                if '.git' in rel.parts:",
        "                    continue",
        "                _req(not p.is_symlink(), f'restored_symlink:{rel}')",
        "                if p.is_file():",
        "                    th.update(f'{rel.as_posix()}:{hashlib.sha256(p.read_bytes()).hexdigest()}\\n'.encode('utf-8'))",
        "                elif p.is_dir():",
        "                    th.update(f'{rel.as_posix()}/\\n'.encode('utf-8'))",
        "            _req(th.hexdigest() == exp_tree, 'restored_tree_digest_mismatch')",
        "        restore_committed = True",
        "    except Exception:",
        "        # Remove ONLY newly installed staged entries; never wipe untouched originals remaining in root",
        "        for name in installed:",
        "            p_inst = root / name",
        "            if p_inst.exists() or p_inst.is_symlink():",
        "                shutil.rmtree(p_inst) if (p_inst.is_dir() and not p_inst.is_symlink()) else p_inst.unlink()",
        "        for idx_rec, name in enumerate(moved):",
        "            if fail_rec and idx_rec >= 0:",
        "                raise OSError(f'recovery_failed_backup_preserved:{backup}')",
        "            src_b = backup / name",
        "            if src_b.exists() and not (root / name).exists():",
        "                shutil.move(str(src_b), str(root / name))",
        "        raise",
        "finally:",
        "    shutil.rmtree(stage, ignore_errors=True)",
        "    if restore_committed or (backup.exists() and not any(backup.iterdir())):",
        "        shutil.rmtree(backup, ignore_errors=True)",
        "print('RESTORE_OK')",
    ])
    res = await session.exec(
        f"python3 -c {shlex.quote(py_restore)} "
        f"{shlex.quote(session.workdir)} {shlex.quote(snap_path)} {shlex.quote(stage_dir)} {shlex.quote(backup_dir)} "
        f"{int(inject_backup_fail_after)} {int(bool(inject_install_fail))} {int(bool(inject_recovery_fail))} "
        f"{shlex.quote(expected_tar_sha256)} {shlex.quote(expected_tree_sha256)} 2>&1"
    )
    return res.get("exit_code") == 0 and "RESTORE_OK" in str(res.get("output") or "")


@dataclass
class _AcceptedContainerState:
    """Single atomic bundle binding accepted workspace files, digests, candidate, report, feedback, and messages."""

    snapshot_path: str
    summary: str
    tar_sha256: str = ""
    tree_sha256: str = ""
    feedback: str = ""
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
            cert = build_conflict_certificate(
                round_idx,
                det_report,
                task_inputs=task_inputs,
                predicates=predicates,
                draft=draft,
            )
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


def _build_container_openai_client() -> openai.AsyncOpenAI:
    """Constructs the AsyncOpenAI client from the canonical `resolve_model_endpoint` configuration."""
    cfg = resolve_model_endpoint()
    kwargs: dict[str, Any] = {"max_retries": 5, "timeout": 1800}
    if cfg.get("api_key"):
        kwargs["api_key"] = cfg["api_key"]
    if cfg.get("base_url"):
        kwargs["base_url"] = cfg["base_url"]
    return openai.AsyncOpenAI(**kwargs)


async def solve_container_task(session: taskbridge.Session) -> str:
    """Runs the 3-phase Checkable Harness with cryptographic-digest staged workspace snapshot/restore."""
    total = session.time_left()

    def until(share: float) -> float:
        return 0.0 if total is None else total * share

    def has_time(wrap_up: float) -> bool:
        left = session.time_left()
        return left is None or left - wrap_up >= MIN_STEP_SEC

    best_snap = f"/tmp/ple_best_workspace_{uuid.uuid4().hex[:8]}.tar"
    best_state: _AcceptedContainerState | None = None
    rollback_note = ""
    transaction_error = ""
    summary = getattr(session, "final_message", "") or ""
    extraction_plan = ""
    predicates: list[ConstraintPredicate] = []
    task_inputs: dict[str, Any] = {}
    phase1_errors: list[str] = []

    try:
        client = _build_container_openai_client()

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

        # Phase 3: Deterministic + Independent Verification + Staged Best-Effort Rollback Loop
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
                snap_digests: dict[str, str] = {}
                # Always snapshot into a fresh unique archive path so a failed ack NEVER overwrites best_state's archive
                cand_snap = f"/tmp/ple_best_workspace_{uuid.uuid4().hex[:10]}.tar"
                snap_ok = await _snapshot_workspace(session, cand_snap, digest_out=snap_digests)
                if snap_ok and snap_digests.get("tar_sha256") and snap_digests.get("tree_sha256"):
                    old_snap = best_state.snapshot_path if best_state is not None else ""
                    best_state = _AcceptedContainerState(
                        snapshot_path=cand_snap,
                        summary=summary,
                        tar_sha256=snap_digests["tar_sha256"],
                        tree_sha256=snap_digests["tree_sha256"],
                        feedback=feedback,
                        report=det_rep,
                        present_count=n_present,
                        fmt_errs=n_fmt_errs,
                        verdict_pass=checker_ok,
                        passed_hard_ids=_passed_hard_set(det_rep),
                        accepted_work_msgs=list(pending_work_msgs),
                        verdict_status="verified" if passed else "best_effort_unverified",
                    )
                    rollback_note = ""
                    if old_snap and old_snap != cand_snap:
                        await session.exec(f"rm -f {shlex.quote(old_snap)}")
                else:
                    await session.exec(f"rm -f {shlex.quote(cand_snap)}")
                    transaction_error = f"snapshot_or_digest_failed_at_round_{rnd}"
                    await session.log(f"checkable-harness commit aborted at round={rnd}: {transaction_error}")
                    if best_state is not None:
                        restored = await _restore_workspace(
                            session,
                            best_state.snapshot_path,
                            expected_tar_sha256=best_state.tar_sha256,
                            expected_tree_sha256=best_state.tree_sha256,
                            require_digests=True,
                        )
                        if not restored:
                            transaction_error = f"rollback_failed_after_snapshot_error_round_{rnd}"
                            await session.log(f"checkable-harness {transaction_error}")
                            break
                        summary = best_state.summary
                        feedback = best_state.feedback
                        pending_work_msgs = list(best_state.accepted_work_msgs)
                        rollback_note = f"[Snapshot commit failed on round {rnd}; restored verified prior workspace.]\n\n"
                    passed = False
            elif best_state is not None:
                restored = await _restore_workspace(
                    session,
                    best_state.snapshot_path,
                    expected_tar_sha256=best_state.tar_sha256,
                    expected_tree_sha256=best_state.tree_sha256,
                    require_digests=True,
                )
                if not restored:
                    transaction_error = f"staged_restore_failed_at_round_{rnd}"
                    await session.log(f"checkable-harness {transaction_error}")
                    best_state.verdict_status = "best_effort_unverified"
                    break
                summary = best_state.summary
                feedback = best_state.feedback
                pending_work_msgs = list(best_state.accepted_work_msgs)
                session.final_message = best_state.summary
                rollback_note = f"[Previous repair round {rnd - 1} regressed and was rolled back to the accepted workspace snapshot.]\n\n"
                await session.log(f"checkable-harness rolled back container workspace at round={rnd} status={best_state.verdict_status}")

            if passed:
                break
            if rnd > MAX_REPAIR_ROUNDS or not has_time(WRAP_UP_SEC):
                break

            base_msgs = best_state.accepted_work_msgs if best_state is not None else pending_work_msgs
            active_feedback = best_state.feedback if best_state is not None else feedback
            repair_user = {
                "role": "user",
                "content": (
                    f"{rollback_note}Targeted Repair Round {rnd} — fix ONLY the verified gaps below while preserving passing deliverables:\n"
                    f"{active_feedback}\n\nUpdate the deliverables and return your updated summary."
                ),
            }
            attempt_msgs = [*base_msgs, repair_user]
            new_summary = await _run_agent_loop(
                client, session, attempt_msgs, TOOLS, WRAP_UP_SEC, final=True
            )
            if not (new_summary or "").strip():
                await session.log(f"checkable-harness empty repair response at round={rnd}; treating as aborted repair")
                if best_state is not None:
                    restored = await _restore_workspace(
                        session,
                        best_state.snapshot_path,
                        expected_tar_sha256=best_state.tar_sha256,
                        expected_tree_sha256=best_state.tree_sha256,
                        require_digests=True,
                    )
                    if not restored:
                        transaction_error = f"restore_failed_after_empty_repair_round_{rnd}"
                        best_state.verdict_status = "best_effort_unverified"
                        break
                    summary = best_state.summary
                    pending_work_msgs = list(best_state.accepted_work_msgs)
                    session.final_message = best_state.summary
                    rollback_note = f"[Empty repair reply on round {rnd} discarded and workspace restored.]\n\n"
                else:
                    transaction_error = f"empty_repair_round_{rnd}"
                    break
            else:
                summary = new_summary
                pending_work_msgs = attempt_msgs
    except Exception as exc:
        transaction_error = f"loop_exception:{type(exc).__name__}"
        await session.log(f"checkable-harness exception during repair loop: {transaction_error}: {exc}")
        if best_state is not None:
            try:
                restored = await _restore_workspace(
                    session,
                    best_state.snapshot_path,
                    expected_tar_sha256=best_state.tar_sha256,
                    expected_tree_sha256=best_state.tree_sha256,
                    require_digests=True,
                )
            except Exception as rec_exc:
                restored = False
                transaction_error = f"restore_exception_{type(rec_exc).__name__}_after_{transaction_error}"
            if not restored and "restore_" not in transaction_error:
                transaction_error = f"restore_failed_after_{transaction_error}"
            best_state.verdict_status = "best_effort_unverified"
    finally:
        verified_ok = bool(best_state is not None and not transaction_error and best_state.verdict_status == "verified")
        try:
            setattr(session, "verified_passed", verified_ok)
        except Exception:
            pass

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

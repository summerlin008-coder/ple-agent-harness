"""Official PLE container runtime adapter bridging Checkable Harness to `taskbridge.Session`."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

import openai

import taskbridge
from ple_checkable.extractor import extract_candidate_draft
from ple_checkable.models import CandidateDraft, ConstraintPredicate
from ple_checkable.verifier import build_conflict_certificate, verify_candidate

MODEL = os.environ.get("MODEL_NAME", "gemini-4-neon")
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
MAX_REPAIR_ROUNDS = int(os.environ.get("MAX_REPAIR_ROUNDS", "3"))
CACHE_MARK = "claude" in MODEL.lower()
RESULT_CHARS = 24_000
WRAP_UP_SEC = 240
MIN_STEP_SEC = 120
RETRY_WAITS = (5, 15, 30, 60, 120)
CUT_KEEP = 1000
MAX_NUDGES = 3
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
Use read-only tools (`bash`, `read_file`) and any MCP tools to inspect the task prompt and ALL files in {workdir}.
Do NOT create or modify files yet.
Return a compact JSON block listing:
1. `deliverables`: exact file paths and required formats (.ifc, .docx, .xlsx, .pdf, .py, .zip, etc.).
2. `constraints`: array of governing physical, geometric, code, and unit constraints (`id`, `quantity`, `unit`, `operator`, `target_value`, `code_clause`, `description`).
3. `plan`: ordered step-by-step calculation and verification plan."""

ENGINEER_SYSTEM = """You are Phase 2 (Solver & Deliverable Builder) of a Checkable Engineering Harness inside a Linux container (workdir: {workdir}, no internet).
Compute all numbers with Python scripts rather than by hand, check unit conversions explicitly (in vs ft, kips vs lbf, deltaF vs degF, 3-phase sqrt(3)), write every requested deliverable at its exact path, and verify each written file by reopening/reading it in bash.
When finished, reply with:
1. A ```json block containing `claims`, `design_variables`, `routing_boxes` (if spatial), and `deliverables_written` so our deterministic verifier can audit your values.
2. A concise summary of each deliverable path and verified result."""

CHECKER_SYSTEM = """You are Phase 3 (Independent Engineering Verifier) inside a Linux container (workdir: {workdir}).
Inspect the actual deliverable files on disk using `bash` and `read_file`. Recompute key engineering checks and verify exact file paths, schema, non-placeholder completeness, units, equilibrium/conservation closure, and code bounds.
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
READ_ONLY_TOOLS = TOOLS[:2]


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


async def _run_container_tool(session: taskbridge.Session, fn: dict[str, Any]) -> str:
    name = fn["name"]
    try:
        args = json.loads(fn["arguments"] or "{}")
        if not isinstance(args, dict):
            raise TypeError("arguments must be a JSON object")
        fn["arguments"] = json.dumps(args, allow_nan=False)
    except (TypeError, ValueError) as exc:
        fn["arguments"] = "{}"
        return f"error: invalid JSON tool arguments ({exc})"

    try:
        if name == "bash":
            res = await session.exec(args["command"])
            return _clip(f"exit code {res['exit_code']}\n{res['output']}")
        if name == "read_file":
            data = await session.read_file(args["path"])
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
            result = await _run_container_tool(session, call["function"])
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


def _parse_extracted_predicates(plan_text: str) -> list[ConstraintPredicate]:
    """Extracts structured ConstraintPredicates if Phase 1 emitted valid JSON constraints."""
    draft = extract_candidate_draft(plan_text)
    raw = None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", plan_text, re.DOTALL | re.IGNORECASE)
    if m:
        try:
            raw = json.loads(m.group(1))
        except json.JSONDecodeError:
            raw = None
    if not isinstance(raw, dict):
        return []
    preds: list[ConstraintPredicate] = []
    for idx, c in enumerate(raw.get("constraints") or []):
        if not isinstance(c, dict) or "quantity" not in c:
            continue
        op = c.get("operator", "<=")
        if op not in ("<=", ">=", "==", "<", ">", "within_rel_tol", "no_clash", "present"):
            op = "<="
        preds.append(
            ConstraintPredicate(
                id=str(c.get("id") or f"C{idx + 1}"),
                source_span="phase1_extraction",
                hard_or_soft="hard",
                law_category=c.get("law_category", "code_limit")
                if c.get("law_category")
                in ("dimensional", "conservation", "equilibrium", "code_limit", "boundary", "clash", "deliverable", "convention")
                else "code_limit",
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
    _ = draft
    return preds


async def solve_container_task(session: taskbridge.Session) -> str:
    """Runs the 3-phase Checkable Harness inside an isolated PLE task container."""
    client = openai.AsyncOpenAI(max_retries=5, timeout=1800)
    total = session.time_left()

    def until(share: float) -> float:
        return 0.0 if total is None else total * share

    def has_time(wrap_up: float) -> bool:
        left = session.time_left()
        return left is None or left - wrap_up >= MIN_STEP_SEC

    # Phase 1: Assumption & Constraint Extraction
    phase1_msgs = [
        {"role": "system", "content": EXTRACTOR_SYSTEM.format(workdir=session.workdir)},
        {"role": "user", "content": session.instruction},
    ]
    extraction_plan = await _run_agent_loop(
        client, session, phase1_msgs, READ_ONLY_TOOLS, until(0.90)
    )
    await session.log(f"checkable-harness phase1 plan: {extraction_plan[:800]}")
    predicates = _parse_extracted_predicates(extraction_plan)

    # Phase 2: Engineering Solver & Deliverable Generation
    work_msgs = [
        {"role": "system", "content": ENGINEER_SYSTEM.format(workdir=session.workdir)},
        {
            "role": "user",
            "content": f"{session.instruction}\n\n## Extracted Constraints & Plan\n{extraction_plan}",
        },
    ]
    summary = await _run_agent_loop(
        client, session, work_msgs, TOOLS, until(0.25), final=True
    )

    # Phase 3: Deterministic Verification + Bounded Targeted Repair Loop
    for rnd in range(1, MAX_REPAIR_ROUNDS + 1):
        if not has_time(until(0.12)):
            break

        draft: CandidateDraft = extract_candidate_draft(summary)
        # Verify on-disk deliverable paths in task container deterministically
        for pred in predicates:
            if pred.operator == "present" and isinstance(pred.target_value, str):
                chk = await session.exec(f"test -s {json.dumps(pred.target_value)} && echo PRESENT || echo MISSING")
                if "PRESENT" in chk.get("output", "") and pred.target_value not in draft.deliverables_written:
                    draft.deliverables_written.append(pred.target_value)

        det_feedback = ""
        if predicates:
            det_report = verify_candidate(draft, predicates, {})
            await session.log(
                f"checkable-harness det_verify round={rnd}: hard={det_report.hard_passed}/{det_report.hard_total} unknown={det_report.unknown_count}"
            )
            if det_report.conflicts:
                cert = build_conflict_certificate(rnd, det_report)
                det_feedback = cert.repair_instruction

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
            client, session, check_msgs, READ_ONLY_TOOLS, until(0.12)
        )
        await session.log(f"checkable-harness phase3 verdict round={rnd}: {verdict[:600]}")

        clean_verdict = verdict.strip("*_. \r\n\t").upper()
        if not det_feedback and clean_verdict in ("", "PASS"):
            break
        if not has_time(WRAP_UP_SEC):
            break

        repair_prompt = "\n\n".join(p for p in [det_feedback, verdict if clean_verdict != "PASS" else ""] if p)
        work_msgs.append(
            {
                "role": "user",
                "content": (
                    f"Targeted Repair Round {rnd} — fix ONLY the verified gaps below while preserving passing deliverables:\n"
                    f"{repair_prompt}\n\nUpdate the deliverables and return your updated summary."
                ),
            }
        )
        summary = (
            await _run_agent_loop(client, session, work_msgs, TOOLS, WRAP_UP_SEC, final=True)
            or summary
        )

    return summary or session.final_message

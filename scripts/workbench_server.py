"""Local HTTP server for the Checkable PLE Diagnostic & Ablation Workbench."""

from __future__ import annotations

import argparse
import json
import mimetypes
import pathlib
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from ple_checkable.dataset_connector import (
    load_official_dev_reference,
    load_public_verification_suite,
    probe_dataset_access,
)
from ple_checkable.eval_engine import compute_ple_score
from ple_checkable.extractor import extract_candidate_draft, extract_constraint_ledger
from ple_checkable.harness_loop import extract_task_inputs
from ple_checkable.verifier import build_conflict_certificate, verify_candidate

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results"
WORKBENCH_DIST = REPO_ROOT / "workbench" / "dist"


def _load_available_reports() -> dict[str, Any]:
    reports: dict[str, Any] = {}
    for name in ("ablation_live_gpt4o_mini.json", "ablation_fault_injection.json", "ablation_report.json"):
        p = RESULTS_DIR / name
        if p.exists():
            reports[name.replace(".json", "")] = json.loads(p.read_text(encoding="utf-8"))
    return reports


def _load_official_dev_eval() -> dict[str, Any] | None:
    for name in ("official_ple_dev_eval.json", "official_ple_dev_gate.json"):
        p = RESULTS_DIR / name
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


class WorkbenchHandler(SimpleHTTPRequestHandler):
    """Serves API endpoints and built Workbench static assets."""

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy per-asset access logs while keeping clean errors
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._send_json({"ok": True, "service": "checkable-ple-workbench"})
            return
        if parsed.path == "/api/ablation":
            self._send_json(
                {
                    "reports": _load_available_reports(),
                    "suite": load_public_verification_suite(),
                }
            )
            return
        if parsed.path == "/api/official-ref":
            self._send_json(load_official_dev_reference())
            return
        if parsed.path == "/api/dataset-status":
            status = probe_dataset_access()
            status["official_dev_eval"] = _load_official_dev_eval()
            self._send_json(status)
            return

        # Serve static React build from workbench/dist
        if not WORKBENCH_DIST.exists():
            self._send_json(
                {"error": "workbench/dist not built yet. Run `npm --prefix workbench run build`."},
                status=404,
            )
            return
        rel = parsed.path.lstrip("/") or "index.html"
        target = (WORKBENCH_DIST / rel).resolve()
        if not str(target).startswith(str(WORKBENCH_DIST.resolve())) or not target.is_file():
            target = WORKBENCH_DIST / "index.html"
        data = target.read_bytes()
        ctype, _ = mimetypes.guess_type(str(target))
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/verify":
            self._send_json({"error": "Not found"}, status=404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, status=400)
            return

        task_id = str(body.get("task_id") or "")
        suite = load_public_verification_suite()
        task_spec = next((t for t in suite["tasks"] if t["id"] == task_id), None)
        if task_spec is None:
            self._send_json({"error": f"Unknown suite task_id: {task_id}"}, status=404)
            return

        candidate_payload = body.get("candidate") or {}
        draft = extract_candidate_draft(candidate_payload)
        preds = extract_constraint_ledger(task_spec)
        task_inputs = extract_task_inputs(task_spec)
        report = verify_candidate(draft, preds, task_inputs)
        p_frac, hard_g, o_prime, score = compute_ple_score(report, draft, task_spec)
        cert = build_conflict_certificate(1, report, task_inputs=task_inputs) if report.conflicts else None
        self._send_json(
            {
                "task_id": task_id,
                "verification": report.model_dump(mode="json"),
                "ple_score": {
                    "p": p_frac,
                    "G": hard_g,
                    "O_prime": o_prime,
                    "s": score,
                },
                "conflict_certificate": cert.model_dump(mode="json") if cert else None,
            }
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local Checkable PLE Diagnostic Workbench server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), WorkbenchHandler)
    print(f"Checkable PLE Workbench listening at http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

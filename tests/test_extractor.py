"""Tests for task-agnostic assumption & quantity extraction."""

from ple_checkable.extractor import extract_candidate_draft, extract_constraint_ledger


def test_extract_constraint_ledger_includes_constraints_and_deliverables():
    spec = {
        "id": "any-generic-task",
        "constraints": [
            {
                "id": "C1",
                "quantity": "dc_ratio",
                "unit": "ratio",
                "operator": "<=",
                "target_value": 1.0,
                "code_clause": "AISC 360",
            }
        ],
        "deliverables": ["output/calc.json"],
    }
    preds = extract_constraint_ledger(spec)
    assert len(preds) == 2
    assert preds[0].id == "C1"
    assert preds[1].operator == "present"
    assert preds[1].target_value == "output/calc.json"


def test_extract_candidate_draft_from_fenced_json():
    raw = """Here is the calculation:
```json
{
  "assumptions": ["Dry backfill, no hydrostatic uplift"],
  "claims": [
    {
      "step_id": "S1",
      "variable": "M_u",
      "value": 2188.8,
      "unit": "kip*in",
      "formula": "(w_u * L^2 / 2 + P_u * L) * 12",
      "inputs_used": {"w_u": 1.2, "L": 12.0, "P_u": 8.0},
      "temperature_mode": "delta"
    }
  ],
  "design_variables": {"Z_x": 54.0},
  "deliverables_written": ["output/calc.json"],
  "summary": "Verified."
}
```"""
    draft = extract_candidate_draft(raw)
    assert len(draft.claims) == 1
    assert draft.claims[0].value == 2188.8
    assert draft.claims[0].temperature_mode == "delta"
    assert draft.design_variables["M_u"] == 2188.8
    assert draft.design_variables["Z_x"] == 54.0


def test_extract_candidate_draft_markdown_fallback():
    raw = "V_total = 76.8 kips\nv_max = 480.0 plf"
    draft = extract_candidate_draft(raw)
    assert draft.design_variables["V_total"] == 76.8
    assert draft.design_variables["v_max"] == 480.0
    assert draft.claims[1].unit == "plf"


def test_extract_candidate_draft_sanitizes_inline_arithmetic_in_json():
    raw = """```json
{
  "claims": [
    {"step_id": "S1", "variable": "x_arm", "value": 5.83, "unit": "ft", "inputs_used": {"B": 10.6, "x": 0.55 * 10.6}}
  ],
  "design_variables": {"x_arm": 0.55 * 10.6,},
  "deliverables_written": ["output/shoring_verify.json"]
}
```"""
    draft = extract_candidate_draft(raw)
    assert abs(draft.design_variables["x_arm"] - 5.83) < 1e-6
    assert abs(draft.claims[0].inputs_used["x"] - 5.83) < 1e-6

    # Parenthesized inline arithmetic must also parse safely
    raw_paren = '{"design_variables": {"FS_slide": (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904),}}'
    draft2 = extract_candidate_draft(raw_paren)
    assert abs(draft2.design_variables["FS_slide"] - (0.55 * 2.4 * 10.7) / (2.87712 + 0.95904)) < 1e-5

    # Mixed numeric * quoted-identifier expression inside inputs_used (observed in live GPT runs)
    raw_sym = '{"claims": [{"step_id": "S1", "variable": "M_r", "value": 13.2, "unit": "kip*ft", "inputs_used": {"x_arm": 0.55 * "B_ft"}}], "design_variables": {"B_ft": 10.7}}'
    draft3 = extract_candidate_draft(raw_sym)
    assert draft3.design_variables["B_ft"] == 10.7
    assert draft3.design_variables["M_r"] == 13.2


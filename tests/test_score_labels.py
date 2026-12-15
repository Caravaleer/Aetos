"""Hand-label scoring: label parsing, metrics, and reading the labelling workbook (offline)."""

from __future__ import annotations

import json

import pytest

from evals import make_labelling_sheet, score_labels
from evals.score_labels import band, consensus_trl, parse_label_row, score, technology_matches


def _row(**overrides):
    base = {"id": "x1", "applies": "Y", "trl": 4, "technologies": "self-attention; Word2vec",
            "confidence": "H", "notes": ""}
    return {**base, **overrides}


def test_parse_label_row_accepts_valid_rows():
    label, error = parse_label_row(_row())
    assert error is None
    assert label["trl"] == 4 and label["technologies"] == ["self-attention", "Word2vec"]
    na, error = parse_label_row(_row(applies="n", trl=None))
    assert error is None and na["applies"] is False and na["trl"] is None


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"applies": "maybe"}, "Y or N"),
        ({"trl": 12}, "1-9"),
        ({"trl": None}, "no TRL given"),
        ({"applies": "N", "trl": 3}, "a TRL was given"),
        ({"confidence": "X"}, "H, M or L"),
    ],
)
def test_parse_label_row_reports_errors(overrides, message):
    label, error = parse_label_row(_row(**overrides))
    assert label is None and message in error


def test_unlabelled_rows_are_skipped_not_errors():
    assert parse_label_row(_row(applies=None, trl=None)) == (None, None)


def test_band_and_consensus():
    assert [band(t) for t in (1, 3, 4, 6, 7, 9)] == [score_labels.BANDS[i] for i in (0, 0, 1, 1, 2, 2)]
    assert consensus_trl([4, 6, 5]) == 5
    assert consensus_trl([3, 4]) == 3  # lower median on ties
    assert consensus_trl([0, 0]) is None


def test_technology_matching_uses_grounding_normalisation():
    assert technology_matches("Word2vec", "word2vec embeddings")
    assert technology_matches("MoS2", "MoS$_2$")
    assert technology_matches("self-attention", "Self Attention")
    assert not technology_matches("blockchain", "federated learning")


def test_score_computes_accuracy_consistency_and_applicability():
    labels = [
        {"id": "a", "applies": True, "trl": 4, "technologies": ["Word2vec"], "confidence": "H", "notes": ""},
        {"id": "b", "applies": True, "trl": 7, "technologies": [], "confidence": "M", "notes": ""},
        {"id": "c", "applies": False, "trl": None, "technologies": [], "confidence": "H", "notes": ""},
    ]
    ok = lambda trl, techs=(): {"status": "ok", "TRL": trl, "technologies": list(techs)}  # noqa: E731
    predictions = {
        "a": [ok(4, ["word2vec"]), ok(4, ["word2vec"]), ok(5)],
        "b": [ok(3), ok(3), ok(3)],
        "c": [ok(2), ok(2), ok(2)],
    }
    m = score(labels, predictions)
    assert m["overall"]["n"] == 2
    assert m["overall"]["exact"] == 0.5          # a: 4 == 4, b: 3 != 7
    assert m["overall"]["within_1"] == 0.5
    assert m["overall"]["band"] == 0.5           # b: deployment labelled, research predicted
    assert m["overall"]["bias"] == -2.0          # (0 + -4) / 2
    assert m["per_run_exact"] == round(2 / 6, 3)
    assert m["consistency"]["identical_trl"] == round(2 / 3, 3)   # b and c identical, a not
    assert m["not_applicable_given_trl"] == {"count": 1, "of": 1, "trls": {2: 1}, "correctly_abstained": 0}
    assert m["confusion"]["deployment (7-9)"] == {"research (1-3)": 1}
    assert m["technology_recall"] == round(2 / 3, 3)            # a: found in 2 of 3 runs
    report = score_labels.render_report(m, {"scored_at": "t", "model": "m", "runs": 3, "labeller": "X"})
    assert "- Labelling: X" in report
    assert "Exact TRL | 50%" in report


def test_read_labels_from_generated_workbook(tmp_path, monkeypatch):
    fixture = tmp_path / "set.json"
    fixture.write_text(json.dumps({"documents": [
        {"id": f"id{i}", "url": f"http://arxiv.org/abs/{i}", "title": f"T{i}", "abstract": "A", "topic": "t"}
        for i in range(3)
    ]}), encoding="utf-8")
    sheet = tmp_path / "labels.xlsx"
    monkeypatch.setattr(make_labelling_sheet, "FIXTURE", fixture)
    monkeypatch.setattr(make_labelling_sheet, "SHEET_PATH", sheet)
    make_labelling_sheet.main()

    from openpyxl import load_workbook

    wb = load_workbook(sheet)
    ws = wb["Labels"]
    ws["F2"], ws["G2"], ws["H2"], ws["I2"] = "Y", 5, "radar; GaN", "H"
    ws["F3"] = "N"
    ws["F4"], ws["G4"] = "Y", None  # invalid: missing TRL
    wb.save(sheet)

    labels, errors, unlabelled = score_labels.read_labels(sheet)
    assert [label["id"] for label in labels] == ["id0", "id1"]
    assert labels[0]["technologies"] == ["radar", "GaN"]
    assert errors == ["row 4: TRL applies is Y but no TRL given"]
    assert unlabelled == 0

    # The generator refuses to overwrite a sheet that already holds labels.
    with pytest.raises(SystemExit):
        make_labelling_sheet.main()


def test_score_credits_not_applicable_answers():
    labels = [
        {"id": "rev", "applies": False, "trl": None, "technologies": [], "confidence": "H", "notes": ""},
        {"id": "exp", "applies": True, "trl": 4, "technologies": [], "confidence": "H", "notes": ""},
        {"id": "exp2", "applies": True, "trl": 3, "technologies": [], "confidence": "M", "notes": ""},
    ]
    na = {"status": "ok", "TRL": None, "trl_applicable": False, "technologies": []}
    ok = lambda trl: {"status": "ok", "TRL": trl, "trl_applicable": True, "technologies": []}  # noqa: E731
    m = score(labels, {"rev": [na, na, ok(3)], "exp": [ok(4), ok(4), ok(4)], "exp2": [na, na, na]})

    assert m["not_applicable_given_trl"]["correctly_abstained"] == 1
    assert m["not_applicable_given_trl"]["count"] == 0
    assert m["abstained_on_applicable"] == 1           # exp2 has a TRL but the model said n/a
    assert m["overall"]["n"] == 1 and m["overall"]["exact"] == 1.0
    assert m["missing_predictions"] == 0
    assert m["consistency"]["identical_trl"] == round(2 / 3, 3)  # rev mixed, exp and exp2 identical
    report = score_labels.render_report(m, {"scored_at": "t", "model": "m", "runs": 3, "labeller": "X"})
    assert "said not applicable for 1 and assigned a TRL to 0" in report
    assert "| rev | N/A | n/a, n/a, 3 | n/a | H |" in report

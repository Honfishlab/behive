"""Synthetic arm, panel, endpoint and reviewer-failure controls. No database or live inference."""
import json

import pytest

from behive.engine import research_quality as quality
from behive.engine.scope_review import source_window


QUESTION = "What is the effect of coating Z on heat loss in devices?"
FIRST = ("Figure 1C: Device A and Device B received coating Z or a matched untreated control. "
         "Coating Z reduced heat loss in both devices relative to controls at 3 hours.")
SECOND = ("Figure 2B: Device A alone was tested with coating Z versus untreated controls. "
          "Its heat loss decreased by 17% at 6 hours relative to controls.")


def observation():
    claim = {"id": 1, "title": "Experimental materials", "level": "full_text",
             "body": FIRST + " " + SECOND, "quote": SECOND.split(". ")[1],
             "claim": "Coating Z reduced heat loss in Device A by 17% at 6 hours."}
    fields = {"population": "Device A", "intervention": "coating Z", "measured_outcome": "heat loss",
              "comparator": "untreated controls", "duration": "6 hours", "effect_size": "17%"}
    initial = {"claim_id": 1, "verdict": "direct", "design": "engineering_test",
               "relation": "exposure_to_outcome", "fields": fields, "reason": "direct"}
    blind = {"claim_id": 1, "status": "measured", "contrast": "coating Z", "experiment": "Figure 2B",
             "result": claim["quote"], **fields}
    return claim, initial, blind


def run(monkeypatch, row, initial, blind):
    monkeypatch.setattr(quality, "review_batch", lambda *_: [initial])
    monkeypatch.setattr(quality, "blind_scope_batch", lambda _: [blind])
    return quality.review_candidates(QUESTION, [row])[1]


def test_blind_check_cannot_see_claim_question_or_initial_verdict(monkeypatch):
    row, initial, blind = observation()
    transcript = []
    def complete(prompt, **kwargs):
        transcript.append(prompt)
        if len(transcript) == 1:
            return json.dumps({"reviews": [initial]})
        return json.dumps({"observations": [blind]})
    monkeypatch.setattr(quality, "complete", complete)
    result = quality.review_candidates(QUESTION, [row])[1]
    assert result["verdict"] == "direct" and result["scope_check"]["status"] == "matched"
    assert not result["independently_corroborated"]
    assert len(transcript) == 2
    assert all(text not in transcript[1] for text in (QUESTION, row["claim"], FIRST, '"verdict"'))
    assert SECOND in transcript[1]
    result.update(study_key="study", quote_key="quote", claim=row["claim"], source_url="https://example.test")
    report, metrics = quality.render_report(QUESTION, [result])
    assert metrics["blind_checks"] == metrics["scope_matched"] == 1
    assert metrics["independently_corroborated"] == 0
    assert "Figure 2B" in report and "not independent replication" in report


def test_background_exposure_is_not_the_contrast(monkeypatch):
    row, initial, blind = observation()
    text = ("Devices received coating Z. Added insulation reduced heat loss relative to coating Z alone.")
    row.update(body=text, quote=text, claim="Coating Z reduced heat loss.")
    initial["fields"] = dict(population="Devices", intervention="coating Z",
                             comparator="coating Z alone", measured_outcome="heat loss")
    blind = {"claim_id": 1, "status": "measured", "result": text, "experiment": None,
             "contrast": "insulation", **initial["fields"]}
    result = run(monkeypatch, row, initial, blind)
    assert result["verdict"] == "background" and "contrast" in result["reason"]
    # Even two readings that misidentify a shared intervention must fail.
    blind["contrast"] = "coating Z"
    assert "comparator" in run(monkeypatch, row, initial, blind)["reason"]


@pytest.mark.parametrize("replacement,expected", [
    ("Device A and Device B", "population"), ("Device A and co-culture", "population"),
    ("Device A (Figure 1C)", "figure"), ("Device A at 3 hours", "time point"),
])
def test_measurement_bound_to_exact_panel_and_population(monkeypatch, replacement, expected):
    row, initial, blind = observation()
    row["claim"] = row["claim"].replace("Device A", replacement)
    if expected == "time point":
        initial["fields"]["duration"] = "3 hours"
    result = run(monkeypatch, row, initial, blind)
    assert result["verdict"] != "direct"
    assert expected in result["reason"] or "outside the cited experiment" in result["reason"]


def test_valid_early_panel_and_specific_later_panel_survive(monkeypatch):
    row, initial, blind = observation()
    assert run(monkeypatch, row, initial, blind)["verdict"] == "direct"
    assert source_window(row["body"], FIRST) == FIRST
    assert source_window(row["body"], SECOND) == SECOND
    row.update(quote=FIRST, claim="Coating Z reduced heat loss in Device A and Device B at 3 hours.")
    initial["fields"].update(population="Device A and Device B", duration="3 hours",
                             comparator="untreated control", effect_size=None)
    blind.update(initial["fields"], result=FIRST.split(". ")[1], experiment="Figure 1C")
    assert run(monkeypatch, row, initial, blind)["verdict"] == "direct"


def test_same_paper_different_endpoint_or_wrong_units_not_promoted(monkeypatch):
    row, initial, blind = observation()
    row["body"] = "The analysis also considered weight. " + row["body"]
    initial["fields"]["measured_outcome"] = "weight"
    assert "measured outcome" in run(monkeypatch, row, initial, blind)["reason"]
    row, initial, blind = observation()
    row["claim"] = row["claim"].replace("6 hours", "6 days")
    assert run(monkeypatch, row, initial, blind)["verdict"] == "rejected"


@pytest.mark.parametrize("answer", [[], [None], [{"claim_id": 1}], [{"claim_id": 1, "status": "measured"}],
                                    [{"claim_id": 1, "status": "unclear"}] * 2])
def test_missing_or_bad_reading_fails_loudly_not_insufficient(monkeypatch, answer):
    row, initial, _ = observation()
    monkeypatch.setattr(quality, "review_batch", lambda *_: [initial])
    monkeypatch.setattr(quality, "blind_scope_batch", lambda _: answer)
    with pytest.raises(RuntimeError, match="Blind source reviewer"):
        quality.review_candidates(QUESTION, [row])


def test_reading_failure_preserves_cause(monkeypatch):
    row, initial, _ = observation()
    monkeypatch.setattr(quality, "review_batch", lambda *_: [initial])
    def outage(_):
        raise TimeoutError("offline")
    monkeypatch.setattr(quality, "blind_scope_batch", outage)
    with pytest.raises(RuntimeError, match="saved evidence retained") as caught:
        quality.review_candidates(QUESTION, [row])
    assert isinstance(caught.value.__cause__, TimeoutError)


def test_explicit_uncertainty_is_not_a_technical_failure(monkeypatch):
    row, initial, _ = observation()
    result = run(monkeypatch, row, initial, {"claim_id": 1, "status": "unclear", "reason": "Pooled endpoints"})
    assert result["verdict"] == "background"
    assert result["scope_check"]["status"] == "withheld" and "Pooled endpoints" in result["reason"]


def test_old_review_or_changed_primary_policy_cannot_override_gate():
    row, _, _ = observation()
    args = (QUESTION, row["claim"], row["quote"], row["body"], "full_text", "supported")
    fresh = quality.review_fingerprint(*args)
    assert fresh != quality.review_fingerprint(*args, primary_required=True)
    assert fresh != quality.review_fingerprint(*args, version="question-review-v8-citation-neighborhood")
    review = {"verdict": "direct", "claim": row["claim"], "source_url": "url", "material_level": "full_text",
              "quote_key": quality.hash_text(quality._space(row["quote"])), "review_hash": fresh}
    assert not quality.reviewed_direct_is_current(review, QUESTION, row["claim"], "url", row["quote"],
                                                  row["body"], "supported")


@pytest.mark.parametrize("a,b", [("2 mg/L","2 mg"),("3 g","3 kg"),("4 mM","4 mm"),
                                 ("6 hours","6 months"),("1e-5 mM","1e-4 mM")])
def test_comparison_units_are_not_interchangeable(a, b):
    assert not quality.numeric_supported(a, b)


def test_policy_is_applied_after_scope_and_cached_only_under_same_policy(monkeypatch):
    from unittest.mock import MagicMock
    from behive.engine import primary_policy
    row, initial, blind = observation()
    row.update(integrity="supported", url="https://example.test", provenance={}, study="study")
    db = MagicMock()
    db.__enter__.return_value = db
    previous = {}
    required = False
    def sql(query, params):
        result = MagicMock()
        if "SELECT topic" in query:
            result.fetchone.return_value = (QUESTION,)
        elif "SELECT claim_id,review" in query:
            result.fetchall.return_value = list(previous.items())
        elif "INSERT INTO hive_quality_reviews" in query:
            previous[params[1]] = json.loads(params[-1])
        elif "FROM hive_sources" in query:
            result.fetchone.return_value = None
        elif "UPDATE hive_claims" in query:
            assert "human_rejected" in query and query.count("?") == len(params)
        else:
            pytest.fail(query)
        return result
    db.execute.side_effect = sql
    monkeypatch.setattr(quality, "connect", lambda: db)
    monkeypatch.setattr(quality, "ensure_schema", lambda *_: None)
    monkeypatch.setattr(quality, "select_documents", lambda *_: None)
    monkeypatch.setattr(quality, "_source_records", lambda *_: [row])
    monkeypatch.setattr(primary_policy, "primary_required", lambda *_: required)
    monkeypatch.setattr(quality, "review_batch", lambda *_: [initial])
    reader = MagicMock(return_value=[blind])
    monkeypatch.setattr(quality, "blind_scope_batch", reader)
    assert quality.review_mission("synthetic")[0]["verdict"] == "direct"
    assert quality.review_mission("synthetic")[0]["verdict"] == "direct"
    assert reader.call_count == 1
    required = True
    result = quality.review_mission("synthetic")[0]
    assert result["scope_check"]["status"] == "matched"
    assert result["primary_status"] == "unconfirmed" and result["verdict"] == "background"
    assert previous[1]["verdict"] == "background" and reader.call_count == 2
    required = False
    row["human_rejected"] = True
    assert quality.review_mission("synthetic")[0]["verdict"] == "rejected"

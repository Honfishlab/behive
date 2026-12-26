"""Regression tests; synthetic fixtures are not medical evidence."""
from behive.engine.research_intent import (build_intent, assess_relevance, assess_corpus_adequacy, build_query_families, focused_intersection_query)
from behive.engine import authority
from unittest.mock import Mock

TOPIC = "How does the administration of methylene blue affect the composition, diversity, and functional stability of the gut microbiota in mammalian models?"

def test_root_anchors_both_actual_concepts():
    assert {e["canonical"] for e in build_intent(TOPIC).primary_entities} == {"methylene blue", "gut microbiota"}
    assert all("methylene blue" in q["query"] and "gut microbiota" in q["query"] for q in build_query_families(TOPIC))
    q = focused_intersection_query(TOPIC)
    assert '"methylene blue"' in q and '"gut microbiota"' in q and " AND " in q

def test_synonyms_and_irrelevant_administration():
    assert assess_relevance(TOPIC, "Methylthioninium chloride and intestinal microbiome", "Synthetic example.")["accepted"]
    assert not assess_relevance(TOPIC, "Public administration of programs", "Administration changed over time.")["accepted"]
    assert not assess_relevance(TOPIC, "Methylene blue photocatalysis", "Antimicrobial material testing.")["accepted"]
    assert not assess_relevance(TOPIC, "Gut microbiome of mice", "Diet study.")["accepted"]
    assert not assess_relevance(TOPIC, "MB and gut microbiome", "Megabytes of sequencing data.")["accepted"]

def test_claim_gate_and_child_question_remain_specific():
    t = "What are consequences of butyrate production when methylene blue is taken?"
    assert {e["canonical"] for e in build_intent(t).primary_entities} == {"methylene blue", "butyrate"}
    assert not assess_relevance(t, "Butyrate production", "Diet only.")["accepted"]
    assert assess_relevance(t, "Methylene blue and butyric acid", "Synthetic fixture.")["accepted"]
    assert not assess_corpus_adequacy(TOPIC, [{"title": "methylene blue administration"}, {"title": "Gut microbiota"}])["adequate"]

def test_unfamiliar_clear_relational_question_is_not_one_generic_word():
    t = "How does the administration of green roof systems affect urban heat islands?"
    assert {e["canonical"] for e in build_intent(t).primary_entities} == {"green roof systems", "urban heat islands"}
    assert assess_relevance(t, "Green roof system and urban heat island", "Synthetic fixture.")["accepted"]
    assert not assess_relevance(t, "Public administration systems", "Urban development.")["accepted"]

def test_registry_prefilter_uses_mission_topic_not_search_task(monkeypatch):
    db=Mock()
    db.execute.return_value.fetchone.return_value=(TOPIC,)
    monkeypatch.setattr(authority, "_get", lambda *a, **kw: '{"resultList":{"result":[{"source":"MED","id":"test","title":"Methylene blue and gut microbiome","abstractText":"Synthetic fixture."}]}}')
    save=Mock(return_value=True)
    monkeypatch.setattr(authority,"_save",save)
    r=authority._europe_pmc("mission", "methylene blue oxidative stress", db, 8)
    assert r["saved"] == 1
    save.assert_called_once()
    assert save.call_args.kwargs["title"] == "Methylene blue and gut microbiome"

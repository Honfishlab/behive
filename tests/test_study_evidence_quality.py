"""Regression fixtures for the evidence-quality audit; no private investigation data."""
from behive.engine.study_registry import identifiers, group_documents, material_level, document_window
from behive.engine.research_quality import (
    numeric_supported, validate_review, render_report, summary_metrics, deduplicate_reviews,
)
from behive.engine.research_intent import build_intent, focused_intersection_query, assess_relevance

def test_aliases_union_same_study():
    a={"aliases":identifiers("https://pubmed.ncbi.nlm.nih.gov/1234/","PMID:1234",{"doi":"10.1234/abc"},"A long study title with several clinical words"),
       "level":"abstract","text":"short","tier":1}
    b={"aliases":identifiers("https://doi.org/10.1234/abc","DOI:10.1234/abc",{}, "A long study title with several clinical words"),
       "level":"full_text","text":"longer","tier":1}
    group=group_documents([a,b])
    assert len(group)==1 and group[0]["best"]==b and group[0]["key"]=="doi:10.1234/abc"

def test_tylenol_brand_and_generic_aliases():
    q="Tylenol and effect on microbiome"
    assert {e["canonical"] for e in build_intent(q).primary_entities}=={"acetaminophen","gut microbiota"}
    assert "acetaminophen" in focused_intersection_query(q) and "paracetamol" in focused_intersection_query(q)
    assert assess_relevance(q,"Paracetamol and gut microbiota","")["accepted"]
    assert not assess_relevance(q,"Paracetamol and liver function","")["accepted"]

def test_conference_abstract_not_fulltext_by_length():
    assert material_level("web_httpx","Meeting abstract","Methods Results limitations "+"word "*2000)=="conference_abstract"
    assert material_level("pubmed_abstract","A paper","Methods Results discussion "+"word "*2000)=="abstract"
    assert material_level("web_httpx","A page","word "*2000)=="unverified_text"
    assert material_level("europe_pmc_fulltext","A paper","word "*800)=="full_text"

def test_actual_methods_windows():
    text="front "*1200+" Materials and Methods sample size 48 "+"fill "*1200+" Results observed outcome "+"last "*1200
    win=document_window(text,8000)
    assert "Materials and Methods sample size 48" in win
    assert "Results observed outcome" in win

def fixture():
    body="Mice received drug A at 15 mg/kg/day for three weeks. Mice were assigned to a control group. The proportion of taxon X changed."
    fields={"population":"Mice","intervention":"drug A","dose":"15 mg/kg/day","duration":"three weeks",
            "comparator":"control group","measured_outcome":"proportion of taxon X changed"}
    return body,{"claim_id":1,"verdict":"direct","reason":"Direct measurement in mice","design":"animal","relation":"exposure_to_outcome","fields":fields}

def test_dose_and_unit_must_match_same_quote():
    assert not numeric_supported("Mice received 1 mg/kg/day","Mice received 15 mg/kg/day")
    assert not numeric_supported("Mice received 15 mg/kg/day","Mice received 15 mg/kg")
    assert numeric_supported("Mice received 15 mg/kg/day","Mice received 15 mg/kg/day for three weeks")

def test_wrong_population_not_direct():
    body,r=fixture()
    result=validate_review(1,"Mice received drug A at 15 mg/kg/day",body,body,"Mouse experiment","What is the human effect?","full_text",r)
    assert result["verdict"]=="background"

def test_invalid_claim_id_and_unverified_field_rejected():
    body,r=fixture()
    r["claim_id"]=6
    assert validate_review(1,"Mice received drug A",body,body,"Study","What effect?","full_text",r)["verdict"]=="rejected"
    r["claim_id"]=1;r["fields"]["population"]="human volunteers"
    assert validate_review(1,"Mice received drug A",body,body,"Study","What effect?","abstract",r)["verdict"]=="background"

def test_distinct_source_quote_and_report():
    body,r=fixture()
    x=validate_review(1,"Mice received drug A at 15 mg/kg/day",body,body,"Study","What effect in mice?","abstract",r)
    assert x["verdict"]=="direct"
    x.update(study_key="doi:10.1234/abc",quote_key="q",source_url="https://doi.org/10.1234/abc",
             claim="Mice received drug A at 15 mg/kg/day",title="Study")
    y={**x,"claim_id":2}
    assert len(deduplicate_reviews([x,y]))==1
    report,metrics=render_report("Question",[x,y])
    assert metrics["direct_observations"]==1 and metrics["unique_studies"]==1
    assert metrics["full_text_studies"]==0 and "preliminary direct observation" in report
    assert "independent replication" in report



def test_within_study_conflicting_estimates_are_not_blended():
    body="Human participants provided stool samples. Prenatal drug exposure was recorded. Abstract: Shannon estimate -0.17, 95% CI -0.31 to -0.04. Results: Shannon estimate -0.17, 95% CI -0.21 to -0.09."
    review={"claim_id":1,"verdict":"direct","reason":"The two source sections conflict","design":"observational_human","relation":"association",
        "fields":{"population":"Human participants","intervention":"Prenatal drug exposure","measured_outcome":"Shannon estimate"},
        "conflicts":[{"passage_a":"Shannon estimate -0.17, 95% CI -0.31 to -0.04.","passage_b":"Shannon estimate -0.17, 95% CI -0.21 to -0.09."}]}
    result=validate_review(1,"Shannon estimate -0.17, 95% CI -0.31 to -0.04",body,body,"Study","Drug impact on human gut microbiome","full_text",review)
    assert result["verdict"]=="background" and result["conflicts"]
    assert not numeric_supported("effect +0.17","effect -0.17")

def test_reverse_and_combination_intervention_not_direct():
    body="Human volunteers provided urine samples. Gut metabolites predicted drug metabolism. Drug A was tested with drug B."
    r={"claim_id":1,"verdict":"direct","reason":"Study measured metabolism","design":"observational_human","relation":"reverse",
       "fields":{"population":"Human volunteers","intervention":"Gut metabolites","measured_outcome":"drug metabolism"}}
    assert validate_review(1,"Gut metabolites predicted drug metabolism",body,body,"Study","Drug A effect on microbiome","full_text",r)["verdict"]=="background"
    r["relation"]="confounded"
    assert validate_review(1,"Drug A was tested with drug B",body,body,"Study","Drug A alone effect","full_text",r)["verdict"]=="background"

def test_observational_causality_not_promoted():
    body="Human volunteers reported taking drug A. Drug A use was associated with a difference in diversity."
    r={"claim_id":1,"verdict":"direct","reason":"Association","design":"observational_human","relation":"association",
       "fields":{"population":"Human volunteers","intervention":"taking drug A","measured_outcome":"difference in diversity"}}
    assert validate_review(1,"Drug A caused a difference in diversity",body,body,"Study","Drug A impact on diversity","full_text",r)["verdict"]=="background"


def test_human_strata_are_bounded_and_not_seeded_with_papers():
    from behive.engine.research_intent import human_stratum_queries
    qs=human_stratum_queries("Tylenol and effect on microbiome")
    assert len(qs)==2 and "cohort" in qs[0] and "BODY:" in qs[1]
    assert not human_stratum_queries("Acetaminophen effect on gut microbiota in mice")


def test_passage_selection_uses_source_not_model_paraphrase():
    from behive.engine.claim_extractor import _ranked_passages, _verbatim_span
    q="Tylenol and effect on microbiome"
    original="Acetaminophen treatment was associated with a measured change in gut microbiome diversity in the study group."
    assert _ranked_passages(q,"Study of acetaminophen and gut microbiota",original)==[original]
    assert _verbatim_span("Acetaminophen treatment was associated with a measured change",original)
    assert not _verbatim_span("Acetaminophen treatment improved all gut microbes",original)


def test_source_passages_do_not_split_decimal_concentrations():
    from behive.engine.claim_extractor import _ranked_passages
    original="Acetaminophen at 66.1 mM was associated with a measured difference in microbiome growth in culture."
    qs=_ranked_passages("Tylenol and effect on microbiome","Acetaminophen and intestinal microbiota",original)
    assert qs and "66.1 mM" in qs[0]


def test_comparisons_require_same_context_not_merely_similar_subject():
    from behive.engine.research_quality import compare_observations
    fields={"population":"mouse","intervention":"drug A","dose":"5 mg","duration":"2 weeks","comparator":"vehicle","measured_outcome":"taxon abundance"}
    a={"study_key":"doi:A","quote_key":"a","claim_id":1,"claim":"Abundance increased","design":"animal","fields":fields,"verdict":"direct"}
    b={**a,"study_key":"doi:B","quote_key":"b","claim_id":2,"claim":"Abundance decreased"}
    assert len(compare_observations([a,b])["contradictions"])==1
    assert not compare_observations([a,{**b,"fields":{**fields,"dose":"20 mg"}}])["contradictions"]
    assert not compare_observations([a,{**b,"claim":"No significant difference"}])["contradictions"]


def test_non_numeric_candidate_confidence_does_not_abort_batch():
    from behive.engine.claim_extractor import candidate_confidence
    assert candidate_confidence("high")==.40
    assert candidate_confidence("not a number")==.40
    assert candidate_confidence(float("nan"))==.40
    assert candidate_confidence(.95)==.78


def test_malformed_citation_review_score_does_not_crash():
    from behive.engine.citation_auditor import _safe_score
    assert _safe_score("high")==0.0
    assert _safe_score(float("nan"))==0.0
    assert _safe_score(1.2)==1.0


def test_species_specific_observation_can_reach_reviewer_without_generic_microbiome_word():
    from behive.engine.claim_extractor import _ranked_passages
    original="Acetaminophen treatment was associated with a measured difference in growth of an isolated bacterial species."
    assert _ranked_passages("Tylenol and effect on microbiome","Impact of acetaminophen on probiotic bacteria",original)==[original]


def test_broad_question_does_not_silently_infer_human_only_scope():
    from behive.engine.research_quality import question_scope
    assert "not restricted to humans" in question_scope("Tylenol and effect on microbiome")
    assert "Human-only" in question_scope("What human adult effect does acetaminophen have on gut microbiota?")
    assert "preclinical model" in question_scope("How does acetaminophen affect gut microbiota in mice?")


def test_effect_requires_comparator_and_ranked_passages_prioritize_control_contrast():
    from behive.engine.claim_extractor import _ranked_passages
    body="Lactic acid production reached saturation. However, when comparing control and treatment, production was reduced in each culture (p < 0.05)."
    passages=_ranked_passages("Tylenol and effect on microbiome","Acetaminophen and probiotic bacteria",body)
    assert passages and "comparing control and treatment" in passages[0]
    text,review=fixture()
    review["fields"]["comparator"]=None
    result=validate_review(1,"Mice received drug A",text,text,"Study","What effect in mice?","full_text",review)
    assert result["verdict"]=="background" and "comparator" in result["reason"]


def test_equivalent_time_unit_spelling_and_signed_mapping():
    from behive.engine.research_quality import respectively_alignment
    assert numeric_supported("2.5 hours", "2.5 h")
    assert not numeric_supported("2.5 days","2.5 h")
    assert numeric_supported("-55.4%","− 55.4%")
    q="Maximum growth rate was reduced in all treated cultures: L. lactis, C. butyricum, and co-culture, with relative impacts of − 55.4%, − 17.2%, and − 5.6%, respectively."
    assert not respectively_alignment("-55.4% for C. butyricum, -17.2% for L. lactis, and -5.6% for the co-culture",q)
    assert respectively_alignment("-55.4% for L. lactis, -17.2% for C. butyricum, and -5.6% for co-culture",q)


def test_recover_verbatim_strain_and_comparator_from_actual_source_context():
    body="Clostridium butyricum is discussed early. Lactococcus lactis is discussed early. Methods: Lactococcus lactis (ATCC 123) and C. butyricum (ATCC 456) received acetaminophen treatment. Results: when comparing control and treatment at 2.5 h, lactic acid production was reduced."
    quote="when comparing control and treatment at 2.5 h, lactic acid production was reduced."
    claim="In Lactococcus lactis and Clostridium butyricum cultures, acetaminophen treatment reduced lactic acid production at 2.5 hours."
    review={"claim_id":1,"verdict":"direct","design":"in_vitro","relation":"exposure_to_outcome","fields":{"population":None,"comparator":None,
        "intervention":"acetaminophen treatment","measured_outcome":"lactic acid production"}}
    r=validate_review(1,claim,quote,body,"Study","Effect on microbiome","full_text",review)
    assert r["verdict"]=="direct" and "control and treatment"==r["fields"]["comparator"]
    assert len(r["population_evidence"])==2


def test_citation_neighborhood_preserves_late_endpoint_and_general_context():
    from behive.engine.research_quality import citation_context_window
    quote="Compared with controls, production was reduced at 2.5 h."
    source=("Abstract: dose comparison. Materials and Methods: controlled experiment. "
            +"front "*5000+" Results: Production of lactic acid was quantified. "
            +quote+" Discussion: effects are model-specific. "+"tail "*1000)
    window=citation_context_window(source,quote)
    assert "Production of lactic acid was quantified." in window
    assert quote in window and "Materials and Methods: controlled experiment" in window
    assert len(window)<len(source)
    split=source.replace("production was reduced","production\nwas reduced")
    assert "Production of lactic acid was quantified." in citation_context_window(split,quote)


def test_citation_window_missing_quote_does_not_invent_context():
    from behive.engine.research_quality import citation_context_window
    body="Recorded source text; no matching passage. "*600
    result=citation_context_window(body,"An invented endpoint was measured.")
    assert "An invented endpoint" not in result


def test_current_direct_review_cannot_be_overruled_by_topic_alias_fallback():
    from behive.engine.research_quality import review_fingerprint, reviewed_direct_is_current, _space
    from behive.engine.study_registry import hash_text
    topic="Tylenol and effect on microbiome"
    claim="Acetaminophen reduced bacterial culture lactate production."
    quote="Compared with controls, production of lactic acid was reduced."
    body="Bacterial cultures received acetaminophen. "+quote
    url="https://doi.org/10.1234/fixture"
    review={"verdict":"direct","claim":claim,"source_url":url,"material_level":"full_text",
            "scope_check":{"status":"matched"},
            "quote_key":hash_text(_space(quote)),
            "review_hash":review_fingerprint(topic,claim,quote,body,"full_text","supported")}
    assert reviewed_direct_is_current(review,topic,claim,url,quote,body,"supported")
    assert not reviewed_direct_is_current(review,topic,claim,url,quote,body,"unsupported")
    assert not reviewed_direct_is_current(review,topic+" in adults",claim,url,quote,body,"supported")
    assert not reviewed_direct_is_current(review,topic,claim,url,quote,body+" changed","supported")
    assert not reviewed_direct_is_current({**review,"verdict":"background"},topic,claim,url,quote,body,"supported")
    assert not reviewed_direct_is_current(review,topic,claim,url,quote+" altered",body,"supported")

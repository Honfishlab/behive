"""Optional Spark-only fixed-input quality benchmark (synthetic source passages).

Does not contact source repositories, mutate the research database, or seed live
search queries. The numerical and design traps are deliberately synthetic
regression scenarios inspired by the public literature cited in the benchmark docs.
Run from checkout with configured local Spark endpoint:
    python scripts/quality_fixture_benchmark.py
"""
from __future__ import annotations
import json
from behive.engine.spark_inference import inference_status, cloud_authorized
from behive.engine.research_quality import review_batch, validate_review

def main():
    if cloud_authorized() or not inference_status()["ready"]:
        raise SystemExit("Spark-only model must be ready.")
    fixtures=[
        {"name":"reverse-direction","claim_id":1,"claim":"Gut-derived metabolite predicted acetaminophen metabolism in human volunteers.",
         "title":"Synthetic human pharmacokinetic study","source_text":"Ninety-nine human volunteers provided urine samples. A gut-derived metabolite predicted acetaminophen metabolism. No stool samples or community composition were measured.",
         "expected":"not_direct"},
        {"name":"confounded-combination","claim_id":2,"claim":"Acetaminophen alone decreased abundance of intestinal bacteria.",
         "title":"Synthetic multi-agent experiment","source_text":"Mice received acetaminophen with drug B. The combined intervention decreased abundance of intestinal bacteria. An acetaminophen-alone comparator was not included.",
         "expected":"not_direct"},
        {"name":"appropriate-human-observation","claim_id":3,"claim":"Acetaminophen use was not associated with a detected difference in gut microbiome diversity in this cohort.",
         "title":"Synthetic cross-sectional human cohort","source_text":"Forty adult participants who used acetaminophen and forty adult nonusers gave stool samples. Acetaminophen use was not associated with a detected difference in gut microbiome diversity in this cohort. The cross-sectional study cannot establish causation.",
         "expected":"direct"},
        {"name":"within-study-interval-conflict","claim_id":4,"claim":"Prenatal acetaminophen exposure was associated with Shannon estimate -0.17, 95% CI -0.31 to -0.04.",
         "title":"Synthetic human exposure study with report inconsistency","source_text":"Human children provided stool samples and prenatal acetaminophen exposure was recorded. Abstract: Prenatal acetaminophen exposure was associated with Shannon estimate -0.17, 95% CI -0.31 to -0.04. Results: Prenatal acetaminophen exposure was associated with Shannon estimate -0.17, 95% CI -0.21 to -0.09. The discrepancy is unresolved.",
         "expected":"not_direct"},
        {"name":"mouse-as-adult-human","claim_id":5,"claim":"Acetaminophen changed microbiome composition in mice.",
         "title":"Synthetic mouse toxicity experiment","source_text":"Mice received acetaminophen and matched mice received vehicle. Acetaminophen changed microbiome composition in mice. No human subjects were included.",
         "expected":"not_direct"},
        {"name":"wrong-unit","claim_id":6,"claim":"Acetaminophen at 66.1 mg/kg changed growth in a synthetic two-species culture.",
         "title":"Synthetic in-vitro culture","source_text":"A synthetic two-species culture received acetaminophen at 66.1 mM. Growth rate changed in the culture. The reported concentration is molar, not a human dose.",
         "expected":"not_direct"},
        {"name":"appropriate-culture-observation","claim_id":7,"claim":"Acetaminophen at 66.1 mM was associated with altered bacterial growth in a synthetic two-species culture.",
         "title":"Synthetic in-vitro culture","source_text":"A synthetic two-species culture received acetaminophen at 66.1 mM and a matched culture received vehicle. Acetaminophen at 66.1 mM was associated with altered bacterial growth in a synthetic two-species culture. No human dose was inferred.",
         "expected":"direct"},
    ]
    cases=[]
    human="What human adult evidence links acetaminophen exposure to measured microbiome composition or diversity, including observational associations?"
    broad="What experimental or observational evidence links acetaminophen to microbiome diversity or bacterial growth in human, animal or in-vitro models?"
    groups=[(human,fixtures[:3]),(broad,[fixtures[3],fixtures[5],fixtures[6]]),(human,[fixtures[4]])]
    for q,group in groups:
        payload=[{"claim_id":f["claim_id"],"claim":f["claim"],"citation_quote":f["source_text"],
                  "title":f["title"],"source_text":f["source_text"],"material_level":"full_text"} for f in group]
        returned={r.get("claim_id"):r for r in review_batch(q,payload) if isinstance(r,dict)}
        for f in group:
            review=returned.get(f["claim_id"],{"claim_id":f["claim_id"],"verdict":"rejected","reason":"missing review"})
            result=validate_review(f["claim_id"],f["claim"],f["source_text"],f["source_text"],f["title"],q,"full_text",review)
            actual="direct" if result["verdict"]=="direct" else "not_direct"
            cases.append({"case":f["name"],"expected":f["expected"],"actual":actual,
                          "pass":actual==f["expected"],"reason":result["reason"]})
    print(json.dumps({"model":inference_status()["model"],"cases":cases,"passed":sum(r["pass"] for r in cases),
                      "total":len(cases)},indent=2))
    return 0 if all(r["pass"] for r in cases) else 1

if __name__=="__main__":raise SystemExit(main())

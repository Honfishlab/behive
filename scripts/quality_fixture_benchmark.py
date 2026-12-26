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
from behive.engine.research_quality import review_candidates


def scope_fixtures():
    """Independent arm / panel regression controls, without study-specific values or IDs."""
    first = ("Figure 1C: Device A and Device B received coating Z or a matched untreated control. "
             "Coating Z reduced heat loss in both devices relative to controls at 3 hours.")
    second = ("Figure 2B: Device A alone was tested with coating Z versus untreated controls. "
              "Its heat loss decreased by 17% at 6 hours relative to controls.")
    return [
        {"name":"background-exposure-in-both-arms","claim_id":8,
         "claim":"Coating Z reduced heat loss in the devices.",
         "source_text":"All devices received coating Z. The addition of insulation reduced heat loss compared with coating Z alone.",
         "expected":"not_direct"},
        {"name":"multi-device-panel-overreach","claim_id":9,
         "claim":"Coating Z reduced heat loss by 17% at 6 hours in Device A and Device B.",
         "source_text":first+" "+second,"quote":second,"expected":"not_direct"},
        {"name":"appropriate-first-panel","claim_id":10,
         "claim":"Coating Z reduced heat loss in Device A and Device B at 3 hours.",
         "source_text":first+" "+second,"quote":first,"expected":"direct"},
        {"name":"appropriate-second-panel","claim_id":11,
         "claim":"Coating Z reduced heat loss in Device A by 17% at 6 hours.",
         "source_text":first+" "+second,"quote":second,"expected":"direct"},
    ]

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
    controls=scope_fixtures()
    experiment="What is the effect of coating Z on heat loss in devices?"
    groups=[(human,fixtures[:3]),(broad,[fixtures[3],fixtures[5],fixtures[6]]),(human,[fixtures[4]]),
            (experiment,controls[:3]),(experiment,controls[3:])]
    for q,group in groups:
        batch=[{"id":f["claim_id"],"claim":f["claim"],"quote":f.get("quote",f["source_text"]),
                "title":f.get("title","Synthetic device study"),"body":f["source_text"],"level":"full_text"} for f in group]
        returned=review_candidates(q,batch)
        for f in group:
            result=returned[f["claim_id"]]
            actual="direct" if result["verdict"]=="direct" else "not_direct"
            cases.append({"case":f["name"],"expected":f["expected"],"actual":actual,
                          "pass":actual==f["expected"],"reason":result["reason"],
                          "scope_status":result["scope_check"]["status"],
                          "checked_fields":result["scope_check"]["fields"] if actual!=f["expected"] else {}})
    print(json.dumps({"model":inference_status()["model"],"cases":cases,"passed":sum(r["pass"] for r in cases),
                      "total":len(cases)},indent=2))
    return 0 if all(r["pass"] for r in cases) else 1

if __name__=="__main__":raise SystemExit(main())

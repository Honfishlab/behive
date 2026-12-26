# Tylenol / microbiome: evidence-quality benchmark

**Purpose:** validate BeHive's software workflow, not make a medical decision.
All live attempts use the query `Tylenol and effect on microbiome`, depth 1 and
10 planned broad searches, separate projects, local Qwen3.6-35B-A3B-NVFP4 on
Spark. Authority registry probes are separately counted; later versions add
bounded human/cohort/body-search strata, so this is not an identical-total-query
benchmark. No cloud inference or manually selected study IDs seeded live searches.

## Observed baseline and first iteration (2026-12-25)

| Test | Sources | Document rows | Distinct study records | Verified repository full text | Citation-linked candidates | Direct observations | Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| Original version | 10 | 6 | Not measured | Not measured | 0 | 0 | Insufficient |
| Study registry and quality gate, first iteration | 18 | 13 | 13 | 3 | 0 | 0 | Insufficient |
| Revised retrieval and extraction, before recovery | 29 | 24 | 17 | 6 | 1 | 0 | Technical extraction error |
| Same saved corpus, repaired recovery | 29 | 24 | 17 | 6 | 11 | 0 | 10 citation-supported; 11 withheld by quality gate |
| Targeted one-study replay | 29 | 24 | 17 | 6 | 15 | 0 | 4 new candidates; two population/scope judgments required correction |
| Final comparator and scope review (saved corpus) | 29 | 24 | 17 | 6 | 19 | 0 | 17 citation-supported; 19 withheld; known conservative false negative |
| Adult-human follow-up branch | 55 (45 unique URLs) | 23 | 22 cumulative | 8 cumulative | 12 | 0 | 12 citation-supported; 7 background, 5 rejected |

The original retrieved mostly irrelevant brand-specific results (e.g., medication
use surveys, pharmacokinetic entries); no support. Iteration 1 correctly
normalized acetaminophen/paracetamol and captured actual articles, including
three verified repository full texts. It still concentrated on animal toxicity,
co-interventions and reverse-direction outcomes, and did not retain empirical
candidates. No human therapeutic claim was justified by either run. The
second iteration adds bounded human/cohort/registrable body-search retrieval,
source passage ranking, precise candidate spans and a distinct relevance review.
Insufficient is a truthful search outcome rather than proof of absence of evidence. The revised run initially stopped when the model returned a confidence adjective instead of a number. The extractor now accepts only a bounded numeric value or a neutral candidate index; technical failures trigger saved-corpus recovery rather than an evidence absence label. The repaired run reviewed 11 candidates and rejected or retained them as background when their interventions or outcome direction did not answer the question. The one-study replay exposed two additional checks: do not infer a human-only question from a generic topic, and do not attribute pooled measurements to a specific treatment arm or call a descriptive endpoint an effect absent a matched comparator.

## Fixed-input checks

The independent scoring set is separate from live-search queries. These public
sources are evaluation anchors, not a complete review or clinical conclusion:

- [Vich Vila et al. 2020](https://www.nature.com/articles/s41467-019-14177-z):
  cross-sectional cohort comparison; a null association is not proof of no effect.
- [Laue et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35954712/) and
  [publisher full text](https://www.mdpi.com/1660-4601/19/15/9357): observational
  prenatal and concurrent childhood exposure; not adult therapeutic RCT.
  The indexed abstract and Results give different confidence intervals for an
  apparently corresponding Shannon estimate. Flag unresolved differences,
  check the figure and supplement rather than blending values.
- [Clayton et al. 2009](https://pmc.ncbi.nlm.nih.gov/articles/PMC2731842/):
  urinary drug metabolism predicted by microbiota-related metabolites;
  reverse direction/outcome, not stool-composition response. Its DOI, PMC and
  PubMed aliases are one paper, not replications.
- [Mouse overdose/co-intervention model](https://pubmed.ncbi.nlm.nih.gov/37100057/):
  distinct context; do not substitute it for therapeutic adult evidence.
- [Two-species in-vitro model](https://link.springer.com/article/10.1007/s10529-026-03765-x):
  keep culture concentrations and outcome definitions distinct from human dosing.

The synthetic fixed-input scorer exercises these kinds of failure without
redistributing the papers. Code checks use actual citation IDs, exact source
spans, DOI/PMID/PMCID identity, numerical/unit and population mismatch,
observational vs causal claims, ambiguous/conflicting estimates, confounded
interventions and reverse direction. A pass on those tests does not imply a
complete literature search.

## Run verification

- Final tested implementation: `c4c16b168a402ac381a77fd71e6812475e1b3862`,
  after core quality architecture `eea2ab513854aa8b804a1fe12fb553302a463d09`;
  baseline source `93dbf61fb483e47ee51cff86f46d5ed9ef24d690`.
- Local Docker image rebuilt and recreated successfully, with existing DB volume
  preserved. The app HTTP endpoint, report and analysis endpoints responded.
  Private reports and environment file were not included in the image.
- 90 focused Python regression tests passed; dashboard JavaScript syntax checked.
- Fixed synthetic Spark scoring: **7/7**; both valid positive controls accepted
  (human observational and isolated culture with matched comparator). Reverse
  direction, combined intervention, human-vs-animal mismatch, unresolved CI,
  and wrong-unit cases withheld. This is a controlled software test, not
  7 independent scientific studies.
- The live search is harder than the synthetic tests: 19 candidates finally
  reviewed, 17 passed base citation matching and 0 met the final full quality
  gate. The scope-only review briefly promoted an in-vitro pooled endpoint;
  a primary-source check showed it was not a matched effect. After comparator
  correction the promotion was removed. A separate source-check found a valid
  model-specific comparative observation was still withheld because its
  structured measured-outcome label was incomplete. This is a conservative
  **false negative**, not proof that no evidence exists. The final gate correctly
  rejected a claim reversing the source's species/value pairing even though
  the same numerical values appeared in the cited text.
- Adult-human follow-up finished in about nine minutes: 10/10 broad searches,
  seven authority probes, 21 newly found sources, six reused study materials,
  55 source rows (45 unique URLs) and 23 distinct document URLs. Its shared
  project registry ended with 22 records, eight verified repository full texts,
  one full-text candidate, three unverified texts and ten abstracts (cumulative,
  not additional studies or replications). All 12 extracted candidates passed
  base citation matching; seven were kept as background and five rejected.
  The system correctly withheld mouse/rat injury models, general reviews,
  unrelated human cohorts, and an abstract lacking extractable direct outcome
  evidence from the adult-human branch.
- Root and child finished at the evidence boundary. The regenerated parent
  report and analysis included both questions and 31 reviewed candidates
  (29 base citation-supported; 31 background/rejected), zero direct
  observations, zero independent corroborations, and zero human approvals.
  The 22 registered studies and eight repository full texts are retrieval
  metrics, not direct evidence counts. The retrieved corpus did not include the
  held-out cohort anchor Vich Vila et al.; retrieval recall remains a known
  limitation, so the report does not assert a lack of human evidence. The app
  returned HTTP 200 and Spark reported ready; the research worker exited.

Private databases and research exports are not included.

### Focused regression command

```sh
PYTHONPATH=src python -m pytest -q --noconftest \
  tests/test_study_evidence_quality.py tests/test_spark_inference.py \
  tests/test_spark_relevance_repair.py tests/test_saved_evidence_repair.py \
  tests/test_bounded_spark_planning.py tests/test_research_intent_contract.py \
  tests/test_authority_routing.py tests/test_claim_extractor_fallback.py \
  tests/test_controller_handoff.py tests/test_question_architect_spark.py \
  tests/test_question_evidence_journey.py tests/test_discovery_paths.py
```

Use the project's actual local Spark endpoint for the separate fixed-input
scorer; it does not modify the live investigation database.

## Follow-up: restoring a missed direct finding

After the initial benchmark, a saved-corpus targeted replay of the comparative
culture observation found the concrete cause of the false negative. The
reviewer's generic section window omitted the Results paragraph preceding the
verified quote, so it did not identify the measured endpoint. The repaired
reviewer supplies the exact cited neighborhood first and retains the overview
for methods and discrepancies. It accepted the in-vitro observation with the
original source, controls, named cultures and time-specific outcome.

A second bug was reproduced at the dashboard entry point: a legacy lexical
topic filter re-quarantined the source-verified observation when the client
read the research results. The repair preserves a direct review only when
the supported citation, source, claim, question and review fingerprint still
match; stale or unsupported reviews do not qualify. The project history count
excludes superseded findings. Repeated reads of the research results, report,
project history and workspace all returned exactly one distinct visible
finding. The original dataset, review history and adult-human evidence
boundary were preserved. At that checkpoint the consolidated report had 31 reviewed
candidates: one direct in-vitro observation and 30 background/rejected
candidates. This is not human clinical evidence, independence, or treatment
guidance. Retrieval recall, including the previously missed human cohort
anchor, remains a limitation. No search was seeded or invented to force the
result. The 93 focused code tests passed; the independent synthetic Spark
scoring suite passed all seven cases again.

## Latest saved-corpus replay and audit (2026-12-26 UTC)

A subsequent process-stage recovery completed at 05:40 UTC (December 25,
19:40 HST) using the same existing root corpus of 29 source rows and 24
document rows. The following snapshot was verified through the results,
status and analysis endpoints and the stored quality and citation audits
on December 26 at 16:00 UTC. The research was terminal and the project
policy was paused; no additional live research was started for this audit.

| Scope | Reviewed candidates | Citation-supported | Marked direct by automation | Background | Rejected |
|---|---:|---:|---:|---:|---:|
| Broad root, latest replay | 31 | 27 | 3 | 13 | 15 |
| Adult-human branch | 12 | 12 | 0 | 7 | 5 |
| Consolidated | 43 | 39 | 3 | 20 | 20 |

Three findings from two full-text study records were visible in the
dashboard and consolidated report. The increase in accepted findings is
not the same as an increase in validated scientific conclusions. Source
inspection identified two material scope errors:

1. **Microgreen rat model** ([publication](https://europepmc.org/article/MED/42941174)):
   the observed microbiota difference compares a beetroot-tarragon
   microgreen intervention with a paracetamol-only injury model.
   It is background for the drug-alone question, not direct evidence
   that paracetamol produced the difference.
2. **Two-species culture comparison** ([publication](https://doi.org/10.1007/s10529-026-03765-x),
   Figure 1C): the earlier source-checked finding of reduced early
   lactate production relative to controls remains an eligible direct
   observation in this laboratory model, not a human clinical finding.
3. **Concentration-response culture measurement** (same publication,
   Figure 2B): the cited eight-hour measurement is from the
   *Lactococcus lactis* minimum-effective-concentration experiment.
   The automated claim extends that numerical comparison to
   *Clostridium butyricum* and the co-culture without support from
   this passage. Withhold the broader claim; a properly limited
   single-species observation needs a new scoped review.

Thus the displayed count is three, but only the second observation passed
this follow-up scope check as written. Do not interpret the two papers as
independent corroboration of a single human or whole-microbiome effect.
The adult-human branch remains at an evidence boundary, not proof that
there is no human evidence. Neither independent corroboration nor human
approval is established in the application.

**Next engineering work (not implemented in this documentation update):**
require that a direct claim's measured intervention is the question's
actual exposure (not simply a drug present in the model or control);
bind each numeric comparison to its specific figure/experiment, species,
arm and endpoint; add negative controls for these two failure modes.
Recheck the previous valid culture result as a positive control. Preserve
the separate retrieval-recall benchmark.

Runtime verification: BeHive healthy, Spark ready, cloud inference not
authorized, and no research worker running. The last source implementation
is commit `ce5138a88c944473f36c85ab08c9feeffc4b6324`; its previously verified
93 focused tests and 7/7 controlled Spark cases remain historical test
results, not a fresh test run on this documentation-only update.

# Evidence map: acetaminophen and microbiome benchmark

This is the public, sanitized output of a **software evaluation**, not an
exhaustive systematic review and not advice about medication use.

## Original broad query

The final root attempt collected 29 source records and 24 document records,
representing 17 registered distinct studies and six verified repository
full-text records. Across saved-corpus reruns and targeted quality review,
19 candidate observations were reviewed; 17 passed the initial citation audit
but none was promoted to a direct observation in the final automated root
report. The initial citation check and the subsequent quality review answer
different questions. Human approval and independent corroboration remained
unestablished.

Examples of correctly distinguished evidence:

- Plant-extract or other co-intervention experiments in acetaminophen injury
  models are not estimates of the drug-alone effect.
  [Example article](https://europepmc.org/article/MED/42875799).
- A microbiota intervention affecting drug-related injury is a reverse-direction
  or different-outcome result; it is not a direct composition/diversity effect
  of acetaminophen. [Example article](https://pubmed.ncbi.nlm.nih.gov/40318624/).
- A retrieved [two-species in-vitro microbiology article](https://doi.org/10.1007/s10529-026-03765-x)
  is scope-limited to the tested bacterial cultures. The full Results distinguishes
  time-specific culture comparisons from pooled final endpoints. A species/value
  swap was rejected, and a pooled endpoint was not accepted as a matched
  treatment effect. Independent source inspection also identified a legitimate
  comparative observation the strict automated structured-field reviewer
  withheld: this false negative remains a limitation of the live test.

No claim from those examples should be extrapolated to an adult therapeutic
exposure or a whole human gut.

## Adult-human follow-up

The final branch collected 55 source rows (45 unique URLs) and 23 distinct
document URLs, including six reused study materials. The shared registry
contained 22 distinct registered studies and eight verified repository full
texts by the end. All 12 extracted candidates matched cited text; quality
review kept seven as background and rejected five. No adult-human direct
observation was accepted. In particular:

- [Rat liver-injury model](https://europepmc.org/article/MED/42941174):
  animal evidence, not adult-human evidence.
- [Human PPI/antibiotic and liver injury analysis](https://pubmed.ncbi.nlm.nih.gov/33189892/):
  the human association is not a drug-specific microbiota composition response.
- [Metaproteomic distance method](https://pubmed.ncbi.nlm.nih.gov/39934908/):
  the retrieved abstract did not establish a specific direct composition or
  diversity outcome for adult acetaminophen exposure.

The regenerated parent report and analysis covered both the broad and
adult-human questions, with 31 reviewed candidates (29 citation-supported),
all withheld from direct evidence. The bounded searches did not retrieve the
held-out cohort anchor [Vich Vila et al.](https://www.nature.com/articles/s41467-019-14177-z).
This is a search-recall limitation; the no-result boundary must not be
interpreted as evidence that no human studies exist.

## Independent check

The controlled seven-case synthetic evaluation passed all seven, including valid
human observational and in-vitro observations. Those tests are not seven
independent studies or evidence of clinical effectiveness. See
[the detailed engineering benchmark](tylenol-microbiome.md) for the exact scope,
iterations, test command and limitations.

## Follow-up: recovered culture evidence

A citation-neighborhood and dashboard handoff repair recovered one direct
in-vitro observation from the already-retrieved [two-species culture
study](https://doi.org/10.1007/s10529-026-03765-x). In the source's culture
comparison, acetaminophen-exposed cultures had lower early lactate production
than controls; this observation is limited to the experimental cultures and
time point, not a demonstrated change in an adult human gut. The earlier
zero-finding count records the initial benchmark before this repair. At that correction checkpoint one direct observation and 30
background/rejected candidates appeared in the consolidated report. The adult-human question still
has no accepted direct observation; no independent replication or human
approval is claimed.

## Latest review snapshot (December 26, 2026)

The subsequent saved-corpus replay left three displayed observations
across two source studies; the consolidated report evaluated 43
candidates (39 citation-supported, 40 background or rejected, three
automatically marked direct). Relevance and experimental scope merit
a separate human-readable check:

| Source and context | Follow-up scope assessment |
|---|---|
| [Rat liver-injury model, PMID 42941174](https://europepmc.org/article/MED/42941174) | Background: microbiota changes are credited to the microgreen intervention against a drug-only model, not to drug exposure alone. |
| [Isolated bacterial cultures, Figure 1C](https://doi.org/10.1007/s10529-026-03765-x) | The early lactate-production comparison is direct laboratory evidence in its tested culture context. |
| [Same culture study, Figure 2B](https://doi.org/10.1007/s10529-026-03765-x) | The later concentration-response measurement is specific to the *L. lactis* experiment; the app's broader species/co-culture attribution is not supported. Re-extract and review at the correct scope before acceptance. |

The three dashboard findings are exactly what the application displayed,
not three verified scientific conclusions. The adult-human branch has
zero direct observations and the project is paused. No clinical inference,
human approval or independent replication is claimed. See the updated
[engineering benchmark](tylenol-microbiome.md#latest-saved-corpus-replay-and-audit-2026-12-26-utc)
for counts, provenance and next quality tests. The earlier sections record
the original run and first correction; this section supersedes those counts
for current reporting purposes without rewriting the historical result.

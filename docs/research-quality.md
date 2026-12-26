# Evidence-quality research pipeline

This upgrade treats an operationally complete search as different from an
evidence-complete answer. It defaults to the configured private Spark inference
endpoint; cloud inference requires explicit opt-in. No public API key or
machine-specific configuration belongs in the repository.

## Gates

1. **Study identity:** DOI, PMID, PMCID and cautiously normalized exact title
   aliases form a project-scoped study registry. Prefer one best material record
   per study. Reuse eligible saved full text within that project; do not share
   research data across projects. Reuse is not a novel discovery or independent
   replication.
2. **Retrieval:** resolve brand/generic aliases, use registry queries with recorded
   per-provider outcomes, and keep the bounded ten-search budget configurable.
   Drug/microbiome questions add bounded human/cohort and OA full-text queries
   when appropriate. The latter uses Europe PMC's indexed body fields, not a
   preselected answer or hidden source seed. Broad-search results remain subject
   to the original question's admission checks.
3. **Citation and study extraction:** distinguish verified repository full text,
   candidate publisher body text, abstracts, and conference summaries. Do not
   use long page length alone as proof of full text. Include methods and results
   windows. Preserve source URLs, titles, identifiers, bibliographic metadata,
   exact evidence quotes and source-verbatim population, design, intervention,
   dose, duration, comparator, endpoints, sample size and limitations. Missing
   fields are explicit.
4. **Adversarial review:** audit provenance first, then question-specific relevance,
   population, direction, combined interventions, observed vs causal results,
   numerical values including units and sign, and unresolved within-paper
   discrepancies. A citation match is not enough. Omitted reviewer decisions
   are a recoverable technical failure, not a finding of no evidence.
   Background/rejected records remain inspectable but are not promoted.
5. **Coverage:** count distinct study/quote pairs and verified full-text studies;
   label quality as an ordinal field/completeness index, not probability. Do not
   count URLs, domains, repeated passages or model opinions as replication.
   Independent corroboration and human approval are separate checks. Report
   low evidence as preliminary or insufficient, not “no effect.”
6. **Consolidation and stopping:** publish deterministic evidence-bound reports
   referencing real claim database IDs; withhold speculative free-text causal
   conclusions. Integrate child outcomes and unresolved gaps in versioned root
   report and analysis. Evidence-boundary attempts are terminal for that scope;
   no automatic same-question retries. Further research must add a new evidence
   type or be explicitly requested. This intentionally trades confident-looking
   prose for traceability.

## Reproducibility

- Configure `BEHIVE_SPARK_URL` and model in your private environment; verify
  `/health/llm` reports ready, mode spark, cloud_authorized false.
- Run the focused tests (see benchmark report) with `PYTHONPATH=src`.
- Run the same public benchmark topic using POST `/projects` then POST
  `/research`, depth 1, scale 10, in a fresh project for each iteration.
- Record sources, material levels, study identities, evidence decisions, actual
  registry probes, and unresolved gaps. Compare to a fixed held-out scoring set
  separately from live retrieval. `scripts/quality_fixture_benchmark.py` tests
  a synthetic fixed set on the configured local model without database writes.
- Verify the rendered report and analysis endpoints and the question tree; never
  treat a terminal run or citation audit as clinical validity.

## Limitations

Study identity is not a cohort or laboratory identity; exact title matching can
miss variants. Source metadata must be reconciled; provider full text may
be unavailable and tables may not be represented in text. A language-model
review is not human review or statistical replication. The researcher cannot
infer the absence of studies from bounded search results; targeted search,
full-text verification and human validation are still needed. The public
benchmark report is a software validation artifact, not medication guidance.

## Preservation

Git records code and documentation, not database or research files. Keep
private per-installation backups of the app data and database before rebuilding.
Never commit `.env`, database dumps, credentials, private source material or
user investigation exports.

## Citation and display integrity

For long articles, the quality reviewer receives the verified citation's
immediate original source neighborhood before the general section overview.
This protects late Results paragraphs and the endpoint of a dependent phrase
from omission. A direct review may override a legacy keyword-only relevance
gate only while its citation audit is supported and its exact source,
question, claim and quote fingerprint remain unchanged. An unsupported or
stale review cannot restore a quarantined claim. Background/rejected reviews
cannot be revived by keyword overlap. Project history excludes superseded
findings. Include repeated reads of the research results and project
workspace in the end-to-end regression check, not just report generation.

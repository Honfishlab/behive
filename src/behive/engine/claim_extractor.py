"""Supported passage-backed claim extraction for the research pipeline."""
from __future__ import annotations

import json
import re

from behive.engine.db import connect
from behive.engine.evidence_ledger import ensure_schema, record
from behive.engine.llm import complete
from behive.engine.research_intent import assess_relevance


_EMPIRICAL_CUES = re.compile(
    r"\b(found|showed|demonstrated|observed|reported|identified|associated|correlated|"
    r"increased|decreased|reduced|elevated|expressed|expression|variant|mutation|"
    r"patients?|participants?|cohort|trial|odds ratio|hazard ratio|confidence interval|"
    r"significant|p\s*[<=>])\b", re.I,
)


def _deterministic_passages(topic: str, title: str, text: str, limit: int = 2) -> list[dict]:
    """Select conservative verbatim observations when the extractor LLM is unavailable.

    These are deliberately stored as low-confidence passage observations, not as
    synthesized conclusions.  Every returned claim is the exact source sentence.
    """
    candidates = []
    for raw in re.split(r"(?<=[.!?])\s+|[\r\n]+", text or ""):
        sentence = re.sub(r"\s+", " ", raw).strip()
        if not (45 <= len(sentence) <= 700) or not _EMPIRICAL_CUES.search(sentence):
            continue
        relevance = assess_relevance(topic, title or "", sentence)
        if not relevance["accepted"] or relevance["score"] < .55:
            continue
        # References, navigation, and bare metadata often contain cue words but
        # are not self-contained observations.
        low = sentence.lower()
        if low.startswith(("references", "copyright", "http", "table ", "figure ")):
            continue
        candidates.append({"claim": sentence, "exact_quote": sentence,
                           "relevance": relevance, "confidence": .42})
    candidates.sort(key=lambda item: item["relevance"]["score"], reverse=True)
    return candidates[:limit]


def _verbatim_span(candidate: str,text: str) -> str:
    """Return source's original characters; tolerate whitespace only, not paraphrase."""
    candidate=str(candidate or "").strip()
    if len(candidate)<20:return ""
    hit=text.casefold().find(candidate.casefold())
    if hit>=0:return text[hit:hit+len(candidate)]
    words=candidate.split()
    match=re.search(r"\s+".join(map(re.escape,words)),text,re.I) if words else None
    return match[0] if match else ""


def _ranked_passages(topic: str,title: str,body: str,limit: int=8) -> list[str]:
    """Retrieve exact empirical passages across the full document, not only its beginning."""
    candidates=[]
    sentences=list(re.finditer(r"(?:[^.!?\n]|[.!?](?!\s|$))+(?:[.!?](?=\s|$)|$)",body))
    results_sections=[m.start() for m in re.finditer(r"\b(?:results and discussion|results)\b",body,re.I) if m.start()>2000]
    result_start=results_sections[0] if results_sections else None
    reference_start=next((m.start() for m in re.finditer(r"\bReferences\b",body) if m.start()>len(body)*.55),len(body))
    for i,m in enumerate(sentences):
        quote=m[0].strip()
        if not 45<=len(quote)<=700 or not _EMPIRICAL_CUES.search(quote) or quote.count(";")>4:continue
        if m.start()>=reference_start or re.search(r"\b(copyright|all rights reserved|references|doi:|www\.)\b",quote,re.I):continue
        relevance=assess_relevance(topic,title,quote)
        if not relevance["accepted"] and not relevance["entity_hits"]:continue
        outcome_cues=bool(re.search(r"\b(diversity|abundance|composition|microbi|metabol|colony|growth|significant|compared|control|production|biomass|carrying capacity|lag phase|bacterial|taxon|community)",quote,re.I))
        contrast=bool(re.search(r"\b(?:control[s]? and treatment|treatment and control[s]?|compared (?:with|to) (?:the )?(?:control|untreated|vehicle)|treated (?:and|versus|vs) control|comparing control and treatment|relative to control|than (?:the )?control|p\s*[<=>])",quote,re.I))
        factual=bool(re.search(r"\b(we found|we observed|showed|was associated|increased|decreased|reduced|significant|compared|between)\b",quote,re.I))
        selfmatch=assess_relevance(topic,quote,"")["accepted"]
        rank=2*int(selfmatch)+int(outcome_cues)+int(factual)+3*int(contrast)+relevance["score"]
        if result_start is not None and m.start()>=result_start:rank+=1
        if not outcome_cues:continue
        # Keep a short contiguous neighboring sentence for anaphora such as
        # "production was reduced" so the tested endpoint and comparator survive.
        if contrast and i>0:
            prior=body[sentences[i-1].start():m.end()].strip()
            if len(prior)<=1100 and prior.count(";")<=4:
                quote=prior
        candidates.append((rank,quote))
    seen=set(); output=[]
    for _,q in sorted(candidates,key=lambda x:x[0],reverse=True):
        key=re.sub(r"\s+"," ",q).lower()
        if key in seen:continue
        seen.add(key);output.append(q)
        if len(output)>=limit:break
    return output


def candidate_confidence(value) -> float:
    """Model adjectives or malformed numbers cannot abort evidence extraction."""
    try:
        import math
        n=float(value)
        if not math.isfinite(n):return .40
        return max(.35,min(.78,n))
    except (ValueError,TypeError,OverflowError):
        return .40


def _parse(value: str) -> list[dict]:
    try:
        data = json.loads(value)
    except Exception:
        match = re.search(r"\{.*\}|\[.*\]", value or "", re.S)
        data = json.loads(match.group(0)) if match else []
    if isinstance(data, dict):
        data = data.get("claims", [])
    return data if isinstance(data, list) else []


def extract_mission_claims(mission_id: str, limit: int = 30, study_keys: set[str] | None = None) -> int:
    """Extract claims only when an exact source passage supports them."""
    with connect() as db:
        ensure_schema(db)
        topic_row = db.execute("SELECT topic FROM hive_missions WHERE id=?", [mission_id]).fetchone()
        if not topic_row:
            return 0
        topic = topic_row[0]
        from behive.engine.study_registry import select_documents, document_window
        studies=select_documents(db,mission_id,limit)
        if study_keys is not None: studies=[d for d in studies if d["study_key"] in study_keys or set(d["aliases"]) & study_keys]
        docs=[(d["url"],d["title"],d["text"],d["method"],d["tier"],
               d["registry_verified"],d["primary"],d["study_key"],d["level"],d["provenance"]) for d in studies]
        db.commit()
        if not docs:
            record(mission_id, "extract", "corpus", "failed", reason="no relevant documents after admission", db=db)
            db.commit()
            return 0

        saved = 0
        for offset in range(0, len(docs), 3):
            if saved>=12:break
            batch = docs[offset:offset + 3]
            passages=[_ranked_passages(topic,d[1] or "",d[2],8) for d in batch]
            source_text="\n\n".join(
                f"SOURCE {i+1}\nURL: {doc[0]}\nTITLE: {doc[1] or ''}\nSTUDY: {doc[7]} / {doc[8]}\n"
                + "\n".join(f"PASSAGE {j+1}: {q}" for j,q in enumerate(passages[i]))
                + "\nCONTEXT:\n"+document_window(doc[2],4500)
                for i,doc in enumerate(batch))
            prompt=f"""Research intent: {topic}
Select source-reported empirical observations relevant to the subject. The subsequent reviewer decides
whether they answer the precise question, so retain useful background and contrasting evidence, but
do not invent or infer outcomes. Animal, human, and culture observations must state the actual model.
Return JSON with claims array. Each claim: claim, source_index, passage_index (1-based), exact_quote,
locator, limitation, confidence, direct_support (true means the passage directly supports the *claim*,
not that it answers the whole question). Use one numbered exact source passage; if a method or dose
is not present in that passage, don't add it to the claim. No causal interpretation or safety advice.
Maximum 4 distinct measured observations across this batch; prefer real outcomes, not introductory background.
{source_text}"""
            llm_failed = False
            try:
                items = _parse(complete(prompt, stage="process", max_tokens=2400,
                                        temperature=0, json_mode=True))
            except Exception as exc:
                record(mission_id, "extract", "batch", "failed", reason=str(exc),
                       details={"offset": offset}, db=db)
                items = []
                llm_failed = True
            if llm_failed:
                # Preserve potentially useful excerpts during provider outages
                # without promoting them to findings. They remain explicitly
                # unreviewed and have no claim_id until entailment is checked.
                for source_index, doc in enumerate(batch, start=1):
                    for item in _deterministic_passages(topic, doc[1] or "", doc[2] or ""):
                        db.execute(
                            "INSERT INTO hive_evidence_passages "
                            "(mission_id,source_url,claim_id,passage,locator,evidence_type,direct_support,"
                            "relevance_score,metadata) VALUES (?,?,NULL,?,?,'unreviewed_empirical_excerpt',"
                            "FALSE,?,?::jsonb)",
                            [mission_id, doc[0], item["exact_quote"], "verbatim source sentence",
                             item["relevance"]["score"], json.dumps({
                                 "review_status": "unreviewed",
                                 "reason": "LLM entailment check unavailable",
                                 "source_index": source_index,
                             })],
                        )
                        record(mission_id, "extract", "passage", "captured_unreviewed",
                               reason="verbatim empirical excerpt awaiting entailment review",
                               details=item["relevance"], db=db)
                continue
            chosen_sources={i.get("source_index") for i in items if isinstance(i,dict) and i.get("direct_support") is True}
            # If the model returned no observation for a source, retain one exact
            # empirical passage as a candidate for independent citation and quality review.
            if not llm_failed:
                for j,doc in enumerate(batch):
                    if j+1 not in chosen_sources and passages[j] and len(items)<5:
                        items.append({"source_index":j+1,"passage_index":1,"claim":passages[j][0],
                                      "exact_quote":passages[j][0],"confidence":.40,"direct_support":True,
                                      "limitation":"Machine-selected verbatim candidate; requires citation and question-quality review"})
            for item in items:
                if saved>=12:break
                if not isinstance(item, dict) or item.get("direct_support") is not True:
                    continue
                try:
                    index = int(item.get("source_index")) - 1
                except (TypeError, ValueError):
                    continue
                if index < 0 or index >= len(batch):
                    continue
                doc = batch[index]
                claim = str(item.get("claim") or "").strip()
                quote = _verbatim_span(str(item.get("exact_quote") or ""),doc[2] or "")
                try:
                    pi=int(item.get("passage_index") or 0)-1
                    if not quote and 0<=pi<len(passages[index]):quote=passages[index][pi]
                except (TypeError,ValueError):pass
                # The copied source passage is never reconstructed from model prose.
                if not claim or not quote:
                    record(mission_id,"extract","candidate_claim","rejected",reason="No original source span",db=db)
                    continue
                relevance = assess_relevance(topic, doc[1] or "", claim+" "+quote)
                if not relevance["accepted"] and not relevance["entity_hits"]:
                    record(mission_id, "extract", "candidate_claim", "rejected",
                           reason="no mission entity in admitted source passage", details=relevance, db=db)
                    continue
                duplicate = db.execute(
                    "SELECT 1 FROM hive_claims WHERE mission_id=? AND LOWER(claim)=LOWER(?) "
                    "AND COALESCE(is_garbage,FALSE)=FALSE LIMIT 1", [mission_id, claim[:2000]],
                ).fetchone()
                if duplicate:
                    record(mission_id, "extract", "candidate_claim", "duplicate",
                           reason="equivalent active claim already exists", details=relevance, db=db)
                    continue
                confidence = candidate_confidence(item.get("confidence"))
                details = {"study_key":doc[7],"material_level":doc[8],"extractor_confidence_unvalidated":str(item.get("confidence"))[:30],
                           "exact_quote": quote, "locator": item.get("locator") or "source text",
                           "limitation": item.get("limitation") or "", "direct_support": True,
                           "relevance": relevance}
                inserted = db.execute(
                    "INSERT INTO hive_claims (mission_id,claim,evidence,source_url,claim_type,confidence,"
                    "quality_score,quality_details,source_operation,source_tier,verified,evidence_flags,"
                    "is_garbage,extracted_at) VALUES (?,?,?,?,?,?,?,?::jsonb,'passage_extractor',?,FALSE,"
                    "'direct_quote;source_linked',FALSE,NOW()) RETURNING id",
                    [mission_id, claim[:2000], quote[:5000], doc[0], "authority_finding", confidence,
                     confidence, json.dumps(details), max(1, min(4, int(doc[4] or 4)))],
                ).fetchone()
                claim_id = inserted[0]
                db.execute(
                    "INSERT INTO hive_evidence_passages (mission_id,source_url,claim_id,passage,locator,"
                    "direct_support,relevance_score,metadata) VALUES (?,?,?,?,?,TRUE,?,?::jsonb)",
                    [mission_id, doc[0], claim_id, quote[:10000], details["locator"],
                     relevance["score"], json.dumps({"limitation": details["limitation"]})],
                )
                record(mission_id, "extract", "claim", "admitted", item_id=str(claim_id),
                       reason="exact passage verified", details=relevance, db=db)
                saved += 1
            record(mission_id,"extract","batch","completed",reason="Passage candidate extraction",
                   details={"selected_passages":sum(map(len,passages)),"model_candidates":len(items),"saved_so_far":saved},db=db)
            db.commit()
        db.execute("UPDATE hive_missions SET sources_processed=?,total_facts=?,process_done_at=NOW() WHERE id=?",
                   [len(docs), saved, mission_id])
        db.commit()
        return saved

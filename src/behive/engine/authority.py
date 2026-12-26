"""Authority-first scholarly discovery and evidence ingestion."""

from __future__ import annotations

import html
import json
import logging
import os
import re
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
import time

from behive.engine.db import connect
from behive.engine.research_intent import assess_relevance, build_query_families

log = logging.getLogger(__name__)
AGENT = "BeHive-Research-OS/1.0 (verified scholarly discovery)"


def _open_with_rate_limit_retry(request, timeout: int):
    """Respect registry throttling with bounded Retry-After/backoff retries."""
    for attempt in range(3):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or attempt == 2:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                delay = 2 ** attempt
            delay = max(.5, min(delay, 8.0))
            log.info("Registry rate limited; respecting Retry-After for %.1fs", delay)
            time.sleep(delay)


def _get(url: str, accept: str = "application/json", timeout: int = 20) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": accept})
    with _open_with_rate_limit_retry(request, timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _post_json(url: str, payload: dict, timeout: int = 25) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"User-Agent": AGENT, "Accept": "application/json", "Content-Type": "application/json"},
    )
    with _open_with_rate_limit_retry(request, timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _plain(value: str | None) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


_QUERY_STOPWORDS = {
    "about", "after", "against", "among", "and", "are", "benefit", "benefits",
    "boosting", "complementary", "could", "does", "effect", "effects", "for", "from", "have",
    "how", "into", "levels", "other", "reduce", "reducing", "research", "the",
    "their", "therapies", "therapy", "these", "this", "what", "when", "where", "which", "with",
    "animal", "authoritative", "biochemical", "biomedical", "clinical", "data", "databases",
    "direct", "distinguish", "evidence", "human", "inference", "mechanistic", "pharmacokinetics",
    "not", "peer-reviewed", "primary", "prioritize", "registered", "safety", "search", "snippets",
    "studies", "trials", "treat",
}


def _mission_topic(db, mission_id: str, fallback: str = "") -> str:
    row = db.execute("SELECT topic FROM hive_missions WHERE id=?", [mission_id]).fetchone()
    return str(row[0]) if row and row[0] else fallback


def _is_relevant(topic: str, title: str, abstract: str = "") -> bool:
    """Explainable entity-and-context admission, shared by sources and claims."""
    return bool(assess_relevance(topic, title, abstract)["accepted"])


def _xml_text(value: str) -> str:
    try:
        return re.sub(r"\s+", " ", " ".join(ET.fromstring(value).itertext())).strip()
    except ET.ParseError:
        return _plain(value)


def _ensure_schema(db) -> None:
    for statement in (
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS evidence_tier INTEGER",
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS verification_status VARCHAR",
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS persistent_id VARCHAR",
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS provenance JSONB DEFAULT '{}'::jsonb",
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS is_open_access BOOLEAN",
        "ALTER TABLE hive_sources ADD COLUMN IF NOT EXISTS is_primary BOOLEAN",
    ):
        db.execute(statement)
    from behive.engine.evidence_ledger import ensure_schema
    ensure_schema(db)


def _save(db, mission_id: str, *, url: str, title: str, abstract: str, source_type: str,
          method: str, persistent_id: str, tier: int, authority: int,
          open_access: bool | None, primary: bool | None, provenance: dict,
          content: str = "") -> bool:
    relevance = assess_relevance(_mission_topic(db, mission_id), title, (abstract+" "+content) if method in ("europe_pmc_fulltext","pubmed_pmc_fulltext") else abstract or content)
    if not relevance["accepted"]:
        from behive.engine.evidence_ledger import record
        record(mission_id, "scout", "source", "rejected", item_id=url,
               reason="entity/context relevance gate", details=relevance, db=db)
        return False
    domain = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    existed = db.execute("SELECT 1 FROM hive_sources WHERE mission_id=? AND url=?", [mission_id, url]).fetchone()
    db.execute(
        """INSERT INTO hive_sources
           (mission_id,url,domain,title,snippet,source_type,harvest_method,score_total,
            score_relevance,score_freshness,score_authority,score_depth,status,evidence_tier,
            verification_status,persistent_id,provenance,is_open_access,is_primary)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?::jsonb,?,?) ON CONFLICT DO NOTHING""",
        [mission_id, url, domain, title[:512], abstract[:1024], source_type, method,
         min(100, round(relevance["score"] * 45) + 8 + authority + (15 if content else 8)),
         round(relevance["score"] * 45), 8, authority, 15 if content else 8, "scouted", tier,
         "registry_verified", persistent_id, json.dumps(provenance), open_access, primary],
    )
    words = len(content.split())
    if words >= 80:
        previous=db.execute("SELECT id,word_count,harvest_method FROM hive_content WHERE mission_id=? AND url=? ORDER BY word_count DESC,id LIMIT 1",[mission_id,url]).fetchone()
        params=[domain,title[:512],content,words,method,"en",
                .95 if words>=500 else .82,str(provenance.get("authors") or "")[:500],
                str(provenance.get("published") or ""),json.dumps([persistent_id,"registry_verified",f"evidence_tier_{tier}"])]
        if previous is None:
            db.execute("""INSERT INTO hive_content(mission_id,url,domain,title,raw_text,word_count,harvest_method,language,
                    quality_score,author,published_date,keywords,harvested_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NOW())""",[mission_id,url,*params])
        elif method in ("europe_pmc_fulltext","pubmed_pmc_fulltext") and (
                 previous[2] not in ("europe_pmc_fulltext","pubmed_pmc_fulltext") or words>int(previous[1] or 0)):
            db.execute("""UPDATE hive_content SET domain=?,title=?,raw_text=?,word_count=?,harvest_method=?,language=?,
                quality_score=?,author=?,published_date=?,keywords=?,harvested_at=NOW() WHERE id=?""",[*params,previous[0]])
            db.execute("""UPDATE hive_sources SET harvest_method=?,persistent_id=?,provenance=?::jsonb,status='done'
                WHERE mission_id=? AND url=?""",[method,persistent_id,json.dumps(provenance),mission_id,url])
        db.execute("UPDATE hive_sources SET status='done' WHERE mission_id=? AND url=?", [mission_id,url])
    from behive.engine.evidence_ledger import record
    record(mission_id, "scout", "source", "admitted", item_id=url,
           reason="matched canonical research intent", details=relevance, db=db)
    return not existed


def _europe_pmc(mission_id: str, topic: str, db, limit: int, fulltext_probe: bool=False) -> dict:
    query = urllib.parse.urlencode({"query": topic, "format": "json", "resultType": "core", "pageSize": limit})
    results = json.loads(_get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{query}"))\
        .get("resultList", {}).get("result", [])
    saved = full_text = abstracts = 0
    mission_topic = _mission_topic(db, mission_id, topic)
    for item in results:
        source = item.get("source", "MED")
        record_id = item.get("id") or item.get("pmid")
        if not record_id:
            continue
        pmcid, doi = item.get("pmcid"), item.get("doi")
        persistent_id = f"PMCID:{pmcid}" if pmcid else f"PMID:{item.get('pmid') or record_id}"
        abstract = _plain(item.get("abstractText"))
        title = item.get("title") or persistent_id
        is_oa = str(item.get("isOpenAccess", "N")).upper() == "Y"
        initial_relevant=_is_relevant(mission_topic,title,abstract)
        if not initial_relevant and not (fulltext_probe and pmcid and is_oa):
            from behive.engine.evidence_ledger import record
            record(mission_id, "scout", "source", "rejected",
                   item_id=f"https://europepmc.org/article/{source}/{record_id}",
                   reason="entity/context relevance gate",
                   details=assess_relevance(mission_topic, title, abstract), db=db)
            continue
        content, method = abstract, "europe_pmc_abstract"
        if pmcid and is_oa and full_text < (4 if fulltext_probe else 8):
            try:
                from behive.engine.study_registry import cached_pmc_text
                candidate = cached_pmc_text(db, mission_id, pmcid) or _xml_text(_get(
                    f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML", "application/xml"))
                if len(candidate.split()) >= 500:
                    content, method, full_text = candidate, "europe_pmc_fulltext", full_text + 1
            except Exception as exc:
                log.debug("Europe PMC full text unavailable for %s: %s", pmcid, exc)
        if abstract:
            abstracts += 1
        types=(item.get("pubTypeList") or {}).get("pubType") or [item.get("pubType") or ""]
        if isinstance(types,str):types=[types]
        primary=not any(re.search(r"review|meta.analysis|conference|congress|editorial|comment",str(t),re.I) for t in types)
        provenance = {"registry": "Europe PMC", "pmid": item.get("pmid"), "pmcid": pmcid,
                      "doi": doi, "journal": item.get("journalTitle"),"publication_types":types,
                      "authors": item.get("authorString"),
                      "published": item.get("firstPublicationDate") or item.get("pubYear"),
                      "cited_by_count": item.get("citedByCount"), "open_access": is_oa}
        if _save(db, mission_id, url=f"https://europepmc.org/article/{source}/{record_id}",
                 title=title, abstract=abstract,
                 source_type="scholarly_primary", method=method, persistent_id=persistent_id,
                 tier=1, authority=20, open_access=is_oa, primary=primary,
                 provenance=provenance, content=content):
            saved += 1
    return {"registry": "europe_pmc", "found": len(results), "saved": saved,
            "full_text": full_text, "abstracts": abstracts}


def _crossref(mission_id: str, topic: str, db, limit: int) -> dict:
    params = {"query.bibliographic": topic, "rows": limit,
              "filter": "type:journal-article,has-abstract:1"}
    if os.environ.get("BEHIVE_CONTACT_EMAIL"):
        params["mailto"] = os.environ["BEHIVE_CONTACT_EMAIL"]
    results = json.loads(_get("https://api.crossref.org/works?" + urllib.parse.urlencode(params)))\
        .get("message", {}).get("items", [])
    saved = 0
    for item in results:
        doi, title = item.get("DOI"), " ".join(item.get("title") or [])
        if not doi or not title:
            continue
        abstract = _plain(item.get("abstract"))
        authors = ", ".join(" ".join(filter(None, (a.get("given"), a.get("family")))) for a in item.get("author", []))
        dates = (item.get("published-print") or item.get("published-online") or {}).get("date-parts") or []
        provenance = {"registry": "Crossref", "doi": doi, "publisher": item.get("publisher"),
                      "journal": (item.get("container-title") or [""])[0], "authors": authors,
                      "published": "-".join(map(str, dates[0])) if dates else "",
                      "references_count": item.get("references-count"),
                      "cited_by_count": item.get("is-referenced-by-count"), "type": item.get("type")}
        if _save(db, mission_id, url=f"https://doi.org/{doi}", title=title, abstract=abstract,
                 source_type="scholarly_registry", method="crossref_abstract",
                 persistent_id=f"DOI:{doi}", tier=2, authority=18, open_access=None,
                 primary=None, provenance=provenance, content=abstract):
            saved += 1
    return {"registry": "crossref", "found": len(results), "saved": saved}


def _pubmed(mission_id: str, topic: str, db, limit: int) -> dict:
    params = urllib.parse.urlencode({"db":"pubmed","term":topic,"retmode":"json","retmax":limit,"sort":"relevance"})
    ids = json.loads(_get(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?{params}"))\
        .get("esearchresult", {}).get("idlist", [])
    if not ids: return {"registry":"pubmed","found":0,"saved":0}
    xml = _get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urllib.parse.urlencode(
        {"db":"pubmed","id":",".join(ids),"retmode":"xml"}), "application/xml")
    root = ET.fromstring(xml); saved = 0; full_text = 0
    for article in root.findall(".//PubmedArticle"):
        pmid = _plain(article.findtext(".//PMID")); title = _xml_text(ET.tostring(article.find(".//ArticleTitle"), encoding="unicode")) if article.find(".//ArticleTitle") is not None else pmid
        abstract = " ".join(_plain("".join(x.itertext())) for x in article.findall(".//AbstractText"))
        if not pmid or not title: continue
        publication_types = [_plain(x.text) for x in article.findall(".//PublicationType")]
        ids_by_type={x.attrib.get("IdType"): _plain(x.text) for x in article.findall(".//ArticleId")}
        pmcid=ids_by_type.get("pmc"); doi=ids_by_type.get("doi")
        authors=", ".join(" ".join(filter(None,(_plain(x.findtext("ForeName")),_plain(x.findtext("LastName")))))
                          for x in article.findall(".//AuthorList/Author"))
        provenance={"registry":"PubMed","pmid":pmid,"pmcid":pmcid,"doi":doi,"authors":authors,
                    "journal":_plain(article.findtext(".//Journal/Title")),
                    "published":_plain(article.findtext(".//PubDate/Year")),"publication_types":publication_types}
        if not _is_relevant(_mission_topic(db,mission_id,topic),title,abstract):
            continue
        content, method = abstract, "pubmed_abstract"
        if pmcid and full_text < 4:
            try:
                from behive.engine.study_registry import cached_pmc_text
                candidate=cached_pmc_text(db,mission_id,pmcid) or _xml_text(_get(
                    f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML","application/xml"))
                if len(candidate.split())>=500:
                    content,method,full_text=candidate,"pubmed_pmc_fulltext",full_text+1
            except Exception as exc:
                log.debug("PubMed linked full text unavailable for %s: %s",pmcid,exc)
        if _save(db,mission_id,url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",title=title,abstract=abstract,
                 source_type="scholarly_primary",method=method,persistent_id=f"PMID:{pmid}",tier=1,
                 authority=20,open_access=True if method=="pubmed_pmc_fulltext" else None,
                 primary=not any("Review" in x or "Meta-Analysis" in x for x in publication_types),
                 provenance=provenance,content=content): saved += 1
    return {"registry":"pubmed","found":len(ids),"saved":saved}


def _clinical_trials(mission_id: str, topic: str, db, limit: int) -> dict:
    params=urllib.parse.urlencode({"query.term":topic,"pageSize":min(limit,100),"format":"json"})
    studies=json.loads(_get(f"https://clinicaltrials.gov/api/v2/studies?{params}")) .get("studies",[])
    saved=0
    for study in studies:
        protocol=study.get("protocolSection",{}); identification=protocol.get("identificationModule",{})
        nct=identification.get("nctId"); title=identification.get("briefTitle") or identification.get("officialTitle")
        if not nct or not title: continue
        design=protocol.get("designModule",{}); status=protocol.get("statusModule",{}); outcomes=protocol.get("outcomesModule",{})
        content=" ".join(filter(None,[title,identification.get("officialTitle"),
            (protocol.get("descriptionModule",{}) or {}).get("briefSummary"),
            json.dumps(design,default=str),json.dumps(outcomes,default=str)]))
        provenance={"registry":"ClinicalTrials.gov","nct_id":nct,"overall_status":status.get("overallStatus"),
                    "study_type":design.get("studyType"),"phases":design.get("phases") or []}
        if _save(db,mission_id,url=f"https://clinicaltrials.gov/study/{nct}",title=title,abstract=content[:4000],
                 source_type="clinical_trial_registry",method="clinicaltrials_v2",persistent_id=f"NCT:{nct}",
                 tier=1,authority=20,open_access=True,primary=True,provenance=provenance,content=content): saved+=1
    return {"registry":"clinicaltrials.gov","found":len(studies),"saved":saved}


def _openalex(mission_id: str, topic: str, db, limit: int) -> dict:
    params={"search":topic,"per-page":min(limit,50),"select":"id,doi,title,publication_year,type,authorships,primary_location,cited_by_count,open_access"}
    results=json.loads(_get("https://api.openalex.org/works?"+urllib.parse.urlencode(params))).get("results",[]); saved=0
    for item in results:
        oid=str(item.get("id") or "").rsplit("/",1)[-1]; title=item.get("title"); doi=item.get("doi")
        if not oid or not title: continue
        location=item.get("primary_location") or {}; landing=location.get("landing_page_url") or doi or item.get("id")
        authors=", ".join((a.get("author") or {}).get("display_name","") for a in item.get("authorships") or [])
        provenance={"registry":"OpenAlex","openalex_id":oid,"doi":doi,"published":item.get("publication_year"),
                    "type":item.get("type"),"authors":authors,"cited_by_count":item.get("cited_by_count"),
                    "open_access":item.get("open_access") or {}}
        if _save(db,mission_id,url=landing,title=title,abstract=title,source_type="scholarly_citation_index",
                 method="openalex_index",persistent_id=f"OPENALEX:{oid}",tier=2,authority=17,
                 open_access=(item.get("open_access") or {}).get("is_oa"),primary=None,provenance=provenance): saved+=1
    return {"registry":"openalex","found":len(results),"saved":saved}


def _geo(mission_id: str, topic: str, db, limit: int) -> dict:
    params=urllib.parse.urlencode({"db":"gds","term":topic,"retmode":"json","retmax":limit,"sort":"relevance"})
    ids=json.loads(_get(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?{params}"))\
        .get("esearchresult",{}).get("idlist",[])
    if not ids: return {"registry":"ncbi_geo","found":0,"saved":0}
    summary=json.loads(_get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?"+urllib.parse.urlencode(
        {"db":"gds","id":",".join(ids),"retmode":"json"}))).get("result",{}); saved=0
    for uid in ids:
        item=summary.get(uid) or {}; accession=item.get("accession"); title=item.get("title")
        if not accession or not title: continue
        content=" ".join(filter(None,[title,item.get("summary"),item.get("overall_design"),item.get("organism")]))
        provenance={"registry":"NCBI GEO","accession":accession,"organism":item.get("taxon"),
                    "samples":item.get("n_samples"),"published":item.get("pdat")}
        if _save(db,mission_id,url=f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}",title=title,
                 abstract=content,source_type="experimental_dataset",method="ncbi_geo",persistent_id=f"GEO:{accession}",
                 tier=1,authority=20,open_access=True,primary=True,provenance=provenance,content=content): saved+=1
    return {"registry":"ncbi_geo","found":len(ids),"saved":saved}


def _nih_reporter(mission_id: str, topic: str, db, limit: int) -> dict:
    words=[x for x in re.findall(r"[A-Za-z0-9-]{3,}",topic) if x.lower() not in {"study","studies","research","effect","effects"}][:12]
    data=_post_json("https://api.reporter.nih.gov/v2/projects/search",{"criteria":{"advanced_text_search":{"operator":"and","search_field":"all","search_text":" ".join(words)}},"offset":0,"limit":min(limit,25)})
    results=data.get("results") or []; saved=0
    for item in results:
        project_num=item.get("project_num") or item.get("core_project_num"); title=item.get("project_title")
        if not project_num or not title: continue
        content=" ".join(filter(None,[title,item.get("abstract_text"),item.get("terms")]))
        org=item.get("organization") or {}; provenance={"registry":"NIH RePORTER","project_num":project_num,
            "fiscal_year":item.get("fiscal_year"),"organization":org.get("org_name"),"principal_investigators":item.get("principal_investigators") or []}
        if _save(db,mission_id,url=f"https://reporter.nih.gov/project-details/{urllib.parse.quote(str(item.get('appl_id') or project_num))}",
                 title=title,abstract=content[:4000],source_type="funded_research_registry",method="nih_reporter",
                 persistent_id=f"NIH:{project_num}",tier=2,authority=19,open_access=True,primary=False,
                 provenance=provenance,content=content): saved+=1
    return {"registry":"nih_reporter","found":len(results),"saved":saved}


def ingest_authority_sources(mission_id: str, topic: str, limit: int = 25,
                             source_family: str | None = None,
                             expand_queries: bool = True, fulltext_probe: bool=False) -> dict:
    """Ingest registry-verified records and usable text before broad web discovery."""
    db = connect()
    _ensure_schema(db)
    from behive.engine.study_registry import reuse_project_material
    reused=reuse_project_material(db,mission_id)
    if reused:
        from behive.engine.evidence_ledger import record
        record(mission_id,"scout","study_reuse","completed",reason="Matched same-project saved studies",details={"reused":reused},db=db)
    routes={
        "primary_study": (("Europe PMC",_europe_pmc),("PubMed",_pubmed)),
        "europe_pmc": (("Europe PMC",_europe_pmc),),
        "dataset": (("NCBI GEO",_geo),("OpenAlex",_openalex),("Europe PMC",_europe_pmc)),
        "registry": (("ClinicalTrials.gov",_clinical_trials),("NIH RePORTER",_nih_reporter),("PubMed",_pubmed)),
        "regulatory": (("ClinicalTrials.gov",_clinical_trials),("NIH RePORTER",_nih_reporter)),
        "thesis": (("OpenAlex",_openalex),("Crossref",_crossref)),
        "multilingual": (("Europe PMC",_europe_pmc),("OpenAlex",_openalex)),
        "patent": (("Crossref",_crossref),("OpenAlex",_openalex)),
    }
    selected=routes.get(source_family) or (("Europe PMC",_europe_pmc),("Crossref",_crossref),("PubMed",_pubmed),("OpenAlex",_openalex))
    reports, errors = [], []
    # Boundary research already supplies carefully targeted probes. Expanding
    # those probes again creates a registry/query cross-product and can exhaust
    # both the API worker pool and PostgreSQL. Only broad mission topics fan out.
    families = build_query_families(topic) if expand_queries else [
        {"purpose": "targeted_probe", "query": topic}
    ]
    # Query families prevent one broad natural-language query from determining
    # the entire corpus. Admission still uses the canonical mission topic.
    per_query = max(3, min(8, limit // max(1, len(families))))
    for name, function in selected:
        for family in families:
            try:
                # Registry calls use the focused query. _save independently
                # enforces relevance against the canonical mission topic.
                report = function(mission_id, family["query"], db, per_query,fulltext_probe=True) if function is _europe_pmc and fulltext_probe else function(mission_id, family["query"], db, per_query)
                report["purpose"] = family["purpose"]
                report["query"] = family["query"]
                reports.append(report)
                from hashlib import sha256
                from behive.engine.controller import ensure_schema as ensure_controller_schema
                ensure_controller_schema(db)
                normalized=" ".join(family["query"].casefold().split())
                key=sha256((name+"|"+normalized).encode()).hexdigest()
                db.execute("""INSERT INTO hive_research_queries(mission_id,normalized_query,query_hash,result_count,novel_source_count,status)
                   VALUES (?,?,?,?,NULL,'completed') ON CONFLICT(mission_id,query_hash) DO UPDATE SET
                   result_count=EXCLUDED.result_count,status='completed'""",
                   [mission_id,normalized,key,int(report.get("found",0))])
                from behive.engine.evidence_ledger import record
                record(mission_id,"scout","registry_query","completed",item_id=name,
                       reason="bounded registry query",details={"query":family["query"],"found":report.get("found",0),
                           "saved":report.get("saved",0),"purpose":family["purpose"]},db=db)
            except Exception as exc:
                log.warning("Authority registry %s failed for %s: %s", name, family["purpose"], exc)
                errors.append({"registry": name, "purpose": family["purpose"], "error": str(exc)[:300]})
    counts = db.execute(
        """SELECT COUNT(*), COUNT(*) FILTER (WHERE status='done'),
                  COUNT(*) FILTER (WHERE evidence_tier=1)
           FROM hive_sources WHERE mission_id=? AND verification_status='registry_verified'""", [mission_id]
    ).fetchone()
    db.close()
    return {"source_family":source_family or "general","registries": reports, "errors": errors, "reused_studies":reused,
            "verified_sources": counts[0],"evidence_ready": counts[1], "tier_one": counts[2]}

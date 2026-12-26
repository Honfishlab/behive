"""Project-scoped study identities and evidence material; never equate URLs with studies."""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import unquote, urlsplit

from behive.engine.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS hive_study_registry (
 scope TEXT NOT NULL, study_key TEXT NOT NULL, title TEXT, identifiers JSONB NOT NULL,
 source_url TEXT NOT NULL, material_level TEXT NOT NULL, metadata JSONB NOT NULL,
 content_hash TEXT NOT NULL, updated_at TIMESTAMPTZ DEFAULT NOW(),
 PRIMARY KEY(scope,study_key)
);
CREATE TABLE IF NOT EXISTS hive_study_aliases (
 scope TEXT NOT NULL, alias TEXT NOT NULL, study_key TEXT NOT NULL,
 PRIMARY KEY(scope,alias)
);
CREATE TABLE IF NOT EXISTS hive_quality_reviews (
 mission_id TEXT NOT NULL, claim_id BIGINT NOT NULL, study_key TEXT NOT NULL,
 material_level TEXT NOT NULL, verdict TEXT NOT NULL, quote_key TEXT NOT NULL,
 review JSONB NOT NULL, created_at TIMESTAMPTZ DEFAULT NOW(),
 PRIMARY KEY(mission_id,claim_id)
);
CREATE TABLE IF NOT EXISTS hive_quality_report_revisions (
 mission_id TEXT NOT NULL, report_hash TEXT NOT NULL, report TEXT NOT NULL,
 created_at TIMESTAMPTZ DEFAULT NOW(), PRIMARY KEY(mission_id,report_hash)
);
"""

def ensure_schema(db):
    for statement in SCHEMA.split(";"):
        if statement.strip(): db.execute(statement)

def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()

def hash_text(text):
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()

def identifiers(url="", persistent="", provenance=None, title=""):
    """Resolve authoritative aliases before using exact normalized title as fallback."""
    p = provenance or {}
    values = []
    for key in ("doi","pmid","pmcid"):
        value = str(p.get(key) or "").strip()
        if value: values.append(f"{key}:{value}")
    values.append(str(persistent or ""))
    u = unquote(str(url or ""))
    if "doi.org/" in u: values.append("doi:"+u.split("doi.org/",1)[1].split("?")[0].rstrip("/"))
    match = re.search(r"(?:pubmed\.ncbi\.nlm\.nih\.gov/|europepmc\.org/article/MED/)(\d+)",u,re.I)
    if match: values.append("pmid:"+match[1])
    match = re.search(r"\bPMC\d+\b",u,re.I)
    if match: values.append("pmcid:"+match[0])
    aliases = set()
    for v in values:
        v = v.lower().strip()
        if v.startswith("doi:"):
            val=v[4:].removeprefix("https://doi.org/").strip().rstrip(" .,/")
            if re.fullmatch(r"10\.\d{4,9}/\S+",val): aliases.add("doi:"+val)
        elif v.startswith("pmid:") and v[5:].isdecimal():
            aliases.add(v)
        elif v.startswith("pmcid:") and re.fullmatch(r"pmc\d+",v[6:]):
            aliases.add(v)
    clean=norm(title)
    if len(clean)>=35 and len(clean.split())>=5: aliases.add("title:"+hash_text(clean))
    if not aliases: aliases.add("url:"+hash_text(u.rstrip("/")))
    return aliases

def material_level(method, title, text, provenance=None):
    """A long scraped page is not proof of actual article full text."""
    p=provenance or {}; m=str(method or "").casefold(); t=str(text or "")
    typ=" ".join(map(str,p.get("publication_types") or []))+" "+str(p.get("type") or "")
    a=(str(title or "")+" "+typ).casefold()
    if re.search(r"conference abstract|meeting abstract|congress abstract|proceedings|supplement|poster abstract",a):
        return "conference_abstract"
    if "abstract" in m or "snippet" in m or "error" in m: return "abstract"
    if m in ("europe_pmc_fulltext","pubmed_pmc_fulltext") and len(t.split())>=500:
        return "full_text"
    has_methods=bool(re.search(r"\b(?:materials and methods|methods|study design)\b",t,re.I))
    has_results=bool(re.search(r"\b(?:results|findings)\b",t,re.I))
    has_discussion=bool(re.search(r"\b(?:discussion|limitations)\b",t,re.I))
    if len(t.split())>=1600 and has_methods and has_results and has_discussion:
        # Distinct body sections rather than merely headings in navigation.
        return "full_text_candidate"
    return "unverified_text"

_LEVEL={"full_text":4,"full_text_candidate":3,"abstract":2,"conference_abstract":1,"unverified_text":0}

def document_window(text, budget=13000):
    """Include results and methods from long documents rather than front matter only."""
    text=str(text or "")
    if len(text)<=budget:return text
    spans=[(0,min(2500,len(text)))]
    for pattern in (r"\b(?:materials and methods|methods|study design)\b",r"\b(?:results|findings)\b",r"\b(?:discussion|limitations)\b"):
        matches=list(re.finditer(pattern,text,re.I))
        if matches:
            # Select early section occurrence after navigation and a second location.
            match=next((x for x in matches if x.start()>1200),matches[0])
            spans.append((max(0,match.start()-250),min(len(text),match.start()+3200)))
    spans.append((max(0,len(text)-2000),len(text)))
    merged=[]
    for start,end in sorted(spans):
        if merged and start<=merged[-1][1]: merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else: merged.append((start,end))
    return "\n[... omitted section ...]\n".join(text[a:b] for a,b in merged)[:budget]

def group_documents(rows):
    """Union overlapping aliases; never treat a DOI URL and PMID as independent."""
    groups=[]
    for row in rows:
        ids=set(row["aliases"])
        matching=[g for g in groups if g["aliases"] & ids]
        docs=[row]
        for g in matching:
            ids |= g["aliases"]; docs.extend(g["documents"]); groups.remove(g)
        groups.append({"aliases":ids,"documents":docs})
    for g in groups:
        ids=g["aliases"]
        g["key"]=min(ids,key=lambda x:(0 if x.startswith("doi:") else 1 if x.startswith("pmid:") else 2 if x.startswith("pmcid:") else 3,x))
        g["best"]=max(g["documents"],key=lambda d:(_LEVEL.get(d["level"],0),len(d["text"]),d.get("tier",9)*-1))
    return groups

def _scope(db, mission_id):
    row=db.execute("SELECT project_id FROM hive_missions WHERE id=?",[mission_id]).fetchone()
    return (row[0] if row and row[0] else "mission:"+mission_id)

def select_documents(db, mission_id, limit=30, persist=True):
    """Return one best document per study. Reuse only matching material in same project."""
    scope=_scope(db,mission_id)
    if persist: ensure_schema(db)
    query="""SELECT c.mission_id,c.url,COALESCE(c.title,s.title,''),c.raw_text,c.harvest_method,
        COALESCE(s.evidence_tier,9),COALESCE(s.verification_status,''),COALESCE(s.is_primary,FALSE),
        COALESCE(s.persistent_id,''),COALESCE(s.provenance,'{}'::jsonb)
        FROM hive_content c LEFT JOIN hive_sources s ON s.mission_id=c.mission_id AND s.url=c.url
        JOIN hive_missions m ON m.id=c.mission_id
        WHERE (c.mission_id=? OR m.project_id=?) AND c.word_count>=40
        AND COALESCE(c.harvest_method,'') NOT IN ('snippet_fallback','web_httpx_error')
        ORDER BY (c.mission_id=?) DESC,c.quality_score DESC,c.word_count DESC LIMIT 1000"""
    rows=db.execute(query,[mission_id,scope,mission_id]).fetchall()
    docs=[]
    for mid,url,title,body,method,tier,verified,primary,pid,prov in rows:
        prov=prov or {}
        docs.append({"mission":mid,"url":url,"title":title,"text":body or "","method":method,
          "tier":tier,"registry_verified":verified,"primary":primary,"provenance":prov,
          "aliases":identifiers(url,pid,prov,title),"level":material_level(method,title,body,prov)})
    groups=[g for g in group_documents(docs) if any(d["mission"]==mission_id for d in g["documents"])]
    from behive.engine.research_intent import assess_relevance
    topic=db.execute("SELECT topic FROM hive_missions WHERE id=?",[mission_id]).fetchone()[0]
    groups=[g for g in groups if assess_relevance(topic,g["best"]["title"],g["best"]["text"])["accepted"]]
    def rank(g):
        d=g["best"]
        types=" ".join(map(str,(d.get("provenance") or {}).get("publication_types") or []))
        review=bool(re.search(r"review|meta.analysis|conference|congress|editorial",types+" "+d["title"],re.I))
        title_match=assess_relevance(topic,d["title"],"")["accepted"]
        return (not review,bool(d["primary"]),bool(title_match),_LEVEL.get(d["level"],0),len(d["text"]))
    groups.sort(key=rank,reverse=True)
    result=[]
    for g in groups[:limit]:
        d=g["best"].copy(); key=g["key"]
        if persist:
            # Keep a previously assigned study identity when a new alias appears.
            existing=[r[0] for r in db.execute("SELECT DISTINCT study_key FROM hive_study_aliases WHERE scope=? AND alias=ANY(?)",[scope,list(g["aliases"])]).fetchall()]
            if existing: key=sorted(existing)[0]
            for alias in sorted(g["aliases"]):
                db.execute("INSERT INTO hive_study_aliases(scope,alias,study_key) VALUES (?,?,?) ON CONFLICT(scope,alias) DO UPDATE SET study_key=EXCLUDED.study_key",[scope,alias,key])
            for stale in existing:
                if stale!=key:
                    db.execute("UPDATE hive_study_aliases SET study_key=? WHERE scope=? AND study_key=?",[key,scope,stale])
                    db.execute("DELETE FROM hive_study_registry WHERE scope=? AND study_key=?",[scope,stale])
            db.execute("""INSERT INTO hive_study_registry(scope,study_key,title,identifiers,source_url,material_level,metadata,content_hash)
              VALUES (?,?,?,?::jsonb,?,?,?::jsonb,?) ON CONFLICT(scope,study_key) DO UPDATE SET
              title=EXCLUDED.title,identifiers=EXCLUDED.identifiers,source_url=EXCLUDED.source_url,
              material_level=EXCLUDED.material_level,metadata=EXCLUDED.metadata,content_hash=EXCLUDED.content_hash,updated_at=NOW()""",
              [scope,key,d["title"],json.dumps(sorted(g["aliases"])),d["url"],d["level"],json.dumps(d["provenance"]),hash_text(d["text"])])
            if d["mission"]!=mission_id:
                # Copy the exact matched study content into the active mission for citation audit.
                # Keep source verification attached to that specific URL. A
                # different alias in this mission is not proof of provenance.
                db.execute("""INSERT INTO hive_sources(mission_id,url,domain,title,snippet,source_type,
                            harvest_method,score_total,score_relevance,score_authority,status,evidence_tier,
                            verification_status,persistent_id,provenance,is_open_access,is_primary)
                          SELECT ?,s.url,s.domain,s.title,s.snippet,s.source_type,s.harvest_method,s.score_total,
                            s.score_relevance,s.score_authority,'done',s.evidence_tier,s.verification_status,
                            s.persistent_id,s.provenance,s.is_open_access,s.is_primary
                          FROM hive_sources s JOIN hive_missions m ON m.id=s.mission_id
                          WHERE s.mission_id=? AND m.project_id=? AND s.url=? AND NOT EXISTS
                            (SELECT 1 FROM hive_sources present WHERE present.mission_id=? AND present.url=s.url)
                          ORDER BY s.id DESC LIMIT 1 ON CONFLICT DO NOTHING""",
                           [mission_id,d["mission"],scope,d["url"],mission_id])
                existing=db.execute("SELECT id FROM hive_content WHERE mission_id=? AND url=? ORDER BY word_count DESC,id LIMIT 1",[mission_id,d["url"]]).fetchone()
                if not existing:
                    db.execute("""INSERT INTO hive_content(mission_id,url,domain,title,raw_text,word_count,harvest_method,language,
                        quality_score,author,published_date,keywords,harvested_at)
                      SELECT ?,url,domain,title,raw_text,word_count,harvest_method,language,quality_score,author,published_date,keywords,NOW()
                      FROM hive_content WHERE mission_id=? AND url=? ORDER BY word_count DESC,id LIMIT 1""",[mission_id,d["mission"],d["url"]])
                else:
                    db.execute("UPDATE hive_content SET raw_text=?,word_count=?,harvest_method=?,title=?,harvested_at=NOW() WHERE id=?",
                       [d["text"],len(d["text"].split()),d["method"],d["title"],existing[0]])
        d["study_key"]=key; d["aliases"]=sorted(g["aliases"]); result.append(d)
    return result

def cached_pmc_text(db, mission_id, pmcid):
    """Reuse full-text body within the same investigation; never another user's/project's data."""
    if not pmcid:return None
    scope=_scope(db,mission_id)
    row=db.execute("""SELECT c.raw_text FROM hive_content c JOIN hive_sources s ON s.mission_id=c.mission_id AND s.url=c.url
        JOIN hive_missions m ON m.id=c.mission_id
        WHERE (c.mission_id=? OR m.project_id=?) AND c.harvest_method IN ('europe_pmc_fulltext','pubmed_pmc_fulltext')
          AND upper(COALESCE(s.provenance->>'pmcid',''))=upper(?) AND c.word_count>=500
        ORDER BY c.word_count DESC LIMIT 1""",[mission_id,scope,pmcid]).fetchone()
    return row[0] if row else None



def reuse_project_material(db, mission_id, limit=6):
    """Seed question-specific prior material from the same project before search.
    The live query still runs to find novel studies, so reuse is not counted as new retrieval.
    """
    scope=_scope(db,mission_id)
    if scope.startswith("mission:"):return 0
    topic=db.execute("SELECT topic FROM hive_missions WHERE id=?",[mission_id]).fetchone()[0]
    from behive.engine.research_intent import assess_relevance
    rows=db.execute("""SELECT c.mission_id,c.url,COALESCE(c.title,s.title,''),c.raw_text,c.harvest_method,
       COALESCE(s.evidence_tier,9),COALESCE(s.persistent_id,''),COALESCE(s.provenance,'{}'::jsonb)
       FROM hive_content c JOIN hive_missions m ON m.id=c.mission_id
       LEFT JOIN hive_sources s ON s.mission_id=c.mission_id AND s.url=c.url
       WHERE m.project_id=? AND c.mission_id<>? AND m.status IN ('done','insufficient')
       AND c.word_count>=80 AND COALESCE(c.harvest_method,'') NOT IN ('snippet_fallback','web_httpx_error')
       ORDER BY c.quality_score DESC,c.word_count DESC LIMIT 250""",[scope,mission_id]).fetchall()
    docs=[]
    for mid,url,title,body,method,tier,pid,prov in rows:
        if assess_relevance(topic,title,body)["accepted"]:
            docs.append({"mission":mid,"url":url,"title":title,"text":body,"method":method,
                         "tier":tier,"level":material_level(method,title,body,prov),
                         "aliases":identifiers(url,pid,prov,title)})
    groups=group_documents(docs);groups.sort(key=lambda g:_LEVEL.get(g["best"]["level"],0),reverse=True)
    reused=0
    for g in groups[:limit]:
        d=g["best"]
        if db.execute("SELECT 1 FROM hive_content WHERE mission_id=? AND url=?",[mission_id,d["url"]]).fetchone():continue
        db.execute("""INSERT INTO hive_content(mission_id,url,domain,title,raw_text,word_count,harvest_method,language,
             quality_score,author,published_date,keywords,harvested_at)
           SELECT ?,url,domain,title,raw_text,word_count,harvest_method,language,quality_score,author,published_date,keywords,NOW()
           FROM hive_content WHERE mission_id=? AND url=? ORDER BY word_count DESC,id LIMIT 1""",[mission_id,d["mission"],d["url"]])
        db.execute("""INSERT INTO hive_sources(mission_id,url,domain,title,snippet,source_type,harvest_method,score_total,
           score_relevance,score_authority,status,evidence_tier,verification_status,persistent_id,provenance,is_open_access,is_primary)
           SELECT ?,url,domain,title,snippet,source_type,harvest_method,score_total,score_relevance,score_authority,'done',
           evidence_tier,verification_status,persistent_id,provenance,is_open_access,is_primary FROM hive_sources
           WHERE mission_id=? AND url=? ON CONFLICT DO NOTHING""",[mission_id,d["mission"],d["url"]])
        reused+=1
    return reused

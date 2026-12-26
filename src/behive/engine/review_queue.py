"""Durable human review decisions for evidence-backed findings."""
from __future__ import annotations
import json
from behive.engine.db import connect

SCHEMA="""
CREATE TABLE IF NOT EXISTS hive_claim_reviews (
 id SERIAL PRIMARY KEY, mission_id VARCHAR NOT NULL, claim_id INTEGER NOT NULL,
 decision VARCHAR NOT NULL, note TEXT, reviewer VARCHAR DEFAULT 'user',
 created_at TIMESTAMP DEFAULT NOW(), updated_at TIMESTAMP DEFAULT NOW(),
 UNIQUE(mission_id,claim_id));
CREATE INDEX IF NOT EXISTS idx_claim_reviews_mission ON hive_claim_reviews(mission_id,decision,updated_at DESC);
ALTER TABLE hive_claim_reviews ADD COLUMN IF NOT EXISTS review_hash TEXT;
ALTER TABLE hive_claims ADD COLUMN IF NOT EXISTS integrity_status VARCHAR DEFAULT 'unaudited';
ALTER TABLE hive_claims ADD COLUMN IF NOT EXISTS integrity_score DOUBLE PRECISION DEFAULT 0;
ALTER TABLE hive_claims ADD COLUMN IF NOT EXISTS integrity_details JSONB DEFAULT '{}'::jsonb;
"""
def ensure_schema(db=None):
    owned=db is None; db=db or connect()
    for s in (x.strip() for x in SCHEMA.split(';') if x.strip()): db.execute(s)
    if owned: db.close()

def list_reviews(mission_id: str) -> dict:
    db=connect(); ensure_schema(db)
    mission=db.execute("SELECT project_id,quality_metrics->>'consolidated'='true' FROM hive_missions WHERE id=?",[mission_id]).fetchone()
    if not mission:
        db.close(); raise ValueError('Mission not found')
    current=None
    if mission[1]:
        from behive.engine.corroboration import consolidated_claims
        with db.cursor() as cur:
            current={r[7] for r in consolidated_claims(cur,mission_id) or []}
    rows=db.execute("""SELECT c.id,c.claim,c.evidence,c.source_url,c.claim_type,c.confidence,c.quality_score,
        c.verified,c.source_tier,c.quality_details,
        CASE WHEN r.decision='approved' AND r.review_hash IS DISTINCT FROM
          c.quality_details->'quality_review'->>'review_hash' THEN 'pending' ELSE r.decision END,
        r.note,r.updated_at,COALESCE(c.integrity_status,'unaudited'),COALESCE(c.integrity_score,0),
        COALESCE(c.integrity_details,'{}'::jsonb),COALESCE(c.is_garbage,FALSE),c.mission_id,q.question
        FROM hive_claims c JOIN hive_missions m ON m.id=c.mission_id
        LEFT JOIN hive_questions q ON q.id=m.question_id AND q.project_id=m.project_id
        LEFT JOIN hive_claim_reviews r ON r.mission_id=c.mission_id AND r.claim_id=c.id
        WHERE c.mission_id=? OR (? AND m.project_id=? AND q.status<>'archived'
          AND m.status IN ('done','insufficient') AND c.quality_details->'quality_review' IS NOT NULL)
        ORDER BY CASE WHEN r.decision IS NULL THEN 0 WHEN r.decision='needs_more' THEN 1 ELSE 2 END,
        c.quality_score DESC,c.id DESC LIMIT 500""",[mission_id,bool(mission[1]),mission[0]]).fetchall()
    db.close()
    items=[{'id':r[0],'claim':r[1],'evidence':r[2] or '','source_url':r[3] or '','claim_type':r[4] or 'finding','confidence':r[5] or 0,'quality':r[6] or 0,'verified':bool(r[7]),'source_tier':r[8],'quality_details':r[9] or {},'decision':r[10] or 'pending','note':r[11] or '','reviewed_at':r[12],'integrity_status':r[13],'integrity_score':r[14],'integrity_details':r[15] or {},'quarantined':bool(r[16])} for r in rows]
    for item,row in zip(items,rows):
        item.update(mission_id=row[17],question=row[18])
        if current is not None and item['id'] not in current:
            item['quarantined']=True
    active=[x for x in items if not x['quarantined']]
    return {'mission_id':mission_id,'project_id':mission[0],'items':items,'metrics':{
        'total':len(active),'quarantined':len(items)-len(active),
        'pending':sum(x['decision']=='pending' for x in active),
        'approved':sum(x['decision']=='approved' for x in active),
        'rejected':sum(x['decision']=='rejected' for x in items),
        'needs_more':sum(x['decision']=='needs_more' for x in active)}}

def decide(mission_id: str, claim_id: int, decision: str, note: str='') -> dict:
    if decision not in {'approved','rejected','needs_more','pending'}: raise ValueError('Unsupported review decision')
    db=connect(); ensure_schema(db)
    claim=db.execute("""SELECT c.claim,c.integrity_status,c.is_garbage,
        c.quality_details->'quality_review',r.decision FROM hive_claims c LEFT JOIN hive_claim_reviews r
        ON r.claim_id=c.id AND r.mission_id=c.mission_id WHERE c.id=? AND c.mission_id=?""",
        [claim_id,mission_id]).fetchone()
    if not claim: db.close(); raise ValueError('Finding not found')
    if decision=="approved" and (claim[1]!="supported" or claim[2]):
        db.close()
        raise ValueError('Cannot approve an unaudited or withheld finding')
    if decision=="approved" and claim[3]:
        from behive.engine.corroboration import reviewed_rows
        rows,_=reviewed_rows(db,missions=[mission_id])
        if not any(r["claim_id"]==claim_id and r["verdict"]=="direct" for r,_ in rows):
            db.close()
            raise ValueError('Evidence changed or lacks a current scope review. Recheck before approval.')
    # Retain the original observation and allow a human decision to be withdrawn.
    # Reversal can only release this specific hold, never a citation or scope quarantine.
    db.execute("""UPDATE hive_claims SET is_garbage=CASE WHEN ? THEN TRUE ELSE
                COALESCE((quality_details->>'held_before_rejection')::boolean,FALSE)
                OR integrity_status IS DISTINCT FROM 'supported'
                OR COALESCE(quality_details->>'quality_verdict','direct')<>'direct' END,
              quality_details=CASE WHEN ? THEN
                  COALESCE(quality_details,'{}'::jsonb)||jsonb_build_object('human_rejected',TRUE,
                    'held_before_rejection',COALESCE((quality_details->>'held_before_rejection')::boolean,is_garbage,FALSE))
                ELSE quality_details-'human_rejected'-'held_before_rejection' END
              WHERE mission_id=? AND id=? AND (? OR quality_details->>'human_rejected'='true')""",
              [decision=='rejected',decision=='rejected',mission_id,claim_id,decision=='rejected'])
    db.execute("""INSERT INTO hive_claim_reviews (mission_id,claim_id,decision,note,review_hash)
                 SELECT mission_id,id,?,?,quality_details->'quality_review'->>'review_hash'
                 FROM hive_claims WHERE mission_id=? AND id=?
                 ON CONFLICT (mission_id,claim_id) DO UPDATE SET decision=EXCLUDED.decision,
                 note=EXCLUDED.note,review_hash=EXCLUDED.review_hash,updated_at=NOW()""",
                 [decision,note[:2000],mission_id,claim_id])
    db.close()
    from behive.engine.decision_ledger import record
    record(mission_id,'human_review',f'{decision.replace("_"," ").title()}: {claim[0][:240]}',note or 'Human evidence review decision',impact='supports' if decision=='approved' else 'weakens' if decision=='rejected' else 'changes',before={'review':claim[4] or 'pending'},after={'review':decision},reversal_conditions='Revisit if the source, extraction, or contradictory evidence materially changes.')
    from behive.engine.corroboration import refresh_coverage
    return {'claim_id':claim_id,'decision':decision,**(refresh_coverage(mission_id) or {})}

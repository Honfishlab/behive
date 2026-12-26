"""Primary-source policy for new study-reviewed observations, including replay."""
from __future__ import annotations

import os
import re


def primary_required(db, mission_id):
    # Child dispatch snapshots the policy. Root runs and replays use project settings.
    if os.getenv("BEHIVE_REQUIRE_PRIMARY") == "1":
        return True
    override = os.getenv("BEHIVE_PRIMARY_SOURCES_REQUIRED")
    if override in ("0", "1"):
        return override == "1"
    row = db.execute("""SELECT COALESCE((p.agent_policy->>'primary_sources_required')::boolean, TRUE)
                        FROM hive_missions m JOIN hive_projects p ON p.id=m.project_id
                        WHERE m.id=?""", [mission_id]).fetchone()
    return bool(row and row[0])


def enforce_primary(db, mission_id, url, result, required):
    """Unknown source identity is not positive primary evidence. Preserve background."""
    if not required or result["verdict"] != "direct":
        return
    record = db.execute("""SELECT title, provenance FROM hive_sources
        WHERE mission_id=? AND url=? AND is_primary IS TRUE AND verification_status='registry_verified'
        ORDER BY id DESC LIMIT 1""", [mission_id, url]).fetchone()
    if record:
        types = (record[1] or {}).get("publication_types", [])
        if not re.search(r"\b(review|meta.analysis|conference|congress|editorial|commentary|protocol|retracted)\b",
                         f"{record[0]} {types}", re.I) and result.get("design") not in {
                None, "review", "unknown", "conference", "other"}:
            result["primary_status"] = "registry_primary"
            return
    result.update(verdict="background", grade="background or rejected",
                  primary_status="unconfirmed", independently_corroborated=False,
                  quality_index=round(max(0, result.get("quality_index", 0) - .20), 3),
                  reason="Primary-source policy: a verified primary study record is required. "
                         "Secondary or unconfirmed material is retained as background.")

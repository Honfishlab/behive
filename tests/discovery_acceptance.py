"""Integration tests. Refuse to run outside the disposable Docker lab."""
import os
from urllib.parse import urlsplit


def setup():
    url = urlsplit(os.environ["BEHIVE_DB_URL"])
    assert (url.hostname, url.path) == ("labdb", "/behive_crossview_test")
    assert not os.environ.get("DATABASE_URL")
    from behive.engine import (db, authority, citation_auditor, controller, discovery_paths,
                               evidence_ledger, frontier, review_queue, study_registry, decision_ledger)
    from behive.engine.analyst import ANALYSIS_SCHEMA
    assert db.PG_HOST == "labdb" and db.PG_DATABASE == "behive_crossview_test"
    with db.connect() as con:
        assert con.execute("SELECT current_database()").fetchone()[0] == db.PG_DATABASE
        for mod in (controller, citation_auditor, review_queue, frontier, discovery_paths,
                    evidence_ledger, study_registry, decision_ledger):
            mod.ensure_schema(con)
        authority._ensure_schema(con)
        con.execute(ANALYSIS_SCHEMA)
        con.commit()


if __name__ == "__main__":
    # Exercise the actual app's startup migrations before lab helpers can mask gaps.
    from unittest.mock import patch
    url = urlsplit(os.environ.get("BEHIVE_DB_URL", ""))
    if ((url.hostname, url.path) != ("labdb", "/behive_crossview_test")
            or os.environ.get("DATABASE_URL")):
        raise RuntimeError("Start only inside the disposable research lab")
    from fastapi.testclient import TestClient
    from behive import server
    with patch("behive.engine.spark_inference.inference_status",
               return_value={"mode":"test","detail":"no model needed","ready":False}), TestClient(server.app) as client:
        assert client.get("/app").is_success
        with server.get_db() as conn, conn.cursor() as cur:
            cur.execute("""SELECT to_regclass('hive_dispatch_credits'),to_regclass('hive_path_synthesis'),
                            to_regclass('hive_quality_reviews'),to_regclass('hive_citation_audits')""")
            assert all(cur.fetchone())
            cur.execute("SELECT review_hash FROM hive_claim_reviews LIMIT 0")
    print("Startup migrations passed")
    setup()
    from cross_view_postgres import main
    main()

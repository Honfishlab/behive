"""Standalone acceptance check. Requires a fresh schema-only behive_crossview_test DB."""
import os
from urllib.parse import urlsplit
from unittest.mock import patch


def main():
    import psycopg2
    from fastapi.testclient import TestClient
    name = "behive_crossview_test"
    url = urlsplit(os.environ.get("DATABASE_URL") or os.environ["BEHIVE_DB_URL"])._replace(path="/"+name).geturl()
    os.environ.update(DATABASE_URL=url, BEHIVE_DB_URL=url, HIVE_PG_DATABASE=name)
    from behive import server
    from behive.engine import db, living_summary
    assert db.PG_DATABASE == name
    with psycopg2.connect(url) as con, con.cursor() as cur:
        cur.execute("select current_database(),(select count(*) from hive_missions)")
        assert cur.fetchone() == (name, 0)
        for key in ('foreign','target'):
            cur.execute("insert into hive_projects(id,title,root_question) values(%s,%s,'NAD metabolism')",(key,key))
            cur.execute("insert into hive_questions(id,project_id,question) values(%s,%s,%s)",(key,key,key+' question'))
            cur.execute("insert into hive_missions(id,topic,project_id,question_id) values(%s,'NAD metabolism',%s,%s)",(key,key,key))
            cur.execute("insert into hive_claims(mission_id,claim,evidence,source_url) values(%s,%s,'Observed NAD metabolism','https://example.org/nad')",(key,key+' observation'))
            cur.execute("insert into hive_discovery_nodes(id,mission_id,label,node_type,epistemic_state) values(%s,%s,%s,'concept','observed')",(key,key,key+' node'))
        for title in ('NAD metabolism','Retail forecasts'):
            cur.execute("insert into hive_content(mission_id,title,url) values('target',%s,%s)",(title,'https://example.org/'+('nad' if title.startswith('NAD') else 'retail')))
        cur.execute("insert into hive_evidence_passages(mission_id,source_url,passage) values('target','https://example.org/nad','Unreviewed sample')")
    client = TestClient(server.app)
    def get(path):
        r = client.get(path)
        assert r.status_code == 200, (path,r.text[:500])
        return r
    page=get('/projects/target/questions/target/evidence').text
    assert 'target observation' in page and 'foreign observation' not in page and '1 unreviewed excerpts' in page
    assert client.get('/projects/foreign/questions/target/evidence').status_code == 404
    evidence=get('/research/target/evidence').json()
    for view in ('library','bibliography'):
        assert [x['title'] for x in evidence[view]] == ['NAD metabolism']
    assert [x['claim'] for x in get('/research/target/reviews').json()['items']] == ['target observation']
    graph=get('/research/target/discovery').json()
    assert 'target node' in str(graph) and 'foreign node' not in str(graph)
    with patch.object(living_summary,'complete',return_value='{"sections":[]}'):
        summary=get('/research/target/summary').text
    assert 'target question' in summary and 'foreign question' not in summary
    assert 'target observation' in summary and 'Unreviewed sample' not in summary
    print("Cross-view PostgreSQL acceptance passed")


if __name__ == "__main__":
    main()

from unittest.mock import MagicMock, patch
from behive.discovery_api import question_evidence
from behive.engine.research_intent import assess_relevance, build_query_families


def test_branch_collection():
    topic = 'Build an evidence map of "salt marsh" and "tidal forest"'
    for title, observation, admitted in [('salt marsh','Storage increased.',True),
            ('salt marsh','Storage did not increase.',True), ('tidal forest','Adjacent habitat.',True),
            ('Online shopping','Carbon offsets in retail.',False)]:
        result = assess_relevance(topic,title,observation)
        assert result['accepted'] == admitted
        assert not result['all_entities_present']
    assert len(build_query_families(topic)) == 4
    assert len(build_query_families('Build an evidence map of salt marsh and tidal forest')) == 4


def test_outage_page():
    db = MagicMock()
    cur = db.cursor.return_value
    cur.fetchone.return_value = ('Marsh <probe>', 'queued')
    cur.fetchall.side_effect = [[('run1','insufficient',{'outcome_code':'extractor_unavailable'})],
        [('salt marsh carbon',)], [('Marsh study','https://example.org/study')],
        [], [('Storage increased.','https://example.org/study')]]
    with patch('behive.discovery_api._db',return_value=db):
        page = question_evidence('project1','q1').body.decode()
    assert 'Marsh &lt;probe&gt;' in page and '0 findings' in page
    assert '1 unreviewed excerpts' in page and 'Recover this attempt' in page
    assert cur.execute.call_args_list[1].args[1] == ('project1','q1')
    db.close.assert_called_once()

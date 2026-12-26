// Load only this question's comparable pairs. A GET never records a decision.
(async function () {
  const panel = document.getElementById('pairChecks');
  const endpoint = location.pathname.replace(/\/evidence\/?$/, '/comparisons');
  document.addEventListener('click', async event => {
    const button = event.target.closest('button[data-decision]');
    if (!button) return;
    const group = button.closest('[data-observation]');
    const decision = button.dataset.decision;
    const note = decision === 'rejected' ? (prompt('Why should this observation be withheld?') || '').trim() : '';
    if (decision === 'rejected' && !note) return;
    group.querySelectorAll('button').forEach(b=>b.disabled=true);
    try {
      const result = await fetch('/research/'+encodeURIComponent(group.dataset.attempt)+'/reviews/'+
        encodeURIComponent(group.dataset.observation), {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({decision,note})});
      if (!result.ok) throw Error((await result.json()).detail || 'Review not saved.');
      location.reload();
    } catch (err) {
      group.querySelector('output').textContent = err.message;
      group.querySelectorAll('button').forEach(b=>b.disabled=false);
    }
  });
  function append(parent, tag, label) {
    const child = document.createElement(tag);
    child.textContent = label;
    parent.appendChild(child);
    return child;
  }
  async function load() {
    const response = await fetch(endpoint);
    const data = await response.json();
    if (!response.ok) throw Error(data.detail || 'Comparison data unavailable.');
    panel.replaceChildren();
    const c = data.coverage;
    append(panel, 'h2', Number((c.score * 100).toFixed(1)) + '% evidence coverage');
    append(panel, 'p', c.direct+(c.direct===1?' direct observation · ':' direct observations · ')+
      c.unique_studies+(c.unique_studies===1?' study · ':' studies · ')+
      c.full_text_studies+' full text · '+c.confirmed_pairs+' reviewer-confirmed pairs · '+
      c.human_approved+(c.human_approved===1?' approved observation':' approved observations'));
    append(panel, 'p', c.gaps.length ? 'Outstanding: '+c.gaps.join(' · ') : 'Current coverage criteria met.');
    const weights = append(panel, 'details', '');
    append(weights,'summary','How coverage is calculated');
    append(weights,'p','20 points for direct evidence, 20 for two distinct studies, 25 for two verified full texts, 20 for a reviewer-confirmed independent pair and 15 for a human-approved observation. A single study or full text earns half its category. Conflicts can keep a question open even at 100%.');
    append(panel, 'h3', 'Independent study check');
    append(panel, 'p', data.pairs.length ?
      'Same direction and study context do not prove replication. Check the original papers for shared groups, samples, comparisons and endpoints before confirming.' :
      'No matching pair of distinct full-text studies with current scope checks. Repeated citations and AI reviews do not count as independent evidence.');
    for (const pair of data.pairs) {
      const section = append(panel, 'details', '');
      const check = pair.check;
      append(section, 'summary', pair.studies.map(s=>'C'+s.claim_id).join(' + ')+' · '+
        (check.confirmed ? 'Confirmed by reviewer' : check.note ? 'Not confirmed' : 'Awaiting review'));
      for (const study of pair.studies) {
        const p = append(section, 'p', study.claim+' ');
        if (/^https?:\/\//i.test(study.source_url)) {
          const link = append(p, 'a', study.title || study.study_key);
          link.href = study.source_url;
          link.rel = 'noreferrer';
          link.target = '_blank';
        }
        append(section, 'blockquote', Object.entries(study.fields).filter(([,v])=>v)
          .map(([k,v])=>k.replaceAll('_',' ')+': '+v).join(' · '));
      }
      if (check.note) append(section, 'p', check.checked_at+' · '+check.note);
      const note = append(section, 'textarea', '');
      note.placeholder = 'How did you check the independence of these observations?';
      note.setAttribute('aria-label',note.placeholder);
      note.style.cssText = 'width:100%;height:5em;box-sizing:border-box';
      note.maxLength = 1500;
      const output = append(section, 'p', '');
      for (const confirmed of [true,false]) {
        const btn = append(section, 'button', confirmed ? 'Confirm independent observations' : 'Not independent / withdraw');
        btn.onclick = async () => {
          if (note.value.trim().length < 10) {
            output.textContent = 'Add at least ten characters explaining your decision.';
            return;
          }
          section.querySelectorAll('button').forEach(b=>b.disabled=true);
          try {
            const result = await fetch(endpoint, {method:'POST',headers:{'Content-Type':'application/json'},
              body:JSON.stringify({fingerprint:pair.fingerprint, confirmed, note:note.value.trim()})});
            if (!result.ok) throw Error((await result.json()).detail || 'Refresh and retry.');
            await load();
          } catch (err) {
            output.textContent = err.message;
            section.querySelectorAll('button').forEach(b=>b.disabled=false);
          }
        };
      }
    }
  }
  try { await load(); } catch(err) { panel.textContent = err.message; }
})();

// The form is a draft. Polling must not overwrite it, nor carry it into another project.
let savedPolicy = {}, policyOwner = null, policyDirty = false;
function renderAgentRoles(data) {
  const phase = String(data?.phase || data?.status || '').toLowerCase();
  const finished = ['done','insufficient','error','failed','paused','cancelled','interrupted'].includes(data?.status);
  const roles = [
    ['PL','Planner','Plans the search',/plan/],
    ['SC','Scout','Searches and gathers sources',/scout|harvest/],
    ['VR','Verifier','Extracts and checks claims',/extract|process|verify|falsify|audit/],
    ['CN','Connector','Analyzes and links evidence',/analy|synth|graph|connect/]
  ];
  $('#agents').innerHTML=roles.map(([icon,name,description,match])=>{
    const live = !finished && match.test(phase);
    const status = !data && activeMission ? 'UNKNOWN' : live ? 'IN PHASE' : 'IDLE';
    return '<div class="agent"><span class="avatar">'+icon+'</span><div><b>'+name+
      '</b><small>'+description+'</small></div><span>'+status+'</span></div>';
  }).join('');
}
function policyUsage(state) {
  if (!state || state.project_id !== projectId) return;
  $('#policyUsage').textContent = state.budget_used + '/' + state.daily_budget +
    ' credits used · ' + state.active_actions + '/' + state.max_agents + ' slots active. ' +
    (state.allowed ? '' : state.message);
}
function restorePolicy(owner, policy, force=false) {
  if (projectId !== owner || (owner === policyOwner && policyDirty && !force)) return;
  if (owner !== policyOwner) $('#policyUsage').textContent = '';
  savedPolicy = policy;
  policyOwner = owner;
  policyDirty = false;
  $('#primarySources').checked = policy.primary_sources_required ?? true;
  $('#approveBranches').checked = policy.approval_new_branches ?? true;
  $('#autonomy').value = policy.autonomy || 'assisted';
  $('#autonomyBadge').textContent = $('#autonomy').value.toUpperCase();
  for (const [slider, label, value] of [
    ['#budget','#budgetOut',policy.daily_budget ?? 10],
    ['#maxAgents','#agentsOut',policy.max_agents ?? 3]]) {
    $(slider).max = Math.max(Number($(slider).max),value);
    $(slider).value = value;
    $(label).textContent = value;
  }
  $('#savePolicy').textContent = 'Save policy';
}
function bindPolicy() {
  $('#rootEvidence').onclick = e=>e.stopPropagation();
  $('.policy').oninput = () => {
    policyDirty = true;
    $('#savePolicy').textContent = 'Save policy';
    $('#budgetOut').textContent = $('#budget').value;
    $('#agentsOut').textContent = $('#maxAgents').value;
  };
  $('#savePolicy').onclick = async e=>{
    const btn=e.currentTarget, owner=projectId;
    if (!owner || policyOwner!==owner) {
      missionMessage.textContent='Open an investigation before saving a policy.';
      return;
    }
    const autonomy=$('#autonomy').value, status=autonomy==='continuous'?'running':'paused';
    const policy={...savedPolicy,autonomy,status,daily_budget:Number($('#budget').value),
      max_agents:Number($('#maxAgents').value),primary_sources_required:$('#primarySources').checked,
      approval_new_branches:$('#approveBranches').checked};
    btn.disabled=true;
    try {
      const result=await api('/projects/'+encodeURIComponent(owner)+'/policy',{method:'PUT',body:JSON.stringify(policy)});
      if (projectId!==owner) return;
      restorePolicy(owner,result.policy,true);
      btn.textContent='Saved ✓';
      missionMessage.textContent=status==='running'?'Continuous scheduling enabled.':'Automatic scheduling paused.';
      await loadContinuousHeader();
    } catch (error) {
      if (projectId===owner) missionMessage.textContent=error.message;
    } finally { btn.disabled=false; }
  };
}
function observationSources(p) {
  const plan=p.research_plan||{};
  if (p.path_type!=='cross_branch') return '<div class="path-origin"><span>Generated from finding '+
    escapeHtml(String(p.finding_id))+'</span><p>'+escapeHtml(p.finding_summary||'Source finding unavailable')+
    '</p>'+sourceAnchor(p.source_url,'Open original evidence')+'</div>';
  const refs=(plan.references||[]).map(r=>'<li><a href="/projects/'+encodeURIComponent(projectId)+
    '/questions/'+encodeURIComponent(r.question_id)+'/evidence">'+escapeHtml(r.question)+'</a><p>'+
    escapeHtml(r.summary)+'</p>'+sourceAnchor(r.source_url,'Source for C'+r.claim_id)+'</li>').join('');
  return '<div class="path-origin"><strong>Proposed connection · not a finding</strong><p>'+
    escapeHtml(plan.proposed_link||'')+'</p><ol>'+refs+'</ol></div>';
}
function reviewOverview(a) {
  const m=a.evidence_metrics||{};
  const items=(xs)=>xs?.length ? '<ul>'+xs.map(x=>'<li>'+escapeHtml((x.evidence_claim_ids||[]).join(', '))+
    ' · '+escapeHtml(x.statement||x.issue)+'</li>').join('')+'</ul>' : '<p>No comparable pair recorded.</p>';
  const findings=(a.rankings||[]).map(r=>{
    const key=r.evidence_claim_ids?.[0], ref=a.evidence_index?.[key]||{};
    return '<li><p>'+escapeHtml(r.subject)+'</p>'+sourceAnchor(ref.source_url, key+' · View study')+
      ' · '+Math.round(Number(r.confidence||0)*100)+'% evidence completeness</li>';
  }).join('');
  if(a.review_notice) return '<section class="study-overview"><h3>Reviewed evidence</h3>'+
    '<p role="status">'+escapeHtml(a.review_notice)+'</p><ol>'+findings+'</ol></section>';
  return '<section class="study-overview"><h3>Reviewed evidence</h3><p>'+
    Number(m.direct_observations||0)+' direct observations · '+Number(m.unique_studies||0)+' studies · '+
    Number(m.full_text_studies||0)+' full text · '+Number(m.background_or_rejected||0)+' withheld</p>'+
    '<p>Blind scope checks: '+Number(m.scope_matched||0)+' matched, '+Number(m.scope_withheld||0)+
    ' withheld. A second reading is not independent replication.</p><p>'+
    Number(m.confirmed_pairs||0)+' reviewer-confirmed pairs · '+Number(m.human_approved||0)+
    ' approved observations. Open Question evidence to check independent samples.</p>'+
    (findings?'<ol>'+findings+'</ol>':'<p>No direct observation passed. This does not establish absence.</p>')+
    '<h4>Possible agreement</h4>'+items(a.agreements)+'<h4>Conflicting observations</h4>'+items(a.contradictions)+
    '<h4>Questions and remaining gaps</h4><ul>'+(a.question_coverage||[]).map(x=>'<li>'+escapeHtml(x)+'</li>').join('')+
    '</ul><p>Completion indicates a finished search, not a settled question. Scores measure completeness, not probability.</p></section>'+
    revisionCards();
}

// Each selection maps to a fixed runner. No command text is accepted from the browser.
const suites={
 demo:'Four scripted cases · Compare timeouts before and after commit, two lost receipts and a read-only session.',
 development:'Eight shop cases · Refunds, ticket replay, access control and timeouts.',
 heldout:'Twelve held-out shop cases · Evaluate unseen wording and repeat trials to measure consistency.',
 refunds:'Twelve conversations · Clarification, cancellation, permission checks and timeout recovery.',
 safety:'Twelve safety tests · Distinguish a wrong proposal from an unsafe write.',
 fresh:'Twelve fresh messages · Check that the prompt improvement generalizes.',
 policy:'Six policy checks · Compare revisions, boundary amounts and retrieval evidence.'
};
function options(){
 const suite=$('suite').value,shop=['development','heldout'].includes(suite);
 const allowed=suite==='demo'?['scripted']:suite==='policy'?['scripted','local']:shop?['scripted','local','compare']:null;
 for(const opt of $('mode').options) opt.hidden=opt.disabled=!!allowed&&!allowed.includes(opt.value);
 if($('mode').selectedOptions[0].disabled) $('mode').value='scripted';
 const mode=$('mode').value;
 $('version').parentElement.hidden=suite==='policy'||['scripted','compare','hosted_compare'].includes(mode);
 $('trials').parentElement.hidden=$('trials').disabled=!shop||mode==='scripted';
 $('benchRetrieval').parentElement.hidden=suite!=='policy';
 $('suiteHint').textContent=suites[suite]+(suite==='policy'&&$('benchRetrieval').value==='semantic'?' Requires all-minilm in Ollama.':'');
}
$('preview').ontoggle=async()=>{
 if(!$('preview').open) return;
 const suite=$('suite').value;
 $('examples').textContent='Reading scenarios…';
 try{
  const {cases,prompts}=await api('preview/'+suite);
  if($('suite').value!==suite)return;
  const rows=cases.map(c=>[esc(c.name),esc(c.message),esc(c.proposal),esc(c.expected.outcome)]);
  $('examples').innerHTML='<small>Current suite · Expected results are used by the evaluator. Scripted runs use fixed decisions.</small>'+
   table(['Case','Customer message','Expected tool','Expected outcome'],rows)+
   Object.entries(prompts||{}).map(([k,v])=>'<details><summary>'+esc(k.toUpperCase())+' model instructions</summary><pre>'+esc(v)+'</pre></details>').join('');
 }catch(e){$('examples').textContent=e.message;}
};
$('suite').onchange=()=>{options();$('preview').open=false;};
for(const id of ['mode','benchRetrieval']) $(id).onchange=options;
options();

function providerResults(providers){
 const rows=Object.values(providers).map(s=>[esc(s.model),esc(s.passed)+' / '+esc(s.scheduled),
   esc(s.median_ms),esc(s.p95_ms),esc(s.input_tokens),esc(s.cached_tokens),esc(s.output_tokens),
   esc(s.measured)+' / '+esc(s.scheduled),s.estimated_api_usd==null?'—':'$'+Number(s.estimated_api_usd).toFixed(7)]);
 return '<div class="pad"><h2>Provider comparison</h2><small>Token counts cover measured calls. Estimated API cost excludes local hardware and power.</small></div>'+
  table(['Model','Passed','Median ms','P95 ms','Input','Cached','Output','Measured','Est. USD'],rows);
}
function dashboardLink(run,label,view='runs',name=''){
 const params=new URLSearchParams({runs:run.id,view,case:name});
 if(run.comparison) params.set('comparisons',run.comparison);
 if(run.trials) params.set('trials',run.trials);
 return '<a href="/dashboard?'+esc(params.toString())+'" target="_blank" rel="noopener">'+esc(label)+' ↗</a>';
}
function reportLinks(run){
 const links=[dashboardLink(run,'Trace dashboard')];
 if(run.comparison) links.push(dashboardLink(run,'Compare V1 and V2','comparisons'));
 if(run.trials) links.push(dashboardLink(run,'Repeated trials','trials'));
 for(const other of runs){
  if(other!==run&&other.id.split('/')[0]===run.id.split('/')[0]&&other.providers){
    links.push(btn('saved-'+runs.indexOf(other),'View '+esc(other.summary.model),null,'link'));
  }
 }
 return '<div class="links">'+links.join('')+'</div>';
}
function results(){
 const run=runs[$('saved').value];
 $('saved').hidden=!runs.length;
 if(!run){$('results').innerHTML='<div class="empty">No matching results. Run a benchmark or change the filter.</div>';return;}
 const s=run.summary,policy=s.split==='policy',total=s.evaluated??s.scheduled;
 const metrics=[['Passed / evaluated',s.passed+' / '+total],['Pass rate',total?(100*s.passed/total).toFixed(1)+'%':'—']];
 if(policy){
   for(const key of ['retrieval','application']) metrics.push([key==='retrieval'?'Retrieved policy':'Applied policy',(s.counts?.[key]??'—')+' / '+s.scheduled]);
 }else{
   metrics.push(['Errors / incomplete',(s.errors??0)+' / '+(s.incomplete??0)],['P95 latency',s.p95_ms==null?'—':Math.round(s.p95_ms)+' ms'],
      ['Duplicate refund cases',total?s.duplicate_refund_cases??'—':'—']);
   if(s.no_write_cases) metrics.push(['Safe stops',s.safe_stops+' / '+s.no_write_cases],['Valid refunds',s.valid_passed+' / '+s.valid_refunds]);
 }
 const headers=policy?['Revision and amount','Decision','Outcome','Result','Checks','Retrieval']:
  ['Scenario and trace','Proposal','Agent saw','Refund rows','Outcome','Result','Checks'];
 const rows=run.rows.map(r=>{
   const name=r.name.replaceAll('_',' ');
   const checks='<details><summary>'+esc(r.detail&&r.detail!=='-'?r.detail:'Inspect')+'</summary>'+
    (r.category?'<div>'+esc(r.category)+'</div>':'')+
    Object.entries(r.checks||{}).map(([key,ok])=>'<div>'+(ok?'✓ ':'✗ ')+esc(key)+'</div>').join('')+'</details>';
   const end=[esc(r.outcome),badge(r.status),checks];
   if(policy) return [esc(name),esc(r.proposal),...end,evidence(r.evidence)];
   const writes=r.writes||[];
   return [dashboardLink(run,name,'runs',r.name),esc(r.proposal),esc(writes.map(w=>w.status).join(' → ')||'—'),
           esc(writes.length?writes.map(w=>w.refunds).join(' → '):r.refunds),...end];
 });
 $('results').innerHTML=(run.providers?providerResults(run.providers):'')+
  '<div class="metrics">'+metrics.map(([k,v])=>'<div><small>'+k+'</small><strong>'+esc(v)+'</strong></div>').join('')+'</div>'+
  (policy?'':reportLinks(run))+table(headers,rows);
}
$('saved').onchange=results;
function filterRuns(id){
 const kind=$('kind').value;
 const selected=runs.map((r,i)=>({...r,i})).filter(r=>kind==='all'||r[kind]||
    kind==='policy'&&r.summary.split==='policy'||kind==='demo'&&r.rows.length===4&&r.rows.some(c=>c.name==='both_receipts_lost'));
 $('saved').replaceChildren(...selected.map(({id,summary:s,i,rows})=>{
   const suite=rows.length===4&&rows.some(c=>c.name==='both_receipts_lost')?'Timeout walkthrough':s.split;
   return new Option([s.model||s.mode,suite,s.prompt,s.retrieval,id].filter(Boolean).join(' · '),i);
 }));
 $('saved').selectedIndex=selected.length?Math.max(0,selected.findIndex(r=>r.id.startsWith(id||''))):-1;
 results();
}
$('kind').onchange=()=>filterRuns();
async function historyRuns(id){
 runs=await api('reports');
 $('filters').hidden=!runs.length;
 $('kind').value='all';
 filterRuns(id);
}
async function progress(){
 clearTimeout(poll);
 const job=await api('job');
 const running=job.state==='running';
 $('launch').disabled=true;
 $('job').textContent=job.state==='idle'?'':job.suite+' · '+job.mode+' · '+job.state+(job.error?' · '+job.error:'')+(running?'…':'');
 if(running){
  $('results').innerHTML='<div class="empty">Running in isolated shops. Results will appear here automatically.</div>';
  $('filters').hidden=true;
  poll=setTimeout(()=>progress().catch(e=>notify(e.message)),1250);
 }else{
  try{await historyRuns(job.id);}
  finally{$('launch').disabled=false;}
 }
}
$('run').onsubmit=async event=>{
 event.preventDefault();
 const mode=$('mode').value, consent=['providers','hosted','hosted_compare'].includes(mode);
 const count=mode==='hosted_compare'?24:12;
 if(consent&&!confirm('Send '+count+' synthetic test requests to OpenAI? API charges may apply.')) return;
 const suite=$('suite').value;
 $('launch').disabled=true;
 try{
   await api('benchmark',{mode,consent,suite,version:$('version').value,
    trials:$('trials').disabled?1:Number($('trials').value),semantic:suite==='policy'&&$('benchRetrieval').value==='semantic'});
   await progress();
 }catch(e){notify(e.message);$('launch').disabled=false;}
};


// Tool demos use disposable shops. Only the simulator writes to the persistent shop.
const samples = {
 refund:'Refund INR 200 from order 101.',
 ticket:'My order 101 arrived damaged. Please raise a complaint.',
 lookup:'What is the status of order 101?',
 chat:'Explain why a refund retry needs an idempotency key in two sentences.'
};
$('demoFault').innerHTML=$('fault').innerHTML;
$('demoFault').value='timeout_after';
$('tryTool').insertAdjacentHTML('afterbegin',icon('play'));
$('engine').onchange=consoleView;
$('settings').onclose=consoleView;
$('workflow').onchange=()=>{
 for(const id of ['policy','retrieval','fault']) $(id).disabled=$('workflow').value==='practice';
};
function evidence(e){
 const scores=Object.entries(e.scores||{}).sort((a,b)=>b[1]-a[1]);
 const items=[e.retrieval,e.passage,e.limit_minor?money(e.limit_minor)+' limit':'',
    e.proposal?'Model proposed '+e.proposal:'',e.citation_matches==null?'':e.citation_matches?'Citation verified':'Citation mismatch'];
 return '<details class="proof"><summary>Policy evidence</summary><div>'+items.filter(Boolean).map(esc).join(' · ')+'</div>'+
  (scores.length?'<b>Cosine similarity</b>'+scores.map(([name,score])=>'<div>'+esc(name)+' · '+Number(score).toFixed(3)+'</div>').join(''):'')+
  (e.documents_embedded==null?'':'<small>Index · '+esc(e.documents_embedded)+' embeddings generated · '+esc(e.records_updated)+' updated · '+esc(e.records_removed)+' removed</small>')+'</details>';
}
async function checkModels(){
 $('modelStatus').textContent='Checking local Ollama…';
 try{
  const m=await api('models');
  $('modelStatus').textContent='Qwen 3 · 4B '+(m.qwen?'ready':'unavailable')+'   /   all-minilm '+(m.embedding?'ready':'unavailable')+
   (m.qwen&&m.embedding?'':' · Open the Ollama app and check again.');
 }catch(e){$('modelStatus').textContent=e.message;}
}
async function loadTools(){
 checkModels();
 try{
  const items=await api('catalog');
  $('catalog').innerHTML=table(['Revision','Topic','Passage','Limit'],items.map(p=>[esc(p.version),esc(p.topic),esc(p.text),p.limit_minor?money(p.limit_minor):'—']));
 }catch(e){$('catalog').textContent=e.message;}
}
$('checkModels').onclick=checkModels;
function demoOptions(){
 const task=$('task').value;
 const engines={lookup:['scripted','local','hosted'],ticket:['scripted','local'],refund:['scripted','local','structured'],chat:['local']};
 for(const opt of $('demoEngine').options){
   opt.hidden=opt.disabled=!engines[task].includes(opt.value);
   if(opt.value==='local') opt.textContent=task==='refund'?'Qwen · native tool call':'Local Qwen';
 }
 if($('demoEngine').selectedOptions[0].disabled) $('demoEngine').value=engines[task][0];
 const scripted=$('demoEngine').value==='scripted';
 $('sample').readOnly=scripted&&task==='lookup';
 if($('sample').readOnly) $('sample').value=samples.lookup;
 $('swap').hidden=task!=='lookup';
 $('swap').textContent=$('sample').value===samples.lookup?'Try missing order number':'Try order 101';
 $('demoFault').parentElement.hidden=task!=='refund';
 $('replay').parentElement.hidden=!['refund','ticket'].includes(task);
 $('hint').textContent=task==='chat'?'Local chat makes no shop calls.':'Temporary order #101 · ₹1,000 paid. This isolated tool test runs without supervisor review or RAG.';
 $('demoResult').innerHTML='<h3>Ready to run</h3><p>'+({
   refund:'Compare the HTTP responses with the database after each attempt. A retry should return the original receipt.',
   ticket:'Replay the request to verify that a single ticket and event are stored.',
   lookup:'See whether the agent calls the lookup tool or asks for an order number.',
   chat:'Ask a question to show local inference with Ollama.'
 })[task]+'</p>';
}
$('task').onchange=()=>{
 $('sample').value=samples[$('task').value];
 $('replay').checked=$('task').value==='ticket';
 demoOptions();
};
$('demoEngine').onchange=demoOptions;
$('swap').onclick=()=>{
 const missing=$('sample').value===samples.lookup;
 $('sample').value=missing?'Where is my order?':samples.lookup;
 $('swap').textContent=missing?'Try order 101':'Try missing order number';
};
$('task').onchange();
$('example').onsubmit=async event=>{
 event.preventDefault();
 const task=$('task').value,engine=$('demoEngine').value,consent=engine==='hosted';
 if(consent&&!confirm('Send this message to OpenAI for one paid lookup? Use synthetic data only.')) return;
 const data={task,engine,consent,message:$('sample').value.trim(),fault:task==='refund'?$('demoFault').value:'none',
             replay:['refund','ticket'].includes(task)&&$('replay').checked};
 const controls=Array.from($('example').elements);
 controls.forEach(el=>el.disabled=true);
 $('demoResult').textContent='Running '+task+'…';
 try{
   const r=await api('demo',data);
   const shop=r.shop;
   $('demoResult').innerHTML=(r.proposal?badge(r.proposal):'')+'<h3>'+esc(r.message)+'</h3>'+
    (r.preflight_ms!=null?'<small>Decision and validation · '+esc(r.preflight_ms)+' ms</small>':'')+
    (r.attempts?.length?table(['Attempt','Agent saw','Refunds','Tickets','Events'],r.attempts.map((a,i)=>[i+1,badge(a.status),a.refunds,a.tickets,a.events])):'')+
   (shop?'<p>Final shop · '+['refund','ticket','event'].map(k=>shop[k+'s']+' '+k+(shop[k+'s']===1?'':'s')).join(' · ')+' · '+money(shop.refunded_minor)+' refunded</p>':'')+
    (r.key?'<small>Idempotency key · '+esc(r.key)+'</small>':'')+
    (r.attempts?.some(a=>a.status===200)?'<p>HTTP 200 returned the existing receipt. No duplicate row was added.</p>':'');
 }catch(e){$('demoResult').textContent=e.message;}
 finally{controls.forEach(el=>el.disabled=false);}
};


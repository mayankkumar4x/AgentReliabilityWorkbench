const $ = id => document.getElementById(id);
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => '&#'+c.charCodeAt(0)+';');
const money = n => '₹'+(n/100).toLocaleString('en-IN',{maximumFractionDigits:2});
const icons = {
  bag:'M4 7h16l1 14H3L4 7M8 9V6a4 4 0 018 0v3',
  bot:'M12 7V3h-2M6 7h12q3 0 3 3v7q0 3-3 3H6q-3 0-3-3v-7q0-3 3-3M8 12v2m8-2v2M1 12v3m22-3v3',
  pulse:'M2 12h5l3-9 4 18 3-9h5',
  chart:'M4 3v17h17M9 15v-4m5 4V5m5 10V8',
  check:'M4 12l5 5L20 6',
  shield:'M12 2l9 4v6q-1 7-9 10-8-3-9-10V6l9-4M8 12l3 3 5-6',
  data:'M3 6a9 4 0 0018 0 9 4 0 00-18 0v12a9 4 0 0018 0V6M3 12a9 4 0 0018 0',
  sim:'M3 4h18v14H3ZM9 21h6m-3-3v3M9 8l6 3-6 3z',
  settings:'M3 7h5m4 0h9M3 17h10m4 0h4M8 5h4v4H8zM13 15h4v4h-4z',
  send:'M12 20V4M5 11l7-7 7 7',
  box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M8 4l9 5',
  refund:'M4 11a8 8 0 118 9M4 4v7h7',
  ticket:'M2 6h20v4a2 2 0 000 4v4H2v-4a2 2 0 000-4zM15 7v2m0 3v1m0 3v1',
  arrow:'M3 12h17m-6-6 6 6-6 6',
  plus:'M12 5v14M5 12h14',
  help:'M2 12a10 10 0 1020 0 10 10 0 10-20 0M9 9a3 3 0 115 2l-2 2v1m0 3h.01',
  play:'M6 4l13 8-13 8z'
};
function icon(key){
  return '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="'+icons[key]+'"/></svg>';
}
const btn = (doIt,label,key,cls='') => '<button type="button" class="'+cls+'" data-do="'+doIt+'">'+(key?icon(key):'')+label+'</button>';
const badge = value => '<span class="tag '+esc(value)+'">'+esc(value).replaceAll('_',' ')+'</span>';
const pages = {
 sim:['Simulator','sim','Shop simulator','Place an order, simulate payment and test the support agent.'],
 tools:['Tool demos','play','Tool demos','Try a single request against a fresh shop. Your simulator records stay untouched.'],
 approvals:['Approvals','shield','Supervisor approvals','Review refunds of ₹250 or more. Both roles are simulated.'],
 records:['Records','data','Shop records','Inspect the local SQLite shop. Select an order number to reopen it.'],
 bench:['Benchmarks','chart','Benchmarks','Evaluate the agent against isolated test shops. Your orders stay untouched.']
};
document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',icon(el.dataset.icon)));
document.querySelector('[data-do=settings]').innerHTML=icon('settings');
document.querySelector('[data-do=guide]').insertAdjacentHTML('afterbegin',icon('help'));
document.querySelector('#chat button').innerHTML=icon('send');
$('launch').insertAdjacentHTML('afterbegin',icon('play'));
let state, page='sim', selected='', product='headphones', qty=1, busy=false, timer;
let waiting=null, ticket=false, messages=[], runs=[], poll;
const order = ()=> state.orders.find(o=>o.order_id===selected);
const productFor = id=>state.products.find(p=>p.id===id);
const picture = id=>'<svg class="art '+id+'" viewBox="0 0 200 150" aria-hidden="true"><use href="products.svg#'+id+'"/></svg>';
function notify(text){
 clearTimeout(timer);
 $('toast').hidden=false;
 $('toast').textContent=text;
 timer=setTimeout(()=>$('toast').hidden=true,5000);
}
async function api(path,body){
 const response=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Workbench':'1'},body:JSON.stringify(body)}:{});
 if(!response.ok){
   const err=await response.json().catch(()=>({}));
   throw Error(typeof err.detail==='string'?err.detail:'Request failed. Check Records and try again.');
 }
 return response.json();
}
function choose(id){
 selected=id;
 waiting=null;
 ticket=false;
 messages=[];
 $('message').value='';
}
async function refresh(){
 state=await api('state');
 render();
}
function render(){
 const count=state.approvals.filter(a=>['pending','approved'].includes(a.state)).length;
 document.querySelector('nav').innerHTML=Object.entries(pages).map(([id,[name,key]])=>
   btn(id,name+(id==='approvals'&&count?' <b>'+count+'</b>':''),key,page===id?'active':'')).join('');
 for(const id in pages) $(id).hidden=id!==page;
 $('heading').innerHTML='<div><h1>'+pages[page][2]+'</h1><p>'+pages[page][3]+'</p></div><span class="sandbox">'+icon('shield')+' Simulation only</span>';
 if(page==='sim'){storefront(); consoleView();}
 if(page==='records') records();
 if(page==='approvals') approvals();
}
function storefront(){
 const o=order(), p=productFor(o?.product||product);
 $('current').innerHTML='<option value="">New order</option>'+state.orders.map(x=>'<option value="'+x.order_id+'">#'+x.order_id+' · '+x.status+'</option>').join('');
 $('current').value=selected;
 $('current').hidden=!state.orders.length;
 $('current').disabled=!!waiting||busy;
 const steps=['Choose product','Payment','Order details'];
 const stage=!o?0:o.status==='pending'?1:2;
 let html='<div class="steps">'+steps.map((s,i)=>'<span class="'+(stage>=i?'on':'')+'"><b>'+(stage>i?icon('check'):i+1)+'</b>'+s+'</span>').join('<i></i>')+'</div>';
 if(!o){
   html+='<div class="products">'+state.products.map(x=>'<button class="product" data-do="product-'+x.id+'" aria-pressed="'+(x===p)+'">'+picture(x.id)+'<span>'+x.name+'</span><strong>'+money(x.amount_minor)+'</strong><i>'+icon('check')+'</i></button>').join('')+'</div>';
   html+='<div class="line">Quantity<div class="qty">'+btn('minus','−')+qty+btn('plus','+')+'</div></div>';
   html+='<div class="line total"><div><small>Order total</small><strong>'+money(p.amount_minor*qty)+'</strong></div>'+btn('place','Place order '+icon('arrow'),null,'primary')+'</div>';
 }else{
   html+='<div class="item">'+picture(p.id)+'<div>'+badge(o.status)+'<h3>'+p.name+'</h3>Order #'+selected+' · Qty '+o.quantity+'</div></div>';
   html+='<div class="line">Order total<strong>'+money(o.amount_minor)+'</strong></div>';
   if(stage===1) html+='<p>Demo wallet · No real money moves.</p><div class="line total">'+btn('cancel','Cancel order')+btn('pay','Simulate payment '+icon('arrow'),null,'primary')+'</div>';
   else html+=(o.paid_at?'<div class="line">Refunded<strong>'+money(o.refunded)+'</strong></div>':'')+'<div class="line total"><div><small>Refundable balance</small><strong>'+money(o.paid_at?o.amount_minor-o.refunded:0)+'</strong></div>'+btn('new','New order','plus','primary')+'</div>';
 }
 $('shop').innerHTML=html;
 $('shop').querySelectorAll('button').forEach(b=>b.disabled=busy||!!waiting||(b.dataset.do==='minus'&&qty===1)||(b.dataset.do==='plus'&&qty===10));
 const rows=state.operations.filter(r=>!o||r.order_id===selected).slice(0,4);
 $('activity').innerHTML=rows.map(r=>'<div class="event">'+badge(r.outcome)+' <span>#'+r.order_id+' · '+esc(r.details)+'</span><small>'+esc(r.created_at)+' UTC</small></div>').join('')||
   '<div class="empty">'+icon('pulse')+(o?'Order #'+selected+' · '+o.status+'. Try a quick action to see the agent response.':'Your agent actions and refund attempts will appear here.')+'</div>';
}
function consoleView(){
 const o=order();
 const practice=$('workflow').value==='practice';
 $('agentMode').textContent=['Refunds',practice?'Practice only':$('policy').value,
  $('engine').value==='local'?$('agentPrompt').value.toUpperCase():'Scripted',
  practice?'':$('retrieval').value,practice||$('fault').value==='none'?'':$('fault').selectedOptions[0].text].filter(Boolean).join(' · ');
 const greeting=o?'I can check order #'+selected+', open a ticket or help you request a refund.':'Hi! I’m your support agent. Place an order to try a status check, refund or support ticket.';
 $('messages').innerHTML='<div class="bubble">'+greeting+'</div>'+messages.map(m=>'<div class="bubble '+(m.user?'user':'')+'">'+esc(m.text)+(m.meta?'<small>'+esc(m.meta)+'</small>':'')+(m.evidence?evidence(m.evidence):'')+'</div>').join('')+(busy?'<small>Working…</small>':'');
 $('messages').scrollTop=$('messages').scrollHeight;
 $('quick').innerHTML=waiting||ticket?((waiting?.status==='ready'?btn('yes','Confirm','check'):'')+btn('stop','Cancel')):
  btn('lookup','Check status','box')+btn('refund','Request refund','refund')+btn('ticket','Open ticket','ticket');
 $('quick').querySelectorAll('button').forEach(b=>b.disabled=!o||busy);
 $('engine').disabled=busy||!!waiting;
 document.querySelector('[data-do=settings]').disabled=busy||!!waiting;
 $('message').placeholder=!o?'Place an order to start…':ticket?'Describe your issue…':waiting?waiting.status==='ready'?'Type yes or cancel':'Enter INR amount or cancel':'Refund order '+selected;
 for(const el of $('chat').elements) el.disabled=!o||busy;
}
async function ask(action,text){
 const key=waiting?.key||crypto.randomUUID();
 const message=text.trim();
 if(!message) return;
 messages.push({user:true,text:message});
 $('message').value='';
 consoleView();
 try{
   const r=await api('agent',{order:selected,key,message,action,policy:$('policy').value,
     version:$('agentPrompt').value,practice:$('workflow').value==='practice',
     local:$('engine').value==='local',semantic:$('retrieval').value==='semantic',fault:$('fault').value});
   waiting=r.waiting?{key,status:r.status}:null;
   const meta=[r.proposal,r.policy?.passage,r.policy?.decision,r.attempts?.join(' → ')].filter(Boolean).join(' · ');
   messages.push({text:r.message||r.status,meta,evidence:r.policy});
 }catch(e){waiting=null; messages.push({text:e.message});}
 ticket=false;
}
function table(headers,rows){
 return rows.length?'<div class="scroll"><table><thead><tr>'+headers.map(h=>'<th>'+esc(h.replaceAll('_',' '))+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<div class="empty">No matching records.</div>';
}
function approvals(){
 $('approvals').innerHTML='<article><div class="top"><h2>Review queue</h2>'+btn('approvals','Refresh','refund')+'</div>'+table(['Order','Amount','Policy','Expires · local','State','Decision'],state.approvals.map(a=>[
  btn('order-'+a.order_id,'#'+a.order_id,null,'link'),money(a.amount_minor),esc(a.policy),new Date(a.expires_at*1000).toLocaleString(),badge(a.state),
  ['pending','approved'].includes(a.state)?'<div class="end">'+(a.state==='pending'?btn('reject-'+a.idempotency_key,'Reject'):'')+btn('approve-'+a.idempotency_key,a.state==='pending'?'Approve':'Resume',null,'primary')+'</div>':'—'
 ]))+'</article>';
}
const tables=['orders','payments','refunds','tickets','approvals','events','operations'];
$('table').innerHTML=tables.map(t=>'<option value="'+t+'">'+t[0].toUpperCase()+t.slice(1)+'</option>').join('');
function records(){
 const term=$('search').value.toLowerCase();
 const list=$('table').value==='payments'?state.orders.filter(o=>o.paid_at).map(({order_id,paid_at,amount_minor})=>({order_id,paid_at,amount_minor,method:'Demo wallet'})):state[$('table').value];
 const keys=Object.keys(list[0]||{}).filter(k=>!($('table').value==='approvals'&&k==='status'));
 $('rows').innerHTML=table(keys.map(k=>k==='amount_minor'?'Amount':k),list.filter(r=>Object.values(r).join(' ').toLowerCase().includes(term)).map(r=>keys.map(k=>{
   const v=r[k];
   if(k==='order_id')return btn('order-'+v,'#'+v,null,'link');
   if(['amount_minor','refunded'].includes(k))return money(v);
   if(k==='expires_at')return new Date(v*1000).toLocaleString();
   if(['state','status','outcome'].includes(k))return badge(v);
   return esc(v);
 })));
}
$('table').onchange=()=>{$('search').value='';records();};
$('search').oninput=records;

async function perform(action){
 if(action==='policyDemo'){
   $('suite').value='policy';
   $('preview').open=false;
   $('mode').value='scripted';
   options();
   action='bench';
 }
 if(Object.hasOwn(pages,action)){
   page=action;
   if(page==='tools') loadTools();
   if(page==='bench') await progress();
 }else if(action.startsWith('saved-')){
   $('saved').value=action.slice(6);
   results();
 }else if(action==='guide'||action==='settings') $(action).showModal();
 else if(action.startsWith('product-')) product=action.slice(8);
 else if(action==='plus') qty++;
 else if(action==='minus') qty--;
 else if(action==='place'){
   const r=await api('orders',{key:crypto.randomUUID(),quantity:qty,product});
   choose(r.order);
 }else if(action==='new'||action.startsWith('order-')){
   if(waiting) await ask('reply','cancel');
   choose(action==='new'?'':action.slice(6));qty=1;page='sim';
 }else if(['pay','cancel'].includes(action)){
   const r=await api('orders/'+selected+'/'+action,{});
   messages.push({text:r.status==='paid'?'Payment recorded. Your order is ready for support.':'Order cancelled.'});
 }else if(action==='ticket'){
   ticket=true;messages.push({text:'What issue should I add to the ticket?'});
 }else if(action==='stop'&&ticket){
   ticket=false; messages.push({text:'Ticket cancelled.'});$('message').value='';
 }else if(action==='lookup') await ask('lookup','Check order #'+selected);
 else if(action==='refund') await ask('refund','Refund order '+selected+'.');
 else if(action==='yes'||action==='stop') await ask('reply',action==='yes'?'yes':'cancel');
 else if(action==='send') await ask(ticket?'ticket':waiting?'reply':'refund',$('message').value);
 else if(action.startsWith('approve-')||action.startsWith('reject-')){
   const decision=action.split('-')[0];
   const r=await api('review',{decision,key:action.slice(decision.length+1)});
   notify('Review complete · '+r.status);
   if(selected) messages=[];
 }
}
async function act(action){
 if(busy||!state) return;
 busy=true;
 document.querySelectorAll('button[data-do]').forEach(el=>el.disabled=true);
 try{await perform(action);}
 catch(e){notify(e.message);}
 finally{
   try{state=await api('state');}catch(e){notify(e.message);}
   busy=false;
   document.querySelectorAll('button[data-do]').forEach(el=>el.disabled=false);
   render();
   if(page==='sim'&&(ticket||waiting)) $('message').focus();
 }
}
document.addEventListener('click',e=>{
 const button=e.target.closest('button[data-do]');
 if(button) act(button.dataset.do);
});
$('chat').onsubmit=e=>{e.preventDefault();act('send');};
$('current').onchange=()=>act($('current').value?'order-'+$('current').value:'new');
refresh().catch(e=>notify(e.message));


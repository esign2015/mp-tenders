(()=>{
const trigger=document.getElementById('cancelled30');
const dialog=document.createElement('dialog');
dialog.id='cancelledPanel';
dialog.innerHTML=`<style>
#cancelledPanel{padding:18px;border:0;border-radius:14px;color:#183450;width:min(970px,95vw);max-height:87vh;font:15px/1.5 system-ui}
#cancelledPanel::backdrop{background:#091b38a8}
#cancelledPanel header{position:static;height:auto;display:flex;align-items:center;justify-content:space-between;background:white;color:#173755;padding:0 0 10px;box-shadow:none}
#cancelledPanel button,#cancelledPanel input{padding:9px;border:1px solid #b7c8d6;background:white;color:#173755;border-radius:7px;cursor:pointer}
#cancelledPanel input{width:100%;cursor:text;margin:10px 0}
#cancelledPanel article{display:grid;grid-template-columns:125px 210px 1fr;gap:10px;padding:12px 6px;border-bottom:1px solid #dce6ef;overflow-wrap:anywhere}
#cancelledPanel article b{color:#a33520}#cancelledPanel small{display:block;color:#49617c}
#cancelledPanel details{padding-top:14px}#cancelledPanel summary{cursor:pointer}
@media(max-width:680px){#cancelledPanel article{grid-template-columns:1fr;gap:4px}}
</style><header><strong>रद्द टेंडर · पिछले 30 दिन</strong><button type="button">बंद करें ×</button></header><small></small>
<input type="search" placeholder="Tender ID, शीर्षक, विभाग या रेफरेंस खोजें" aria-label="रद्द टेंडर खोजें">
<div role="status"></div><section></section><details><summary></summary><section></section></details>`;
document.body.append(dialog);
const el=s=>dialog.querySelector(s),query=el('input'),status=el('[role=status]');
el('button').onclick=()=>dialog.close();
const ist=ms=>new Date(ms+19800000).toISOString().slice(0,10);
const format=d=>d.split('-').reverse().join('/');
let rows=[],warning='';
function render(){
 const now=Date.now(),from=ist(now-29*86400000),to=ist(now);
 el('small').textContent=format(from)+' से '+format(to)+' तक · रद्द होने की तारीख के अनुसार (IST)';
 const term=query.value.trim().toLowerCase();
 const filtered=rows.filter(r=>[r.id,r.title,r.org,r.ref].join(' ').toLowerCase().includes(term));
 const known=filtered.filter(r=>r.date>=from&&r.date<=to).sort((a,b)=>b.date.localeCompare(a.date));
 const unknown=filtered.filter(r=>!r.date);
 status.textContent=warning+(known.length?known.length+' रद्द टेंडर':'इस अवधि के लिए रद्द होने की तारीख वाला कोई रिकॉर्ड नहीं मिला।');
 const sections=dialog.querySelectorAll('section');
 for(const [index,list] of [known,unknown].entries()){
  const box=sections[index];box.replaceChildren();
  for(const item of list){
   const card=document.createElement('article');
   for(const [tag,val] of [['b',item.date?format(item.date):'तारीख बाकी'],['strong',item.id],['div',item.title||'—']]){
    const n=document.createElement(tag);n.textContent=val;card.append(n);
   }
   const extra=document.createElement('small');extra.textContent=[item.org,item.ref].filter(Boolean).join(' · ');
   card.lastChild.append(extra);box.append(card);
  }
 }
 el('details').hidden=!unknown.length;el('summary').textContent='रद्द होने की तारीख की पुष्टि बाकी ('+unknown.length+')';
}
query.oninput=render;
trigger.onclick=async()=>{
 query.value='';rows=[];warning='';render();status.textContent='रद्द टेंडर लोड हो रहे हैं…';
 if(!dialog.open)dialog.showModal();
 const map=new Map();
 for(const r of allTenders){
  if(String(r.Status).toLowerCase()!=='cancelled')continue;
  const id=r['Tender ID'];map.set(id,{id,title:r.Title,org:r.Organisation,ref:r['Reference Number'],date:r['Cancellation Date']||''});
 }
 try{
  const data=JSON.parse(await loadRuntimeText('data/collector_import.json'));
  for(const item of data.cancelled||[])map.set(item.id,item);
 }catch{warning='इतिहास नहीं मिला। सिर्फ़ मौजूदा डेटा दिख रहा है। ';}
 rows=[...map.values()];render();
};
})();

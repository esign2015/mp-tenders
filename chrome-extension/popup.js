const el = id => document.getElementById(id);
const day = () => new Date(Date.now()+19800000).toISOString().slice(0,10);
async function command(action) {
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  const reply = await chrome.tabs.sendMessage(tab.id,{action,mode:el("mode").value,listOnly:el("listOnly").checked});
  el("status").textContent = reply;
}
for (const action of ["start","pause"]) el(action).onclick = () => command(action).catch(() => {
  el("status").textContent = "MP Tenders का पेज खोलें। Extension अपडेट के बाद पेज reload करें।";
});
const statusKey = "status/"+day();
chrome.storage.local.get(statusKey).then(s => el("status").textContent=s[statusKey] || "आज का संग्रह शुरू करें।");
chrome.storage.onChanged.addListener(s => {if(s[statusKey]) el("status").textContent=s[statusKey].newValue;});
el("calendar").onclick=()=>command("calendar").catch(()=>{el("status").textContent="MP Tenders होमपेज खोलें और Reload करें।";});
el("export").onclick=async()=>{
  try {
    const state=await chrome.storage.local.get(null), sheets={};
    for(const [mode,name] of Object.entries({active:"Active Tenders",corri:"Corrigendum",org:"Organisation Counts",cancelled:"Cancelled",retender:"Retender"})){
      sheets[name]=Object.entries(state).filter(([k])=>k.startsWith(day()+"/"+mode+"/")).map(([,v])=>v);
    }
    if(!Object.values(sheets).some(rows=>rows.length)) throw Error("आज कोई रिकॉर्ड नहीं जुड़ा है।");
    sheets["Closing Calendar"]=Object.entries(state).filter(([k])=>k.startsWith(day()+"/calendar/")).map(([,v])=>v);
    sheets["Page Checks"]=Object.entries(state).filter(([k])=>k.startsWith(day()+"/end/")).map(([,v])=>v);
    const url=URL.createObjectURL(new Blob([workbook(sheets)],{type:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}));
    await chrome.downloads.download({url,filename:"MP_Tenders_"+day()+".xlsx",saveAs:true});
  } catch(e){el("status").textContent=e.message;}
};

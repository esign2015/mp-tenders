// Each checkpoint belongs to one portal tab and one Indian calendar day.
(() => {
  const day=()=>new Date(Date.now()+19800000).toISOString().slice(0,10);
  const runKey="sar.collector.run", store=chrome.storage.local;
  const read=()=>JSON.parse(sessionStorage.getItem(runKey)||"null");
  const save=run=>{sessionStorage.setItem(runKey,JSON.stringify(run));store.set({["checkpoint/"+day()]:{mode:run.mode,listOnly:run.listOnly,pending:run.pending||"",page:run.page||0,seen:run.seen||0,running:run.running,updatedAt:new Date().toISOString()}});};
  const clean=v=>(v||"").replace(/\s+/g," ").trim();
  const visible=e=>e?.getClientRects().length>0;
  const tid=/\b20\d{2}_[A-Z0-9]+_\d+_\d+\b/i;
  const status=msg=>store.set({["status/"+day()]:msg});
  const key=(run,type,id)=>[run.date,type,id].join("/");
  const fieldAliases={
    "Tender ID":["tender id"],"Title":["tender title"],"Reference Number":["tender reference number"],
    "Organisation Chain":["organisation chain"],"Tender Fee":["tender fee in"],
    "Processing Fee":["processing fee in"],"EMD Fee":["emd amount in","emd amount"],
    "PAC Amount":["tender value in","tender value"],"Pincode":["pincode"],
    "Location":["location"],"Work Description":["work description"],
    "Closing Date":["bid submission end date"],"Opening Date":["bid opening date"],
    "Published Date":["published date"],"Product Category":["product category"],
    "Contract Type":["contract type"],"Bid Validity":["bid validity"],
    "Tender Category":["tender category"],"Tender Type":["tender type"],
    "Form of Contract":["form of contract"],"No. of Covers":["no of covers"],
    "Payment Mode":["payment mode"],"Tender Fee Exemption":["tender fee exemption allowed"],
    "EMD Exemption":["emd exemption allowed"],"EMD Fee Type":["emd fee type"],
    "EMD Percentage":["emd percentage"],"Period of Work":["period of work"],
    "Tender Inviting Authority":["name"],"Tender Inviting Authority Address":["address"]
  };
  const normalizeLabel=s=>clean(s).toLowerCase().replace(/₹|\\(.*?\\)|[.:*]/g," ").replace(/\\s+/g," ").trim();
  function detail(){
    const pairs={},sections={},documents=[],covers=[],banks=[];
    let section="Tender Details";
    for(const node of document.querySelectorAll("h2,h3,h4,h5,.accordion-header,.card-header,.panel-heading,table")){
      if(!visible(node))continue;
      if(node.tagName!=="TABLE"){
        const heading=clean(node.innerText).slice(0,100);
        if(/^(Tender Details|Basic Details|Payment Instruments|Covers Information|Tender Fee Details|EMD Fee Details|Work Item Details|Critical Dates|Tender Documents|Tender Inviting Authority)/i.test(heading))section=heading;
        continue;
      }
      const rows=[...node.querySelectorAll("tr")];
      const header=clean(rows[0]?.innerText||"").toLowerCase();
      const docTable=/document name|document type|document size/.test(header);
      const coverTable=/cover no|cover type/.test(header);
      const bankTable=/bank name/.test(header);
      for(const tr of rows){
        const cells=[...tr.children].filter(e=>/^(TD|TH)$/.test(e.tagName));
        const values=cells.map(c=>clean(c.innerText));
        if(docTable && tr!==rows[0] && values.length>=3){
          documents.push({"Section":section,"Document Type":values.length>=5?values[1]:"","Document Name":values.length>=5?values[2]:values[1],
            "Description":values.at(-2),"Document Size KB":values.at(-1)});continue;
        }
        if(coverTable && tr!==rows[0] && values.length>=3){
          covers.push({"Cover No":values[0],"Cover Type":values[1],"Description":values[2],"Document Type":values[3]||""});continue;
        }
        if(bankTable && tr!==rows[0] && values.length>=2){banks.push(values[1]);continue;}
        for(let i=0;i+1<values.length;i+=2){
          const label=normalizeLabel(values[i]);
          if(!label||!values[i+1])continue;
          if(label.length>90)continue;
          pairs[label]=values[i+1];
          (sections[section]??={})[label]=values[i+1];
        }
      }
    }
    // Tender ID and organisation are displayed as ordinary divs, not table cells.
    for(const label of ["Tender ID","Tender Reference Number","Tender Title","Organisation Chain"]){
      const candidates=[...document.querySelectorAll("div,span,p,strong,label")].filter(e=>
        visible(e)&&e.children.length<3&&normalizeLabel(e.innerText)===normalizeLabel(label));
      for(const e of candidates){
        const next=e.nextElementSibling;
        if(next && clean(next.innerText)){pairs[normalizeLabel(label)]=clean(next.innerText);break;}
        const parent=e.parentElement,txt=clean(parent?.innerText);
        if(txt && txt.length<600 && txt.toLowerCase().startsWith(label.toLowerCase())){
          pairs[normalizeLabel(label)]=clean(txt.slice(label.length).replace(/^\\s*:/,""));break;
        }
      }
    }
    const output={};
    for(const [field,aliases] of Object.entries(fieldAliases)){
      const match=Object.keys(pairs).find(k=>aliases.some(alias=>k===alias||k.startsWith(alias+" ")));
      if(match)output[field]=pairs[match];
    }
    // Preserve all labels even when the portal introduces new fields.
    output["All Detail Fields"]=JSON.stringify(pairs);
    output["Detail Sections"]=JSON.stringify(sections);
    output["Tender Documents"]=JSON.stringify(documents);
    output["Cover Information"]=JSON.stringify(covers);
    output["Online Bankers"]=banks.join(" | ");
    const amount=v=>{const n=String(v||"").replace(/[,₹\\s]/g,"");return /^\\d+(?:\\.\\d+)?$/.test(n)?Number(n):null;};
    const fee=amount(output["Tender Fee"]),processing=amount(output["Processing Fee"]);
    if(fee!==null&&processing!==null)output["Total Fee"]=String(fee+processing);
    return output;
  }
  function listing(mode){
    for(const table of document.querySelectorAll("table")){
      if(!visible(table)) continue;
      const rows=[...table.rows], header=rows.find(tr=>/tender count/i.test(tr.innerText)&&mode==="org" ||
        mode!=="org" && /tender id/i.test(tr.innerText)&&/organisation chain/i.test(tr.innerText));
      if(!header)continue;
      const labels=[...header.cells].map(c=>clean(c.innerText).toLowerCase());
      if(mode==="corri" && !/corrigendum/i.test(document.body.innerText.slice(0,3500)))continue;
      const results=[];
      for(const tr of rows.slice(rows.indexOf(header)+1)){
        const c=[...tr.cells].map(e=>clean(e.innerText));
        const col=re=>c[labels.findIndex(h=>re.test(h))]||"";
        if(mode==="org"){
          const name=col(/organi[sz]ation/)||c[1], count=col(/tender count/).replaceAll(",","");
          if(name && /^\d+$/.test(count))results.push({id:name,row:{"Portal Serial":c[0],"Organisation Name":name,"Tender Count":count}});
          continue;
        }
        const combined=col(/tender id/),id=combined.match(tid)?.[0];
        if(!id)continue;
        const parts=[...combined.matchAll(/\[([^\]]+)\]/g)].map(m=>m[1]);
        const row={"Portal Serial":c[0],"Tender ID":id,"Title":parts[0]||col(/^title$/),"Reference Number":parts[1]||col(/reference/),
          "Organisation Chain":col(/organisation chain/),"Published Date":col(/published/),
          "Closing Date":col(/closing/),"Opening Date":col(/opening/)};
        if(mode==="corri")row.Corrigendum=col(/corrigendum/)||"Yes";
        if(mode==="cancelled"||mode==="retender"){
          row["Tender Status"]=mode==="cancelled"?"Cancelled":"Retender";
          row["Status First Observed"]=new Date().toISOString();
          row["Status Date Verified"]="No";
        }
        const controls=[...tr.querySelectorAll("a,button,[role=button],img[title],i[title]")].filter(visible);
        const view=controls.find(e=>/view/i.test([e.innerText,e.title,e.ariaLabel].join(" ")))||
          (mode==="active"?tr.cells[tr.cells.length-1]?.querySelector("a,button,[role=button]"):null);
        results.push({id,row,view});
      }
      if(results.length)return results;
    }
    return [];
  }
  const controlText=e=>[e.innerText,e.title,e.ariaLabel,e.className].join(" ");
  let busy=false;
  async function tick(){
    const run=read();
    if(!run?.running || busy)return;
    busy=true;
    const pause=async msg=>{run.running=false;save(run);await status(msg);};
    try{
      if(run.date!==day())return await pause("नई तारीख के लिए संग्रह फिर शुरू करें।");
      if([...document.querySelectorAll('[role=dialog],.modal.show')].some(e=>visible(e)&&/captcha/i.test(e.innerText+" "+e.innerHTML.slice(0,4000))))
        return await pause("CAPTCHA भरें और जारी रखें। पिछला पेज सहेजा गया है।");
      if(run.pending && /TenderInfoDetails/i.test(location.href)){
        const expand=[...document.querySelectorAll("button,a")].find(e=>visible(e)&&/expand all/i.test(e.innerText));
        if(expand && !run.expanded){run.expanded=true;save(run);expand.click();return;}
        const row=detail();
        if(row["Tender ID"]===run.pending && (row.Location || row["EMD Fee"] || row["Work Description"])){
          const k=key(run,"active",run.pending),old=(await store.get(k))[k]||{};
          await store.set({[k]:{...old,...row,"Detail Read":"Yes"}});
          run.pending="";run.wait="";save(run);history.back();return;
        }
      } else {
        const rows=listing(run.mode);
        if(rows.length){
          const signature=JSON.stringify(rows.map(r=>r.id));
          if(!run.pending && signature!==run.wait){
            const keys=rows.map(r=>key(run,run.mode,r.id)),old=await store.get(keys),updates={};
            rows.forEach(({row},i)=>{updates[keys[i]]={...old[keys[i]],...Object.fromEntries(Object.entries(row).filter(([,v])=>v)),"Collected At":new Date().toISOString()};});
            await store.set(updates);
            if(!read()?.running)return;
            const i=run.mode==="active" && !run.listOnly?keys.findIndex(k=>!updates[k]["Detail Read"]):-1;
            if(i>=0){
              if(!rows[i].view)return await pause("इस पेज पर View नहीं मिला। सूची सहेजी गई है।");
              run.pending=rows[i].id;run.expanded=false;run.since=Date.now();save(run);
              await status("Tender detail • "+run.pending);rows[i].view.click();return;
            }
            const next=[...document.querySelectorAll("button,a,[role=button],li.pagination-next,.mat-mdc-paginator-navigation-next,.mat-paginator-navigation-next")].find(e=>visible(e)&&/\bnext\b|paginator-next|navigate_next|chevron_right/i.test(controlText(e)+" "+(e.getAttribute("aria-label")||""))&&!/next month/i.test(controlText(e)));
            if(!next || next.matches(":disabled,[aria-disabled=true],.disabled") || next.closest(".disabled,[aria-disabled=true]")){
              const lastSerial=Number(rows[rows.length-1].row["Portal Serial"]);
              const pageText=clean(document.body.innerText);
              const total=pageText.match(/[\d,]+\s*(?:[-–]|to)\s*[\d,]+\s*(?:of|\/)\s*([\d,]+)/i);
              if(lastSerial>0 && (next || Number(total?.[1]?.replaceAll(",",""))===lastSerial))
                await store.set({[key(run,"end",run.mode)]:{"Source":run.mode,"Last Serial":lastSerial}});
              return await pause("इस सूची के उपलब्ध पेज सहेजे गए। Organisation Count से मिलान करें।");
            }
            run.wait=signature;run.page=(run.page||0)+1;run.seen=(run.seen||0)+rows.length;run.since=Date.now();save(run);await status("पेज "+run.page+" सहेजा • "+run.seen+" रिकॉर्ड पढ़े • अगला पेज खुल रहा है");next.click();return;
          }
        }
      }
      if(Date.now()-run.since>15000)await pause("पेज आगे नहीं बढ़ा। CAPTCHA या सही सूची जाँचकर जारी रखें।");
    } catch(e){await pause("संग्रह रुका • "+e.message);} finally{busy=false;}
  }
  // Calendar is a second, independent closing-date count source.
  // Read only the visible month; the user can switch months with the portal arrows.
  function collectCalendar(){
    const panels=[...document.querySelectorAll("section,article,.card,.panel,div")].filter(e=>
      visible(e) && /Tenders Closing/i.test((e.innerText||"").slice(0,100)) &&
      e.querySelectorAll("button,[role=button],td").length>=20);
    panels.sort((a,b)=>a.innerText.length-b.innerText.length);
    const panel=panels[0];
    if(!panel)return {error:"Tenders Closing Calendar नहीं मिला। Home page खोलें।"};
    const monthNames=["january","february","march","april","may","june","july","august","september","october","november","december"];
    const monthMatch=panel.innerText.match(/(January|February|March|April|May|June|July|August|September|October|November|December)\\s+(20\\d{2})/i);
    if(!monthMatch)return {error:"Calendar का महीना/वर्ष नहीं मिला।"};
    const month=monthNames.indexOf(monthMatch[1].toLowerCase())+1,year=Number(monthMatch[2]);
    const candidates=[...panel.querySelectorAll("td,button,[role=gridcell],.calendar-day,.day")].filter(visible);
    const records=new Map();
    for(const cell of candidates){
      const value=clean(cell.innerText);
      // A day cell may contain two numbers: day-of-month and badge count.
      const parts=value.match(/^([1-9]|[12]\\d|3[01])\\s+(\\d{1,6})$/);
      if(!parts)continue;
      const d=Number(parts[1]),count=Number(parts[2]);
      if(new Date(year,month-1,d).getMonth()!==month-1)continue;
      const date=[year,String(month).padStart(2,"0"),String(d).padStart(2,"0")].join("-");
      records.set(date,{"Closing Date":date,"Calendar Count":String(count),"Calendar Month":monthMatch[0],
        "Source":"home-calendar","Collected At":new Date().toISOString()});
    }
    return {month:monthMatch[0],rows:[...records.values()]};
  }
  chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
    if(msg.action==="calendar"){
      const result=collectCalendar();
      if(result.error){reply(result.error);return;}
      const updates={};
      for(const row of result.rows)updates[day()+"/calendar/"+row["Closing Date"]]=row;
      store.set(updates).then(()=>reply(result.rows.length+
        " तारीखों के Calendar Counts सुरक्षित हुए ("+result.month+"). जिन तारीखों पर Count नहीं है वे 0 मानी नहीं जाएँगी।"));
      return true;
    }
    if(msg.action==="pause"){const run=read();if(run){run.running=false;save(run);}status("संग्रह रोका गया। Start से आगे जारी कर सकते हैं।");reply("संग्रह रोका गया; डेटा सुरक्षित है।");return;}
    if(msg.action!=="start")return;
    if(msg.mode==="corri"){
      if(!/ActiveCorrigendums/i.test(location.href)){reply("Active Corrigendum पेज खोलें।");return;}
      const table=[...document.querySelectorAll("table")].find(e=>visible(e)&&/corrigendum/i.test(e.innerText.slice(0,400)));
      if(table && /No Record Found/i.test(table.innerText) && !table.querySelector("tbody tr td a,tbody tr td button")){
        reply("अभी No Record Found है। CAPTCHA भरकर Search करें, फिर Start दबाएँ।");return;
      }
    }
    const previous=read();
    if(!["active","corri","org","cancelled","retender"].includes(msg.mode)){reply("सूची चुनें।");return;}
    if(["cancelled","retender"].includes(msg.mode)){
      if(!/CancelledTenderLists/i.test(location.href)){reply("Cancelled/Retender पेज खोलें।");return;}
      const desired=msg.mode==="cancelled"?"cancelled":"retender";
      const dropdown=[...document.querySelectorAll("select,input,[role=combobox]")].find(e=>visible(e)&&
        (/tender status/i.test(clean(e.closest("div")?.innerText).slice(0,120))||
         /cancelled|retender/i.test(e.value||"")));
      if(dropdown && !clean(dropdown.value).toLowerCase().includes(desired)){
        reply("पहले Tender Status में "+desired+" चुनकर CAPTCHA भरें और Search करें।");return;
      }
    }
    const pending=/TenderInfoDetails/i.test(location.href)&&previous?.mode===msg.mode?previous.pending:"";
    save({mode:msg.mode,listOnly:msg.listOnly,date:day(),running:true,pending,wait:"",page:previous?.mode===msg.mode?previous.page||0:0,seen:previous?.mode===msg.mode?previous.seen||0:0,since:Date.now()});
    reply("संग्रह जारी है।");tick();
  });
  setInterval(tick,650);
})();

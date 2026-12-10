// Store portal values as inline strings, including numbers with leading zeroes.
function workbook(sheets) {
  const main="http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const rel="http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const pkg="http://schemas.openxmlformats.org/package/2006/relationships";
  const xml=s=>String(s??"").replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g,"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
  const files={}, put=(name,s)=>files[name]=fflate.strToU8(s);
  const sheetTags=[],relations=[],types=[];
  Object.entries(sheets).forEach(([name,rows],index)=>{
    const n=index+1,path="worksheets/sheet"+n+".xml",keys=[...new Set(rows.flatMap(Object.keys))];
    const row=(values)=>"<row>"+values.map(v=>'<c t="inlineStr"><is><t xml:space="preserve">'+xml(v)+'</t></is></c>').join("")+"</row>";
    put("xl/"+path,'<worksheet xmlns="'+main+'"><sheetData>'+[row(keys),...rows.map(r=>row(keys.map(k=>r[k])))].join("")+"</sheetData></worksheet>");
    sheetTags.push('<sheet name="'+xml(name)+'" sheetId="'+n+'" r:id="r'+n+'"/>');
    relations.push('<Relationship Id="r'+n+'" Type="'+rel+'/worksheet" Target="'+path+'"/>');
    types.push('<Override PartName="/xl/'+path+'" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>');
  });
  put("xl/workbook.xml",'<workbook xmlns="'+main+'" xmlns:r="'+rel+'"><sheets>'+sheetTags.join("")+'</sheets></workbook>');
  put("xl/_rels/workbook.xml.rels",'<Relationships xmlns="'+pkg+'">'+relations.join("")+'</Relationships>');
  put("_rels/.rels",'<Relationships xmlns="'+pkg+'"><Relationship Id="r1" Type="'+rel+'/officeDocument" Target="xl/workbook.xml"/></Relationships>');
  put("[Content_Types].xml",'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'+types.join("")+'</Types>');
  return fflate.zipSync(files,{level:1});
}

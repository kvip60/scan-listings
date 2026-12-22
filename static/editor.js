const productKeys=["Manufacturer","Model","CPU","Generation","RAM","StorageSize","StorageType","GPU","OS"];
function tidy(s){return s.trim().replace(/\b(\d+)\s*GB\b/gi,"$1GB").replace(/\b(\d+)\s*TB\b/gi,"$1TB").replace(/\b(?:w11|win\s*11|windows\s*11)\s*(pro)?\b/gi,(_,p)=>"Windows 11"+(p?" Pro":"")).replace(/\bwi[ -]?fi\b/gi,"Wi-Fi").replace(/\btouch\s*screen\b/gi,"Touchscreen")}
function initEditor(el){
  const prefix=el.dataset.prefix;
  const get=k=>el.querySelector('[data-key="'+k+'"]');
  const manual=el.querySelector("[data-manual]"), desc=get("description");
  const original=el.querySelector(".original-description");
  const extras=[...el.querySelectorAll("[data-extra]")];
  function update(){
    let f={};productKeys.forEach(k=>f[k]=tidy(get(k).value));
    let ram=f.RAM.replace(/\s*G(?:B)?$/i,"GB");if(/^\d+$/.test(ram))ram+="GB";
    let size=f.StorageSize;if(/^\d+$/.test(size))size+="GB";
    let gen=f.Generation,m=gen.match(/^(\d+)(?:st|nd|rd|th)?(?:\s*gen)?$/i);
    if(m){let n=Number(m[1]),s=n%100>=10&&n%100<=20?"th":({1:"st",2:"nd",3:"rd"}[n%10]||"th");gen=n+s+" gen"}
    let manufacturer=({dell:"Dell",hp:"HP",lenovo:"Lenovo",acer:"Acer",asus:"Asus",apple:"Apple",msi:"MSI"})[f.Manufacturer.toLowerCase()]||f.Manufacturer;
    let extra=extras.filter(x=>x.checked).map(x=>x.dataset.extra).concat(get("ExtraOther").value.split(",").map(x=>tidy(x)).filter(Boolean)).join(", ");
    get("Extras").value=extra;
    let text=[ [manufacturer,f.Model].filter(Boolean).join(" "),[f.CPU,gen].filter(Boolean).join(" "),ram,[size,f.StorageType.toUpperCase()].filter(Boolean).join(" "),f.GPU,f.OS,extra].filter(Boolean).join(" / ");
    desc.readOnly=!manual.checked;
    if(!manual.checked)desc.value=tidy(text);
  }
  const gpu=el.querySelector("[data-gpu]"),gpuField=get("GPU");
  gpu.addEventListener("change",()=>{if(!gpu.checked)gpuField.value="";else gpuField.focus();update()});
  gpuField.addEventListener("input",()=>gpu.checked=!!gpuField.value.trim());
  manual.addEventListener("change",update);
  el.addEventListener("input",e=>{if(e.target!==desc&&e.target!==get("scan"))update()});
  let timer,request=0,last=get("scan").value;
  async function infer(){
    let scan=get("scan").value.trim();if(!scan||scan===last)return;last=scan;let id=++request;
    try{
      let r=await fetch("/api/infer?scan="+encodeURIComponent(scan));if(!r.ok)return;let data=await r.json();
      if(id!==request||get("scan").value.trim()!==scan)return;
      productKeys.forEach(k=>get(k).value=data.fields[k]||"");
      let ex=data.fields.Extras||"";extras.forEach(x=>x.checked=ex.toLowerCase().includes(x.dataset.extra.toLowerCase()));
      get("ExtraOther").value=ex.split(",").map(x=>x.trim()).filter(x=>x&&!["touchscreen","wi-fi"].includes(x.toLowerCase())).join(", ");
      if(data.price)get("price").value=data.price;
      manual.checked=!!data.description;if(data.description)desc.value=data.description;
      update();
    }catch(e){}
  }
  get("scan").addEventListener("input",()=>{clearTimeout(timer);request++;timer=setTimeout(infer,500)});
  get("scan").addEventListener("change",()=>{clearTimeout(timer);infer()});
  if(original){desc.readOnly=!manual.checked;update()}else update();
  el.closest("form").addEventListener("submit",update);
}
document.addEventListener("DOMContentLoaded",()=>{
  document.querySelectorAll(".product-editor").forEach(initEditor);
  const boxes=[...document.querySelectorAll('textarea[name^="scans_"]')];
  if(boxes.length){
    try{
      let saved=JSON.parse(localStorage.getItem("scan-weekly-unsaved")||"null");
      if(saved)boxes.forEach(b=>{if(Object.hasOwn(saved,b.name))b.value=saved[b.name]});
    }catch(e){}
    function preserve(){try{localStorage.setItem("scan-weekly-unsaved",JSON.stringify(Object.fromEntries(boxes.map(b=>[b.name,b.value]))))}catch(e){}}
    boxes.forEach(b=>b.addEventListener("input",preserve));
    boxes[0].form.addEventListener("submit",()=>{preserve();try{sessionStorage.setItem("scan-save-pending","1")}catch(e){}});
  }
  if(new URLSearchParams(location.search).get("tab")==="overview"){
    try{if(sessionStorage.getItem("scan-save-pending")){localStorage.removeItem("scan-weekly-unsaved");sessionStorage.removeItem("scan-save-pending")}}catch(e){}
  }
});

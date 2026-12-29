let scannerReader=null, scannerActive=false, scannerPaused=false, scanTarget=null, installPrompt=null;
let cameraStream=null, scanTimer=null, cameraGeneration=0, nativeDetector=null, cameraDevices=[], cameraIndex=-1;
window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();installPrompt=e;let b=document.getElementById("install-app");if(b)b.hidden=false});
async function installApp(){if(installPrompt){await installPrompt.prompt();installPrompt=null;let b=document.getElementById("install-app");if(b)b.hidden=true}}
function stopScanner(){
  scannerActive=false;cameraGeneration++;clearTimeout(scanTimer);
  if(cameraStream){cameraStream.getTracks().forEach(t=>t.stop());cameraStream=null}
  let v=document.getElementById("scan-video");if(v)v.srcObject=null;
  scannerReader=null;nativeDetector=null;
}
function closeScanner(){stopScanner();document.getElementById("camera-dialog").close()}
async function loadDecoder(){
  if(window.ZXing)return;
  await new Promise((resolve,reject)=>{let s=document.createElement("script");s.src="/static/zxing.min.js";s.onload=resolve;s.onerror=()=>reject(Error("Decoder could not be loaded."));document.head.appendChild(s)});
}
function acceptCode(code){
  if(!code||scannerPaused)return;
  code=code.trim();if(!code)return;
  scannerPaused=true;
  let box=document.getElementById(scanTarget), lines=box.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
  let status=document.getElementById("scan-status");
  if(!lines.includes(code)){
    lines.push(code);box.value=lines.join("\n");box.dispatchEvent(new Event("input",{bubbles:true}));status.textContent="Added: "+code;
    if(navigator.vibrate)navigator.vibrate(80);
  }else status.textContent="Already scanned: "+code;
  document.getElementById("scan-next").hidden=false;
}
async function setupControls(track){
  let caps=track.getCapabilities?track.getCapabilities():{}, settings=track.getSettings?track.getSettings():{};
  let torch=document.getElementById("scan-torch"), zoom=document.getElementById("scan-zoom");
  torch.hidden=!caps.torch;torch.textContent="Torch off";torch.dataset.on="false";
  torch.onclick=async()=>{try{let on=torch.dataset.on!=="true";await track.applyConstraints({advanced:[{torch:on}]});torch.dataset.on=String(on);torch.textContent=on?"Torch on":"Torch off"}catch(e){torch.textContent="Torch unavailable"}};
  zoom.hidden=!caps.zoom;
  if(caps.zoom){zoom.min=caps.zoom.min;zoom.max=caps.zoom.max;zoom.step=caps.zoom.step||0.1;zoom.value=settings.zoom||caps.zoom.min;zoom.oninput=()=>track.applyConstraints({advanced:[{zoom:Number(zoom.value)}]}).catch(()=>{})}
  if(caps.focusMode&&caps.focusMode.includes("continuous")){
    try{await track.applyConstraints({advanced:[{focusMode:"continuous"}]})}catch(e){}
  }
}
async function startCamera(deviceId){
  stopScanner();
  let generation=cameraGeneration, status=document.getElementById("scan-status"), video=document.getElementById("scan-video");
  scannerPaused=false;status.textContent="Starting camera…";
  document.getElementById("scan-next").hidden=true;
  try{
    await loadDecoder();
    if(generation!==cameraGeneration)return;
    let preferred={width:{ideal:1920},height:{ideal:1080},frameRate:{ideal:30}};
    if(deviceId)preferred.deviceId={exact:deviceId};else preferred.facingMode={ideal:"environment"};
    let stream;
    try{stream=await navigator.mediaDevices.getUserMedia({video:preferred,audio:false})}
    catch(e){if(deviceId||e.name==="NotAllowedError")throw e;stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:"environment"},audio:false})}
    if(generation!==cameraGeneration){stream.getTracks().forEach(t=>t.stop());return}
    cameraStream=stream;video.srcObject=stream;await video.play();
    if(generation!==cameraGeneration)return;
    scannerReader=new ZXing.BrowserMultiFormatReader();
    scannerActive=true;
    try{
      cameraDevices=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==="videoinput");
      cameraIndex=cameraDevices.findIndex(d=>d.deviceId===stream.getVideoTracks()[0].getSettings().deviceId);
    }catch(e){}
    document.getElementById("scan-switch").hidden=cameraDevices.length<2;
    await setupControls(stream.getVideoTracks()[0]);
    if("BarcodeDetector" in window){
      try{let formats=await BarcodeDetector.getSupportedFormats();if(formats.includes("qr_code"))nativeDetector=new BarcodeDetector({formats})}catch(e){}
    }
    if(generation!==cameraGeneration)return;
    status.textContent="Hold the code steady in the frame. Move closer until it is sharp.";
    const canvas=document.createElement("canvas"), ctx=canvas.getContext("2d",{willReadFrequently:true});
    let frame=0;
    async function tick(){
      if(!scannerActive||generation!==cameraGeneration)return;
      if(!scannerPaused&&video.readyState>=2&&video.videoWidth){
        let found=false;
        if(nativeDetector){
          try{let results=await nativeDetector.detect(video);if(results.length){acceptCode(results[0].rawValue);found=true}}catch(e){nativeDetector=null}
        }
        if(!found&&scannerActive&&generation===cameraGeneration){
          try{
            // Alternate the full frame with a centered crop for small QR codes.
            let fraction=(frame++%2===0)?1:0.65;
            let w=Math.round(video.videoWidth*fraction), h=Math.round(video.videoHeight*fraction);
            let scale=Math.min(1,1600/w);
            canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
            ctx.drawImage(video,(video.videoWidth-w)/2,(video.videoHeight-h)/2,w,h,0,0,canvas.width,canvas.height);
            let result=scannerReader.decode(canvas);if(result)acceptCode(result.getText());
          }catch(e){}
        }
      }
      if(scannerActive&&generation===cameraGeneration)scanTimer=setTimeout(tick,180);
    }
    tick();
  }catch(e){if(generation===cameraGeneration){stopScanner();status.textContent="Camera unavailable. Check camera permission or try another browser. "+(e.message||"")}}
}
async function openScanner(target){
  if(!window.isSecureContext||!navigator.mediaDevices){alert("Camera scanning requires HTTPS. Open https://listings.wcpnetwork.org.");return}
  scanTarget=target;document.getElementById("camera-dialog").showModal();
  await startCamera();
}
async function scanPhoto(file){
  if(!file)return;
  let status=document.getElementById("scan-status");
  try{
    await loadDecoder();
    let bitmap=await createImageBitmap(file), canvas=document.createElement("canvas"), scale=Math.min(1,2200/Math.max(bitmap.width,bitmap.height));
    canvas.width=Math.round(bitmap.width*scale);canvas.height=Math.round(bitmap.height*scale);
    canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();
    let result=new ZXing.BrowserMultiFormatReader().decode(canvas);acceptCode(result.getText());
  }catch(e){status.textContent="No code found in the photo. Try a sharper, well-lit image."}
}
function initMobile(){
  if("serviceWorker" in navigator&&window.isSecureContext)navigator.serviceWorker.register("/sw.js").then(r=>r.update()).catch(()=>{});
  let actions=document.querySelector(".header-actions");
  if(actions){
    let b=document.createElement("button");b.id="install-app";b.className="header-install";
    b.type="button";b.hidden=!installPrompt;b.textContent="Install App";b.onclick=installApp;
    let themeButton=document.getElementById("theme-toggle");
    if(themeButton)actions.insertBefore(b,themeButton);else actions.appendChild(b);
  }
  let dialog=document.createElement("dialog");dialog.id="camera-dialog";
  dialog.innerHTML='<h2>Scan a code</h2><div class="camera-frame"><video id="scan-video" autoplay muted playsinline></video><div class="scan-guide"></div></div><p id="scan-status" aria-live="polite"></p><div class="camera-controls"><button id="scan-torch" hidden>Torch off</button><button id="scan-switch" hidden>Switch camera</button><input id="scan-zoom" aria-label="Camera zoom" type="range" hidden><label class="photo-button">Scan photo<input id="scan-photo" type="file" accept="image/*" capture="environment" hidden></label><button id="scan-next" hidden>Scan next</button><button id="scan-close">Done</button></div>';
  document.body.appendChild(dialog);
  document.getElementById("scan-close").onclick=closeScanner;
  document.getElementById("scan-next").onclick=()=>{scannerPaused=false;document.getElementById("scan-next").hidden=true;document.getElementById("scan-status").textContent="Move to the next code."};
  document.getElementById("scan-switch").onclick=()=>{cameraIndex=(cameraIndex+1)%cameraDevices.length;startCamera(cameraDevices[cameraIndex].deviceId)};
  document.getElementById("scan-photo").onchange=e=>{scanPhoto(e.target.files[0]);e.target.value=""};
  dialog.addEventListener("close",stopScanner);
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&dialog.open)closeScanner()});
  document.querySelectorAll('textarea[name^="scans_"]').forEach(box=>{
    box.id=box.name;
    let b=document.createElement("button");b.type="button";b.className="scan-camera-button";b.textContent="Scan with camera";b.onclick=()=>openScanner(box.id);box.insertAdjacentElement("afterend",b);
  });
}
if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",initMobile);else initMobile();


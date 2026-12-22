const CACHE="scan-listings-assets-v3";
const ASSETS=["/static/manifest.webmanifest","/static/icon-192.png","/static/icon-512.png","/static/icon-180.png","/static/mobile.js","/static/editor.js","/static/Flexi_IBM_VGA_True.ttf","/static/zxing.min.js"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(ASSETS)));self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("scan-listings-assets-")&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{
  let u=new URL(e.request.url);
  if(e.request.method==="GET"&&u.origin===self.location.origin&&ASSETS.includes(u.pathname)){
    e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request)));
  }
});



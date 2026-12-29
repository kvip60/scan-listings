import sqlite3, os, json, csv, io, html, re, tempfile
from pathlib import Path
from datetime import date, datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
from contextlib import closing

ROOT=Path(os.environ.get("DATA_DIR",Path(__file__).parent/"data"))
ROOT.mkdir(parents=True,exist_ok=True)
DB=ROOT/"listings.sqlite"
CATS=["Refurbished Laptops","New/Open Box Laptops","Refurbished Desktops","New/Open Box Desktops","Gaming Computers"]
GAMING_SOURCE_CATEGORIES=("Refurbished Laptops","New/Open Box Laptops","Refurbished Desktops","New/Open Box Desktops")
FOOT="""Please feel free to contact us to reserve your order ahead of time!
Call 905-734-6500

10:30-6:30, Monday to Friday.
Wintronic Computers Plus
572 Niagara St
L3C 6T8
905-734-6500

We are in the same plaza as the Goodwill and Part-Source!

{keywords}
{lowest_price}"""
def connect():
    c=sqlite3.connect(DB,timeout=30)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c
def init():
    with closing(connect()) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS products(scan TEXT PRIMARY KEY, price INTEGER NOT NULL, description TEXT NOT NULL, fields TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS templates(category TEXT PRIMARY KEY, header TEXT, footer TEXT, keywords TEXT, comments TEXT);
        CREATE TABLE IF NOT EXISTS listings(id INTEGER PRIMARY KEY, day TEXT NOT NULL, category TEXT NOT NULL, body TEXT NOT NULL, comments TEXT NOT NULL, items TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS drafts(category TEXT PRIMARY KEY, scans TEXT NOT NULL);
        """)
        if "created_at" not in {r[1] for r in c.execute("PRAGMA table_info(products)")}:
            c.execute("ALTER TABLE products ADD COLUMN created_at TEXT")
        for cat in CATS:
            header=cat+" for Sale at Wintronic Computers Welland\n\n* Each model is available only while quantities last.\n* All computers come pre-installed with Windows 11, unless noted\n\n"+cat.upper()+":\n============================================="
            c.execute("INSERT OR IGNORE INTO templates VALUES(?,?,?,?,?)",(cat,header,FOOT,"",""))
def esc(x): return html.escape(str(x),quote=True)
def rows(c,q,p=()): return [dict(r) for r in c.execute(q,p)]
def scans(s): return list(dict.fromkeys(x.strip() for x in s.splitlines() if x.strip()))
def money(n): return f"${n//100}.{n%100:02d}"
def cents(s):
    from decimal import Decimal, InvalidOperation
    try:
        d=Decimal(s.replace("$","").replace(",","").strip())
        if not d.is_finite() or d<0 or d>1000000 or d*100 != (d*100).to_integral_value(): raise ValueError()
        return int(d*100)
    except Exception: raise ValueError("Enter a valid price with at most two decimal places.")
def latest(c,cat):
    r=c.execute("SELECT * FROM listings WHERE category=? ORDER BY id DESC LIMIT 1",(cat,)).fetchone()
    return json.loads(r["items"]) if r else []
def draft(c,cat):
    r=c.execute("SELECT scans FROM drafts WHERE category=?",(cat,)).fetchone()
    return json.loads(r[0]) if r else [i["scan"] for i in latest(c,cat)]
def snapshot(c,cat):
    current=draft(c,cat)
    if cat=="Gaming Computers":
        included=set(current)
        for source_cat in GAMING_SOURCE_CATEGORIES:
            for scan in draft(c,source_cat):
                if scan in included: continue
                product=c.execute("SELECT fields FROM products WHERE scan=?",(scan,)).fetchone()
                if not product: continue
                try: product_fields=json.loads(product["fields"] or "{}")
                except (TypeError,ValueError): product_fields={}
                if product_fields.get("IsGamingComputer") in (True,1,"1","true","True"):
                    current.append(scan)
                    included.add(scan)
    old={i["scan"]:i for i in latest(c,cat)}
    products={r["scan"]:dict(r) for r in c.execute("SELECT * FROM products")}
    items=[]
    for s in current:
        p=products.get(s)
        status="Unknown" if not p else "Added" if s not in old else "Changed" if any(p[k]!=old[s][k] for k in ("price","description")) else "Unchanged"
        items.append({"scan":s,"price":p["price"] if p else None,"description":p["description"] if p else "", "status":status})
    return items,[s for s in old if s not in current]
def render_listing(c,cat,items,day):
    t=c.execute("SELECT * FROM templates WHERE category=?",(cat,)).fetchone()
    def expand(s):
        return s.replace("{keywords}",t["keywords"]).replace("{lowest_price}",money(min(i["price"] for i in items)) if items else "").replace("{listing_date}",day)
    def item_lines(group):
        return "\n".join(money(i["price"])+"\t"+normalize_text(i["description"]) for i in group)
    if cat=="Gaming Computers":
        source_by_scan={}
        for source_cat in GAMING_SOURCE_CATEGORIES:
            for scan in draft(c,source_cat): source_by_scan.setdefault(scan,source_cat)
        laptops=[i for i in items if source_by_scan.get(i["scan"],"").endswith("Laptops")]
        desktops=[i for i in items if i not in laptops]
        sections=[]
        if laptops: sections.append("GAMING LAPTOPS\n===================\n"+item_lines(laptops))
        if desktops: sections.append("GAMING DESKTOPS\n===================\n"+item_lines(desktops))
        middle="\n\n".join(sections)
    else:
        middle=item_lines(items)
    return "\n\n".join(x for x in [expand(t["header"]),middle,expand(t["footer"])] if x)
def area(name,val="",n=5): return f'<textarea name="{esc(name)}" rows="{n}">{esc(val)}</textarea>'
def inp(name,val="",typ="text"): return f'<input type="{typ}" name="{esc(name)}" value="{esc(val)}">'
def form(action,body,button): return f'<form method="post" action="/"><input type="hidden" name="action" value="{esc(action)}">{body}<button>{esc(button)}</button></form>'
def selectcat(cat): return '<select name="cat">' + ''.join(f'<option {"selected" if x==cat else ""}>{esc(x)}</option>' for x in CATS)+'</select>'
def page(c,tab,cat,msg):
    out=[]
    if tab=="weekly":
        out.append("<h1>Capture weekly scans</h1><p>Scan one code per line in each category. Save all five together before reviewing product details.</p>")
        body='<div class="scan-grid">'
        for n,k in enumerate(CATS):
            body+=f'<section><h2>{esc(k)}</h2><button type="button" onclick="if(confirm(\'Clear this category?\')){{this.parentElement.querySelector(\'textarea\').value=\'\';this.parentElement.querySelector(\'textarea\').dispatchEvent(new Event(\'input\',{{bubbles:true}}))}}">Clear</button>'+area("scans_"+str(n),"\n".join(draft(c,k)),14)+'</section>'
        out.append(form("allscans",body+"</div>","Save scans & review products"))
    elif tab=="overview":
        out.append("<h1>Review categories</h1>")
        for k in CATS:
            items,removed=snapshot(c,k)
            unknown=sum(i["status"]=="Unknown" for i in items)
            out.append('<section><h2>'+esc(k)+'</h2><p>'+esc(f"{len(items)} products · {unknown} unknown · {len(removed)} removed")+'</p><a href="/?tab=review&amp;cat='+quote(k,safe="")+'">Review category</a></section>')
    elif tab=="review":
        out.append(f"<h1>{esc(cat)}</h1>")
        items,removed=snapshot(c,cat)
        out.append("<p>Removed since last listing: "+esc(", ".join(removed) or "None")+"</p>")
        for i in items:
            out.append('<section><strong>'+esc(i["scan"])+'</strong> <span>'+esc(i["status"])+'</span>')
            out.append(f'<p><a href="/?tab=product&amp;scan={__import__("urllib.parse",fromlist=["quote"]).quote(i["scan"],safe="")}&amp;cat={__import__("urllib.parse",fromlist=["quote"]).quote(cat,safe="")}">Edit product details</a></p>')
            if i["price"] is not None: out.append(esc(money(i["price"])+"  "+i["description"]))
            out.append('</section>')
        if all(i["price"] is not None for i in items):
            day=date.today().isoformat()
            out.append('<h2>Advertisement preview</h2><textarea id="preview" readonly rows="20">'+esc(render_listing(c,cat,items,day))+'</textarea><button type="button" onclick="copyPreview()">Copy preview</button>')
            out.append(form("publish",f'<input type="hidden" name="cat" value="{esc(cat)}"><label>Listing date</label>'+inp("day",day,"date")+"<label>Internal comments for this listing</label>"+area("comments","",3),"Save dated listing"))
        else: out.append("<p>Complete all unknown products before saving a listing.</p>")
    elif tab=="products":
        out.append("<h1>Product library</h1><p><a href='/?tab=product'>Add product</a></p>")
        for p in rows(c,"SELECT * FROM products ORDER BY scan"):
            out.append('<section><strong>'+esc(p["scan"])+'</strong> '+esc(money(p["price"])+" "+p["description"])+f' <a href="/?tab=product&amp;scan={__import__("urllib.parse",fromlist=["quote"]).quote(p["scan"],safe="")}">Edit</a></section>')
    elif tab=="templates":
        out.append("<h1>Templates</h1><p>Placeholders available in header and footer: {keywords}, {lowest_price}, {listing_date}.</p>")
        for t in rows(c,"SELECT * FROM templates"):
            body=f'<input type="hidden" name="cat" value="{esc(t["category"])}">'
            for k in ("header","footer","keywords","comments"):
                body+=f'<label>{k.title()}{" (internal only)" if k=="comments" else ""}</label>'+area(k,t[k],5 if k in ("header","footer") else 2)
            out.append('<section><h2>'+esc(t["category"])+'</h2>'+form("template",body,"Save template")+'</section>')
    elif tab=="history":
        out.append("<h1>Listing history</h1>")
        for l in rows(c,"SELECT * FROM listings ORDER BY id DESC"):
            out.append('<section><h2>'+esc(l["day"]+" · "+l["category"])+f'</h2><a href="/?tab=listing&amp;id={l["id"]}">View saved listing</a></section>')
    elif tab=="backup":
        out.append('<h1>Backup and restore</h1><p><a href="/backup">Download database backup</a></p><section><h2>Restore database</h2><p>This replaces all current data. Download a backup first.</p><form method="post" action="/restore" enctype="multipart/form-data"><input type="file" name="file" accept=".sqlite,.db" required><label><input type="checkbox" name="confirm" required> Replace current database</label><button>Restore</button></form></section>')
    elif tab=="import":
        out.append("<h1>Import CSV or TSV</h1><p>Paste CSV or TSV with headers Scan, Price, Description. Existing scans are updated. Quoted fields may contain commas.</p>"+form("csv",'<label>Choose CSV file</label><input type="file" accept=".csv,.tsv,text/csv,text/tab-separated-values" onchange="this.files[0].text().then(t=>document.querySelector(\'[name=csv]\').value=t)"><label>Or paste CSV</label>'+area("csv","Scan,Price,Description\n",10),"Import products"))
    return "".join(out)
def layout(content,msg,tab="weekly"):
    publish_mode = tab in ("photos", "publish", "guided", "publishing_history", "kijiji_defaults")
    mode_label = "PUBLISH MODE" if publish_mode else "SCAN MODE"
    menu_links = [("photos", "Photo Library"), ("publishing_history", "Publishing History"), ("kijiji_defaults", "Kijiji Defaults")] if publish_mode else [("products", "Products"), ("templates", "Templates"), ("history", "History")]
    header = ('<header class="app-header"><div class="topbar"><div class="mode-area"><strong class="mode-title">' + mode_label + '</strong><div class="mode-switch"><a href="/?tab=weekly" class="' + ('' if publish_mode else 'active') + '">Scan</a><a href="/?tab=publish" class="' + ('active' if publish_mode else '') + '">Publish</a></div></div><div class="header-actions"><button type="button" id="theme-toggle" title="Switch theme" aria-label="Switch theme" onclick="toggleTheme()"></button><a class="settings-link" href="/?tab=settings" title="Settings" aria-label="Settings">&#9881;</a></div></div><nav class="context-nav">' + ''.join('<a href="/?tab=' + k + '">' + v + '</a>' for k,v in menu_links) + '</nav></header>')
    return """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Scan Listings</title>
    <link rel="manifest" href="/static/manifest.webmanifest">
    <link rel="apple-touch-icon" href="/static/icon-180.png">
    <meta name="theme-color" content="#17324d">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <script defer src="/static/mobile.js"></script><script defer src="/static/editor.js"></script><script>
    (function(){let theme;try{theme=localStorage.getItem("scan-theme")}catch(e){}
    document.documentElement.dataset.theme=theme||(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light")})();
    </script><style>
    @font-face{font-family:FlexiVGA;src:url("/static/Flexi_IBM_VGA_True.ttf") format("truetype");font-display:swap}
    textarea,input:not([type=checkbox]):not([type=file]):not([type=range]),td,pre,.data{font-family:FlexiVGA,ui-monospace,monospace!important}
    .scan-grid{display:grid;grid-template-columns:repeat(5,minmax(180px,1fr));gap:10px;overflow-x:auto}
    .scan-grid section{margin:0;padding:12px}.scan-grid h2{font-size:17px}.scan-grid textarea{min-height:270px}
    main{max-width:1500px}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;background:var(--table-bg,white)}th,td{text-align:left;padding:10px;border:1px solid #aab9ca;vertical-align:top}th{background:#dce8f3;color:#17283b}
    html[data-theme=dark]{--table-bg:#1c2836}
    .product-editor{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:6px 14px}
    .product-editor label{margin-top:4px}.product-editor fieldset,.product-editor textarea,.product-editor label:has(+ textarea){grid-column:1/-1}
    .check{display:flex;align-items:center;gap:6px}.check input{width:auto;margin:0}
    input[type=hidden]{display:none!important}*{box-sizing:border-box}body{font:16px system-ui,sans-serif;margin:0;min-height:100vh;display:flex;flex-direction:column;background:#f3f6fa;color:#17283b}nav{background:transparent;padding:0;display:flex;gap:16px;flex-wrap:wrap}nav a{color:white}main{width:100%;max-width:1500px;margin:0 auto;padding:20px;flex:1}section{background:white;border:1px solid #d5deea;border-radius:10px;padding:18px;margin:14px 0}textarea,input:not([type=checkbox]),select{display:block;width:100%;padding:9px;border:1px solid #aab9ca;border-radius:5px;font:inherit;margin:5px 0 12px}textarea{font-family:ui-monospace,monospace;resize:vertical}button{background:#17648a;color:white;border:0;border-radius:6px;padding:10px 16px;cursor:pointer;font:inherit}label{display:block;margin-top:10px}a{color:#125d84}span,.notice{background:#e0edf8;padding:4px 9px;border-radius:5px}.notice{padding:12px}h1,h2{line-height:1.2}pre{white-space:pre-wrap}
    
    html[data-theme=dark]{color-scheme:dark}
    html[data-theme=dark] body{background:#111923;color:#e3eaf3}
    html[data-theme=dark] nav{background:transparent}
    html[data-theme=dark] section{background:#1c2836;border-color:#36475a}
    html[data-theme=dark] textarea,html[data-theme=dark] input:not([type=checkbox]),html[data-theme=dark] select{background:#14202d;color:#e3eaf3;border-color:#506277}
    html[data-theme=dark] a{color:#8dcdf3}
    html[data-theme=dark] button{background:#246c93;color:white}
    html[data-theme=dark] span,html[data-theme=dark] .notice{background:#293e53;color:#e3eaf3}
    .app-header{position:sticky;top:0;z-index:100;background:#17324d;color:white;padding:10px 20px;box-shadow:0 2px 8px #0002}
    .topbar{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:38px}
    .mode-area,.header-actions,.mode-switch{display:flex;align-items:center;gap:12px}
    .mode-title{font-size:14px;letter-spacing:.06em;color:#d8e8f5}
    .mode-switch{gap:2px;padding:3px;border:1px solid #7891a7;border-radius:8px}
    .mode-switch a{color:#fff;text-decoration:none;padding:5px 12px;border-radius:5px;font-size:14px}
    .mode-switch a.active{background:#fff;color:#17324d}
    .header-actions{margin-left:auto}
    .header-actions button,.settings-link{display:inline-flex;align-items:center;justify-content:center;width:36px;height:36px;margin:0;padding:0;background:transparent;border:1px solid #7891a7;border-radius:7px;color:#fff;text-decoration:none;font-size:21px}
    .header-actions .header-install{display:inline-flex;align-items:center;justify-content:center;height:36px;margin:0;padding:0 11px;background:transparent;border:1px solid #7891a7;border-radius:7px;color:#fff;font-size:13px;white-space:nowrap}
    .context-nav{margin-top:8px;padding-top:8px;border-top:1px solid #49647d;gap:20px}
    .context-nav a{font-size:14px;text-decoration:none;padding:3px 0}
    .context-nav a:hover{text-decoration:underline}
    .site-footer{width:100%;max-width:1500px;margin:0 auto;padding:12px 20px 18px;text-align:right}
    html[data-theme=dark] .app-header{background:#182b3e}
    @media(max-width:600px){.app-header{padding:8px 12px}.topbar{gap:8px}.mode-area{gap:8px}.mode-title{font-size:12px}.mode-switch a{padding:6px 9px}.context-nav{gap:14px;padding:8px 0 0;overflow-x:auto;white-space:nowrap}.site-footer{padding:10px 12px;text-align:right}}
    dialog{max-width:min(95vw,520px);border:1px solid #506277;border-radius:10px;background:#1c2836;color:#e3eaf3}
    [hidden]{display:none!important}
    dialog video{width:100%;max-height:55vh;display:block}
    .camera-frame{position:relative;overflow:hidden;background:#101923;border-radius:8px}
    .scan-guide{position:absolute;left:15%;top:20%;width:70%;height:60%;border:2px solid #61e5b1;border-radius:12px;pointer-events:none}
    .camera-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
    .camera-controls input[type=range]{width:120px}
    .photo-button{background:#17648a;color:white;padding:10px 16px;border-radius:6px;cursor:pointer;margin:0}
    .scan-camera-button{display:none}
    @media(max-width:768px) and (pointer:coarse){.scan-camera-button{display:inline-block}}
    @media(max-width:600px){main{padding:12px}nav{gap:10px;padding:12px}section{padding:12px}button{min-height:42px}textarea{font-size:16px}}
    </style></head><body>"""+header+"<main>"+(f'<p class="notice">{esc(msg)}</p>' if msg else "")+content+"""</main><footer class="site-footer"><small>Font: <a href="https://int10h.org/oldschool-pc-fonts/">The Ultimate Oldschool PC Font Pack</a> · <a href="/static/Flexi-LICENSE.TXT">CC BY-SA 4.0 license</a></small></footer><script>
    function updateThemeButton(){let b=document.getElementById("theme-toggle");if(b){let dark=document.documentElement.dataset.theme==="dark";b.textContent=dark?"☀":"☾";b.title=dark?"Switch to light mode":"Switch to dark mode";b.setAttribute("aria-label",b.title);b.setAttribute("aria-pressed",String(dark))}}
    function toggleTheme(){let t=document.documentElement.dataset.theme==="dark"?"light":"dark";document.documentElement.dataset.theme=t;try{localStorage.setItem("scan-theme",t)}catch(e){}updateThemeButton()}
    updateThemeButton();
    async function copyPreview(){let t=document.getElementById('preview');try{await navigator.clipboard.writeText(t.value)}catch(e){t.select();document.execCommand('copy')}}
    </script></body></html>"""


import secrets, threading
from urllib.parse import quote
from email.parser import BytesParser
from email.policy import default
LOCK=threading.RLock()
TOKEN=secrets.token_urlsafe(32)
FIELD_NAMES=["Manufacturer","Model","CPU","RAM","Storage","Extras"]
def product_page(c,scan,cat):
    p=c.execute("SELECT * FROM products WHERE scan=?",(scan,)).fetchone() if scan else None
    fields=json.loads(p["fields"]) if p else {}
    out="<h1>Product details</h1>"
    body="<label>Scan code</label>"+inp("scan",scan)
    if scan: body+='<input type="hidden" name="original" value="'+esc(scan)+'">'
    body+='<input type="hidden" name="cat" value="'+esc(cat)+'"><label>Price</label>'+inp("price",money(p["price"]) if p else "")
    history=[json.loads(r[0]) for r in c.execute("SELECT fields FROM products")]
    for k in FIELD_NAMES:
        vals=sorted({f[k] for f in history if f.get(k)})
        body+=f'<div><label>{k}</label><input name="field_{k}" id="field_{k}" list="list_{k}" value="{esc(fields.get(k,""))}"><datalist id="list_{k}">'+''.join(f'<option value="{esc(v)}"></option>' for v in vals)+'</datalist></div>'
    body+='<button type="button" onclick="buildDescription()">Build description from fields</button><label>Full description (editable)</label>'+area("description",p["description"] if p else "",4)
    body+='<script>function buildDescription(){let a='+json.dumps(FIELD_NAMES)+';document.querySelector("[name=description]").value=a.map(k=>document.getElementById("field_"+k).value.trim()).filter(Boolean).join(" / ")}</script>'
    return out+form("product",body,"Save product & review" if cat in CATS else "Save product")
def listing_page(c,id):
    r=c.execute("SELECT * FROM listings WHERE id=?",(id,)).fetchone()
    if not r: raise ValueError("Listing not found.")
    return '<h1>'+esc(r["category"]+" · "+r["day"])+'</h1><textarea id="preview" rows="24">'+esc(r["body"])+'</textarea><button type="button" onclick="copyPreview()">Copy listing</button><h2>Internal comments</h2><p>'+esc(r["comments"])+'</p>'
def save_product(c,d):
    s=d.get("scan","").strip()
    desc=d.get("description","").strip()
    if not s or not desc or "\n" in s or "\r" in s: raise ValueError("Scan and description are required.")
    original=d.get("original","")
    if original and original!=s: raise ValueError("Scan codes cannot be renamed here. Add a new product instead.")
    if not original and c.execute("SELECT 1 FROM products WHERE scan=?",(s,)).fetchone(): raise ValueError("Scan already exists. Edit it from the product library.")
    fields={k:d.get("field_"+k,"").strip() for k in FIELD_NAMES}
    c.execute("INSERT INTO products(scan,price,description,fields) VALUES(?,?,?,?) ON CONFLICT(scan) DO UPDATE SET price=excluded.price,description=excluded.description,fields=excluded.fields",(s,cents(d.get("price","")),desc,json.dumps(fields)))
def category(d):
    cat=d.get("cat","")
    if cat not in CATS: raise ValueError("Invalid category.")
    return cat
def mutate(c,d):
    a=d.get("action")
    if a=="structured":
        original=d.get("original","")
        save_structured(c,d,"p_",original)
        cat=d.get("cat","")
        return "/?tab=stage&cat="+quote(cat) if cat in CATS else "/?tab=products"
    if a=="stage_save":
        cat=category(d)
        allowed=set(draft(c,cat))
        count=int(d.get("count","0"))
        if count<1 or count>1000: raise ValueError("Invalid product count.")
        for n in range(count):
            pre="r"+str(n)+"_"
            if d.get(pre+"scan","").strip() not in allowed: raise ValueError("Scan is not in this category.")
            save_structured(c,d,pre)
        return "/?tab=stage&cat="+quote(cat)
    if a=="allscans":
        for n,cat in enumerate(CATS):
            c.execute("INSERT OR REPLACE INTO drafts VALUES(?,?)",(cat,json.dumps(scans(d.get("scans_"+str(n),"")))))
        return "/?tab=overview"
    if a=="scans":
        cat=category(d)
        c.execute("INSERT OR REPLACE INTO drafts VALUES(?,?)",(cat,json.dumps(scans(d.get("scans","")))))
        return "/?tab=review&cat="+quote(cat)
    if a=="product":
        save_product(c,d)
        cat=d.get("cat","")
        return "/?tab=review&cat="+quote(cat) if cat in CATS else "/?tab=products"
    if a=="template":
        cat=category(d)
        c.execute("UPDATE templates SET header=?,footer=?,keywords=?,comments=? WHERE category=?",(d.get("header",""),d.get("footer",""),d.get("keywords",""),d.get("comments",""),cat))
        return "/?tab=templates"
    if a=="publish":
        cat=category(d)
        day=date.fromisoformat(d.get("day","")).isoformat()
        items,_=snapshot(c,cat)
        if not items or any(i["price"] is None for i in items): raise ValueError("A listing needs at least one completed product.")
        body=render_listing(c,cat,items,day)
        comments=c.execute("SELECT comments FROM templates WHERE category=?",(cat,)).fetchone()[0]
        comments=comments+("\n" if comments and d.get("comments") else "")+d.get("comments","")
        cur=c.execute("INSERT INTO listings(day,category,body,comments,items) VALUES(?,?,?,?,?)",(day,cat,body,comments,json.dumps(items)))
        return "/?tab=listing&id="+str(cur.lastrowid)
    if a=="csv":
        text=d.get("csv","").lstrip("\ufeff")
        reader=csv.DictReader(io.StringIO(text),delimiter="\t" if "\t" in text.splitlines()[0] else ",") if text.strip() else None
        if reader is None: raise ValueError("Paste CSV or TSV data first.")
        if not reader.fieldnames or not {"scan","price","description"}.issubset({x.strip().lower() for x in reader.fieldnames}): raise ValueError("CSV requires Scan, Price, Description headers.")
        count=0
        for raw in reader:
            r={k.strip().lower():v for k,v in raw.items() if k}
            s=(r.get("scan") or "").strip()
            desc=(r.get("description") or "").strip()
            if not s and not desc: continue
            if not s or not desc: raise ValueError("Every CSV row needs a scan and description.")
            c.execute("INSERT INTO products(scan,price,description,fields,created_at) VALUES(?,?,?,'{}',?) ON CONFLICT(scan) DO UPDATE SET price=excluded.price,description=excluded.description",(s,cents(r.get("price") or ""),normalize_text(desc),datetime.now().isoformat(timespec="seconds")))
            count+=1
        return "/?tab=import&msg="+quote(f"Imported {count} products.")
    raise ValueError("Unknown action.")
def secured(s):
    hidden='<input type="hidden" name="token" value="'+TOKEN+'">'
    return s.replace('<form method="post" action="/">','<form method="post" action="/">'+hidden).replace('<form method="post" action="/restore" enctype="multipart/form-data">','<form method="post" action="/restore" enctype="multipart/form-data">'+hidden)
class Handler(BaseHTTPRequestHandler):
    def send(self,status,data,typ="text/html; charset=utf-8",headers=None):
        self.send_response(status)
        self.send_header("Content-Type",typ)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        u=urlparse(self.path)
        q={k:v[-1] for k,v in parse_qs(u.query).items()}
        with LOCK:
            try:
                if u.path=="/api/infer":
                    scan=q.get("scan","")
                    with closing(connect()) as c:
                        p=c.execute("SELECT * FROM products WHERE scan=?",(scan,)).fetchone()
                        data={"fields":legacy_fields(json.loads(p["fields"]),scan) if p else inferred(scan),"price":money(p["price"]) if p else "","description":p["description"] if p else ""}
                    return self.send(200,json.dumps(data).encode(),"application/json")
                if u.path=="/sw.js" or u.path.startswith("/static/"):
                    import mimetypes
                    root=Path(__file__).parent/"static"
                    name="sw.js" if u.path=="/sw.js" else u.path.removeprefix("/static/")
                    allowed={"sw.js","manifest.webmanifest","mobile.js","zxing.min.js","icon-192.png","icon-512.png","icon-180.png","editor.js","Flexi_IBM_VGA_True.ttf","Flexi-LICENSE.TXT","Flexi-README.TXT"}
                    if name not in allowed: return self.send(404,b"Not found","text/plain")
                    typ="application/manifest+json" if name.endswith(".webmanifest") else mimetypes.guess_type(name)[0] or "application/octet-stream"
                    return self.send(200,(root/name).read_bytes(),typ)
                if u.path=="/backup":
                    with tempfile.TemporaryDirectory() as tmp:
                        dest=Path(tmp)/"backup.sqlite"
                        with closing(connect()) as src, closing(sqlite3.connect(dest)) as dst: src.backup(dst)
                        data=dest.read_bytes()
                    return self.send(200,data,"application/octet-stream",{"Content-Disposition":'attachment; filename="scan-listings-'+date.today().isoformat()+'.sqlite"'})
                if u.path!="/": return self.send(404,b"Not found","text/plain")
                tab=q.get("tab","weekly")
                cat=q.get("cat","")
                if cat and cat not in CATS: raise ValueError("Invalid category.")
                with closing(connect()) as c:
                    if tab=="product": content=enhanced_product(c,q.get("scan",""),cat)
                    elif tab=="stage":
                        if not cat: raise ValueError("Select a category.")
                        content=stage_page(c,cat)
                    elif tab=="overview": content=overview_page(c)
                    elif tab=="advertisements": content=advertisements(c)
                    elif tab=="products": content=products_page(c,q.get("q",""),q.get("sort","az"))
                    elif tab=="listing": content=listing_page(c,int(q.get("id","0")))
                    elif tab in ("weekly","overview","review","products","templates","history","backup","import"):
                        if tab=="review" and not cat: raise ValueError("Select a category first.")
                        content=page(c,tab,cat,q.get("msg",""))
                    else: raise ValueError("Unknown page.")
                self.send(200,secured(layout(content,q.get("msg",""),tab)).encode())
            except Exception as e: self.send(400,layout("<h1>Unable to open page</h1><p>"+esc(e)+"</p>","").encode())
    def do_POST(self):
        with LOCK:
            try:
                size=int(self.headers.get("Content-Length","0"))
                if size>32*1024*1024: raise ValueError("Upload exceeds 32 MB.")
                raw=self.rfile.read(size)
                if self.path=="/restore":
                    msg=BytesParser(policy=default).parsebytes(("Content-Type: "+self.headers.get("Content-Type","")+"\r\nMIME-Version: 1.0\r\n\r\n").encode()+raw)
                    parts={p.get_param("name",header="content-disposition"):p.get_payload(decode=True) for p in msg.iter_parts()}
                    if parts.get("token",b"").decode()!=TOKEN or "confirm" not in parts: raise ValueError("Restore confirmation required.")
                    data=parts.get("file",b"")
                    if not data.startswith(b"SQLite format 3\x00"): raise ValueError("Not a SQLite database.")
                    with tempfile.TemporaryDirectory() as tmp:
                        f=Path(tmp)/"restore.sqlite"; f.write_bytes(data)
                        with closing(sqlite3.connect(f)) as src:
                            if src.execute("PRAGMA integrity_check").fetchone()[0]!="ok": raise ValueError("Database integrity check failed.")
                            for table in ("products","templates","listings","drafts"): src.execute("SELECT * FROM "+table+" LIMIT 1")
                            with closing(connect()) as dst: src.backup(dst)
                    target="/?tab=backup&msg=Database%20restored."
                elif self.path=="/":
                    d={k:(",".join(v) if k=="photo_ids" else v[-1]) for k,v in parse_qs(raw.decode(),keep_blank_values=True).items()}
                    if not secrets.compare_digest(d.get("token",""),TOKEN): raise ValueError("Invalid form token. Reload the page.")
                    with closing(connect()) as c, c: target=mutate(c,d)
                else: raise ValueError("Unknown endpoint.")
                self.send_response(303); self.send_header("Location",target); self.end_headers()
            except Exception as e:
                if "d" in locals() and d.get("action")=="csv":
                    content="<h1>Import CSV or TSV</h1><p>Correct the data and try again.</p>"+form("csv",area("csv",d.get("csv",""),14),"Import products")
                    return self.send(400,secured(layout(content,str(e))).encode())
                self.send(400,layout("<h1>Could not save</h1><p>"+esc(e)+"</p><button onclick='history.back()'>Go back</button>","").encode())
# Structured product entry and weekly staging
FIELDS=["Manufacturer","Model","CPU","Generation","RAM","StorageSize","StorageType","GPU","OS","Extras"]
def normalize_text(s):
    s=re.sub(r"\b(\d+)\s*GB\b",r"\1GB",s,flags=re.I)
    s=re.sub(r"\b(\d+)\s*TB\b",r"\1TB",s,flags=re.I)
    s=re.sub(r"\b(?:w11|win\s*11|windows\s*11)\s*(pro)?\b",lambda m:"Windows 11"+(" Pro" if m.group(1) else ""),s,flags=re.I)
    s=re.sub(r"\b(?:wi[ -]?fi)\b","Wi-Fi",s,flags=re.I)
    s=re.sub(r"\btouch\s*screen\b","Touchscreen",s,flags=re.I)
    return s.strip()
def clean_fields(f):
    f={k:normalize_text(str(f.get(k,""))) for k in FIELDS}
    f["RAM"]=re.sub(r"\s*G(?:B)?$","GB",f["RAM"],flags=re.I)
    if re.fullmatch(r"\d+",f["RAM"]): f["RAM"]+="GB"
    if f["Generation"]:
        g=re.fullmatch(r"(\d+)(?:st|nd|rd|th)?(?:\s*gen)?",f["Generation"],re.I)
        if g:
            n=int(g.group(1)); suffix="th" if 10<=n%100<=20 else {1:"st",2:"nd",3:"rd"}.get(n%10,"th")
            f["Generation"]=str(n)+suffix+" gen"
    if f["StorageSize"] and re.fullmatch(r"\d+",f["StorageSize"]): f["StorageSize"]+="GB"
    if f["StorageType"]: f["StorageType"]=f["StorageType"].upper()
    if f["Manufacturer"].lower() in {"dell","hp","lenovo","acer","asus","apple","msi"}:
        f["Manufacturer"]={"hp":"HP","msi":"MSI"}.get(f["Manufacturer"].lower(),f["Manufacturer"].title())
    if re.fullmatch(r"i[3579]",f["CPU"],re.I): f["CPU"]=f["CPU"].lower()
    return f
def description_from(f):
    f=clean_fields(f)
    name=" ".join(x for x in (f["Manufacturer"],f["Model"]) if x)
    cpu=" ".join(x for x in (f["CPU"],f["Generation"]) if x)
    storage=" ".join(x for x in (f["StorageSize"],f["StorageType"]) if x)
    return normalize_text(" / ".join(x for x in (name,cpu,f["RAM"],storage,f["GPU"],f["OS"],f["Extras"]) if x))
def inferred(scan):
    f={k:"" for k in FIELDS}
    parts=scan.split("-")
    if len(parts)>=3:
        f["Manufacturer"]=parts[0]
        cpu_i=next((i for i,x in enumerate(parts[1:],1) if re.fullmatch(r"(?:i[3579]|ryzen\s*\d|m[1-4])",x,re.I)),None)
        if cpu_i:
            f["Model"]=" ".join(parts[1:cpu_i]); f["CPU"]=parts[cpu_i]
            for x in parts[cpu_i+1:]:
                if re.fullmatch(r"\d+(?:st|nd|rd|th)(?:\s*gen)?",x,re.I): f["Generation"]=x
                elif re.fullmatch(r"\d+G(?:B)?",x,re.I): f["RAM"]=x
                elif re.fullmatch(r"\d+(?:G|T|GB|TB)?(?:SD|SSD|HDD|HD|NVME)",x,re.I):
                    m=re.fullmatch(r"(\d+)(GB|TB|G|T)?(SD|SSD|HDD|HD|NVME)",x,re.I)
                    f["StorageSize"]=m[1]+({"G":"GB","T":"TB"}.get((m[2] or "").upper(),(m[2] or "GB").upper()))
                    f["StorageType"]={"SD":"SSD","HD":"HDD"}.get(m[3].upper(),m[3].upper())
                elif x.lower() in ("touch","touchscreen"): f["Extras"]=", ".join(filter(None,[f["Extras"],"Touchscreen"]))
                elif x.lower() in ("wifi","wi-fi"): f["Extras"]=", ".join(filter(None,[f["Extras"],"Wi-Fi"]))
                elif re.search(r"gpu|nvidia|radeon|rtx|gtx|quadro",x,re.I): f["GPU"]=x
                else: f["Extras"]=", ".join(filter(None,[f["Extras"],x]))
        else: return {k:"" for k in FIELDS}
    return clean_fields(f)
def legacy_fields(raw,scan=""):
    f=inferred(scan)
    f.update({k:v for k,v in raw.items() if k in FIELDS and v})
    if raw.get("Storage") and not f.get("StorageSize"):
        m=re.match(r"(\d+\s*(?:GB|TB))\s*(.*)",raw["Storage"],re.I)
        if m: f["StorageSize"],f["StorageType"]=m[1],m[2]
    return clean_fields(f)
def description_fields(desc):
    f={k:"" for k in FIELDS}
    parts=[x.strip() for x in desc.split("/") if x.strip()]
    if not parts: return f
    brands=("Dell","HP","Lenovo","Acer","Asus","Apple","MSI","Microsoft","Samsung")
    first=parts[0]
    for brand in brands:
        if first.lower().startswith(brand.lower()+" "):
            f["Manufacturer"]=brand; f["Model"]=first[len(brand):].strip(); break
    for part in parts[1:]:
        m=re.match(r"^(i[3579]|Intel.*?)(?:\s+(\d+(?:st|nd|rd|th)\s*gen))?$",part,re.I)
        if m: f["CPU"]=m[1]; f["Generation"]=m[2] or ""; continue
        if re.fullmatch(r"\d+\s*GB",part,re.I) and not f["RAM"]: f["RAM"]=part; continue
        m=re.fullmatch(r"(\d+\s*(?:GB|TB))\s*(SSD|HDD|NVME)",part,re.I)
        if m: f["StorageSize"],f["StorageType"]=m[1],m[2]; continue
        if re.search(r"nvidia|radeon|rtx|gtx|quadro",part,re.I): f["GPU"]=part
        elif re.search(r"windows|w11|macos|linux",part,re.I): f["OS"]=part
        else: f["Extras"]=", ".join(filter(None,[f["Extras"],part]))
    return clean_fields(f)
def suggestions(c):
    vals={k:set() for k in FIELDS}
    for p in c.execute("SELECT scan,fields,description FROM products"):
        raw=json.loads(p["fields"])
        f=legacy_fields(raw,p["scan"])
        parsed=description_fields(p["description"])
        for k in FIELDS:
            if not f[k]: f[k]=parsed[k]
        for k,v in f.items():
            if v: vals[k].add(v)
    # Also include fields found in historical snapshots where codes can be parsed.
    for r in c.execute("SELECT items FROM listings"):
        for item in json.loads(r[0]):
            f=inferred(item["scan"])
            parsed=description_fields(item.get("description",""))
            for k in FIELDS:
                if not f[k]: f[k]=parsed[k]
                if f[k]: vals[k].add(f[k])
    return {k:sorted(v,key=str.lower) for k,v in vals.items()}
def field_editor(c,prefix,scan="",fields=None,price="",desc=""):
    f=fields if fields is not None else inferred(scan)
    body=f'<div class="product-editor" data-prefix="{esc(prefix)}">'
    body+=f'<div><label>Scan code</label><input name="{prefix}scan" data-key="scan" value="{esc(scan)}" required></div>'
    body+=f'<div><label>Price</label><input name="{prefix}price" data-key="price" inputmode="decimal" value="{esc(price)}" required></div>'
    for k in FIELDS:
        if k=="Extras": continue
        body+=f'<div><label>{k}</label><input name="{prefix}{k}" data-key="{k}" list="suggest-{k}" value="{esc(f.get(k,""))}"></div>'
    extras=f.get("Extras","")
    body+='<fieldset><legend>Extras</legend>'
    body+=f'<label class="check"><input type="checkbox" data-gpu {"checked" if f.get("GPU") else ""}> Dedicated GPU (describe in GPU field)</label>'
    for name in ("Touchscreen","Wi-Fi"):
        checked="checked" if name.lower() in extras.lower() else ""
        body+=f'<label class="check"><input type="checkbox" data-extra="{name}" {checked}> {name}</label>'
    body+=f'<label>Other extras</label><input data-key="ExtraOther" value="{esc(", ".join(x.strip() for x in extras.split(",") if x.strip() and x.strip().lower() not in ("touchscreen","wi-fi")))}"></fieldset>'
    body+=f'<input type="hidden" name="{prefix}Extras" data-key="Extras" value="{esc(extras)}">'
    gaming_checked="checked" if f.get("IsGamingComputer") else ""
    body+=f'<label class="check"><input type="checkbox" name="{prefix}is_gaming_computer" value="1" {gaming_checked}> Is a Gaming Computer</label>'
    body+=f'<label class="check"><input type="checkbox" name="{prefix}manual" data-manual {"checked" if desc else ""}> Custom description</label>' 
    body+=f'<label>Full description</label><textarea name="{prefix}description" data-key="description" rows="3" readonly>{esc(desc or description_from(f))}</textarea>'
    if desc: body+='<script type="application/json" class="original-description">'+json.dumps(desc).replace("<","\\u003c")+'</script>'
    body+='</div>'
    return body
def suggestion_lists(c):
    vals=suggestions(c)
    return "".join(f'<datalist id="suggest-{k}">'+''.join(f'<option value="{esc(v)}"></option>' for v in vals[k])+'</datalist>' for k in FIELDS if k!="Extras")
def save_structured(c,d,prefix="",original=""):
    scan=d.get(prefix+"scan","").strip()
    if not scan or "\n" in scan or "\r" in scan: raise ValueError("A valid scan is required.")
    if original and scan!=original: raise ValueError("Existing scan codes cannot be renamed.")
    f=clean_fields({k:d.get(prefix+k,"") for k in FIELDS})
    f["Extras"]=normalize_text(d.get(prefix+"Extras",""))
    f["IsGamingComputer"]=d.get(prefix+"is_gaming_computer")=="1"
    desc=(normalize_text(d.get(prefix+"description","")) if d.get(prefix+"manual") else description_from(f))
    if not desc: raise ValueError("A description is required for "+scan)
    existing=c.execute("SELECT 1 FROM products WHERE scan=?",(scan,)).fetchone()
    if existing and not original: raise ValueError("Scan already exists: "+scan)
    c.execute("INSERT INTO products(scan,price,description,fields,created_at) VALUES(?,?,?,?,?) ON CONFLICT(scan) DO UPDATE SET price=excluded.price,description=excluded.description,fields=excluded.fields",(scan,cents(d.get(prefix+"price","")),desc,json.dumps(f),datetime.now().isoformat(timespec="seconds")))
def enhanced_product(c,scan,cat):
    p=c.execute("SELECT * FROM products WHERE scan=?",(scan,)).fetchone() if scan else None
    raw_fields=json.loads(p["fields"]) if p else {}
    f=legacy_fields(raw_fields,scan) if p else inferred(scan)
    f["IsGamingComputer"]=bool(raw_fields.get("IsGamingComputer",False))
    if p:
        parsed=description_fields(p["description"])
        for k in FIELDS:
            if not f[k]: f[k]=parsed[k]
    body=f'<input type="hidden" name="cat" value="{esc(cat)}"><input type="hidden" name="original" value="{esc(scan if p else "")}">'
    body+=field_editor(c,"p_",scan,f,money(p["price"]) if p else "",p["description"] if p else "")
    return "<h1>"+("Edit product" if p else "Add product")+"</h1>"+form("structured",body,"Save product")+suggestion_lists(c)
def stage_page(c,cat):
    items,removed=snapshot(c,cat)
    out=["<h1>Complete "+esc(cat)+"</h1><p>Scans are saved. Complete unknown products below, then generate your advertisement.</p>"]
    unknown=[i for i in items if i["status"]=="Unknown"]
    known=[i for i in items if i["status"]!="Unknown"]
    if unknown:
        body=f'<input type="hidden" name="cat" value="{esc(cat)}">'
        for n,i in enumerate(unknown):
            pre="r"+str(n)+"_"
            body+='<section><h2>'+esc(i["scan"])+'</h2>'+field_editor(c,pre,i["scan"])+'</section>'
        body+=f'<input type="hidden" name="count" value="{len(unknown)}">'
        out.append(form("stage_save",body,"Save product details & continue")+suggestion_lists(c))
    if known:
        out.append("<h2>Known products</h2><div class='table-wrap'><table><tr><th>Scan</th><th>Price</th><th>Description</th><th></th></tr>")
        for i in known:
            out.append('<tr><td>'+esc(i["scan"])+'</td><td>'+esc(money(i["price"]))+'</td><td>'+esc(i["description"])+'</td><td><a href="/?tab=product&amp;scan='+quote(i["scan"],safe="")+'&amp;cat='+quote(cat,safe="")+'">Edit</a></td></tr>')
        out.append("</table></div>")
    out.append('<p><a href="/?tab=review&amp;cat='+quote(cat,safe="")+'">Generate and review advertisement</a></p>' if items and not unknown else "<p>Complete all unknown products to generate the advertisement.</p>")
    out.append('<p><a href="/?tab=overview">All categories</a> · <a href="/?tab=weekly">Edit captured scans</a></p>')
    return "".join(out)
def overview_page(c):
    out=["<h1>Weekly preparation</h1><p>Complete missing details, then generate each advertisement.</p>"]
    for cat in CATS:
        items,removed=snapshot(c,cat)
        unknown=sum(i["status"]=="Unknown" for i in items)
        out.append('<section><h2>'+esc(cat)+'</h2><p>'+esc(f"{len(items)} scans · {unknown} need details · {len(removed)} removed")+'</p><a href="/?tab=stage&amp;cat='+quote(cat,safe="")+'">Review product details</a>')
        if items and not unknown: out.append(' · <a href="/?tab=review&amp;cat='+quote(cat,safe="")+'">Generate advertisement</a>')
        out.append("</section>")
    out.append('<p><a href="/?tab=advertisements">Preview all ready advertisements</a></p>')
    return "".join(out)
def advertisements(c):
    day=date.today().isoformat()
    out=["<h1>Advertisement previews</h1><p>Copy each ready advertisement. Save dated snapshots from the category review page.</p>"]
    for n,cat in enumerate(CATS):
        items,_=snapshot(c,cat)
        if not items: continue
        out.append("<section><h2>"+esc(cat)+"</h2>")
        if any(i["price"] is None for i in items):
            out.append('<p>Details still needed. <a href="/?tab=stage&amp;cat='+quote(cat,safe="")+'">Complete products</a></p>')
        else:
            out.append(f'<textarea id="ad{n}" readonly rows="18">'+esc(render_listing(c,cat,items,day))+'</textarea><button type="button" onclick="copyAd(this.previousElementSibling.id)">Copy advertisement</button> <a href="/?tab=review&amp;cat='+quote(cat,safe="")+'">Review and save dated listing</a>')
        out.append("</section>")
    out.append("<script>async function copyAd(id){let t=document.getElementById(id);try{await navigator.clipboard.writeText(t.value)}catch(e){t.select();document.execCommand('copy')}}</script>")
    return "".join(out)
def products_page(c,q,sort):
    orders={"az":"scan COLLATE NOCASE","za":"scan COLLATE NOCASE DESC","price":"price ASC","price_desc":"price DESC","date":"created_at DESC"}
    order=orders.get(sort,orders["az"])
    out=['<h1>Product library</h1><p><a href="/?tab=product">Add new product</a></p><form method="get"><input type="hidden" name="tab" value="products"><label>Search</label>'+inp("q",q)+'<label>Sort</label><select name="sort">']
    for k,label in [("az","Scan A–Z"),("za","Scan Z–A"),("price","Price low to high"),("price_desc","Price high to low"),("date","Date added")]:
        out.append(f'<option value="{k}" {"selected" if k==sort else ""}>{label}</option>')
    out.append('</select><button>Apply</button></form><div class="table-wrap"><table><tr><th>Scan</th><th>Price</th><th>Description</th><th>Date added</th><th></th></tr>')
    for r in c.execute("SELECT * FROM products WHERE scan LIKE ? OR description LIKE ? ORDER BY "+order,("%"+q+"%","%"+q+"%")):
        out.append('<tr><td>'+esc(r["scan"])+'</td><td>'+esc(money(r["price"]))+'</td><td>'+esc(r["description"])+'</td><td>'+esc((r["created_at"] or "")[:10] or "Unknown")+'</td><td><a href="/?tab=product&amp;scan='+quote(r["scan"],safe="")+'">Edit</a></td></tr>')
    out.append("</table></div>")
    return "".join(out)

import publishing
publishing.install(__import__(__name__))

if __name__=="__main__":
    init()
    host=os.environ.get("HOST","127.0.0.1")
    port=int(os.environ.get("PORT","8080"))
    print(f"Scan Listings listening on http://{host}:{port}",flush=True)
    ThreadingHTTPServer((host,port),Handler).serve_forever()



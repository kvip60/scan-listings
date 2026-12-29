"""Additive guided-publishing workspace for Scan Listings.

This module patches the existing single-file application at startup. It deliberately
keeps the legacy tables and rows intact; new data is stored in additive columns and
new tables so existing installations migrate in place.
"""
import io
import json
import mimetypes
import os
import re
import sqlite3
import uuid
import zipfile
from datetime import datetime, date
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from urllib.parse import quote, parse_qs, urlparse

CONDITIONS = ("New", "Used - Like New", "Used - Good", "Used - Fair")
CHECKLIST = (
    ("condition", "Condition selected"),
    ("title", "Title entered"),
    ("description", "Description entered"),
    ("tags", "Tags entered"),
    ("photos", "Photos added"),
    ("price", "Price entered"),
    ("reviewed", "Listing reviewed"),
    ("submitted", "Submitted on Kijiji"),
)
GLOBAL_FIELDS = (
    ("business_name", "Business name"),
    ("address", "Street address"),
    ("postal_code", "Postal code"),
    ("phone", "Phone"),
    ("hours", "Business hours"),
    ("kijiji_location", "Kijiji location"),
)
CATEGORY_FIELDS = (
    ("condition", "Default condition"),
    ("title_template", "Ad title template"),
    ("tags", "Tags (comma separated)"),
    ("kijiji_category", "Kijiji category"),
    ("kijiji_subcategory", "Kijiji subcategory"),
)

def install(app):
    original_init = app.init
    original_mutate = app.mutate
    original_get = app.Handler.do_GET
    original_post = app.Handler.do_POST
    original_layout = app.layout
    original_page = app.page

    app.PHOTOS_DIR = Path(os.environ.get("PHOTOS_DIR", str(app.ROOT / "photos")))
    app.PHOTOS_DIR.mkdir(parents=True, exist_ok=True)

    def ensure_column(c, table, name, declaration):
        present = {r[1] for r in c.execute("PRAGMA table_info(" + table + ")")}
        if name not in present:
            c.execute("ALTER TABLE " + table + " ADD COLUMN " + name + " " + declaration)

    def init():
        # Preserve a byte-for-byte SQLite backup before the first publishing schema change.
        migration_backup = app.ROOT / "listings.pre-publish-migration.sqlite"
        if app.DB.exists() and not migration_backup.exists():
            try:
                with sqlite3.connect(app.DB) as check:
                    has_listings = check.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='listings'"
                    ).fetchone()
                    has_new_column = has_listings and "title" in {
                        row[1] for row in check.execute("PRAGMA table_info(listings)")
                    }
                if has_listings and not has_new_column:
                    with app.closing(app.connect()) as source, sqlite3.connect(migration_backup) as target:
                        source.backup(target)
            except sqlite3.Error:
                raise RuntimeError("Could not create the pre-migration database backup; migration was stopped.")
        original_init()
        with app.closing(app.connect()) as c, c:
            for name, decl in (
                ("title", "TEXT NOT NULL DEFAULT ''"),
                ("condition", "TEXT NOT NULL DEFAULT 'Used - Good'"),
                ("tags", "TEXT NOT NULL DEFAULT ''"),
                ("price", "INTEGER"),
                ("photos", "TEXT NOT NULL DEFAULT '[]'"),
                ("settings_snapshot", "TEXT NOT NULL DEFAULT '{}'"),
                ("approved_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                ensure_column(c, "listings", name, decl)
            c.executescript("""
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS photo_library (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL UNIQUE,
                    original_name TEXT NOT NULL,
                    categories TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS publish_progress (
                    listing_id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'ready',
                    checklist TEXT NOT NULL DEFAULT '{}',
                    kijiji_url TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(listing_id) REFERENCES listings(id) ON DELETE CASCADE
                );
            """)
            defaults = {
                "business": {
                    "business_name": "Wintronic Computers Plus",
                    "address": "572 Niagara St",
                    "postal_code": "L3C 6T8",
                    "phone": "905-734-6500",
                    "hours": "10:30-6:30, Monday to Friday",
                    "kijiji_location": "Welland, Ontario",
                    "sold_by": "Business",
                    "curbside_pickup": "N",
                    "cashless_payment": "Y",
                }
            }
            for key, value in defaults.items():
                c.execute("INSERT OR IGNORE INTO app_settings(key,value) VALUES(?,?)",
                          (key, json.dumps(value)))
            for cat in app.CATS:
                value = {
                    "condition": "Used - Good",
                    "title_template": "{category} Computers for Sale",
                    "tags": "computer, laptop, desktop",
                    "kijiji_category": "",
                    "kijiji_subcategory": "",
                }
                c.execute("INSERT OR IGNORE INTO app_settings(key,value) VALUES(?,?)",
                          ("category:" + cat, json.dumps(value)))
            now = datetime.now().isoformat(timespec="seconds")
            c.execute("""INSERT OR IGNORE INTO publish_progress
                (listing_id,status,checklist,kijiji_url,published_at,updated_at)
                SELECT id,'ready','{}','','',? FROM listings""", (now,))

    def read_setting(c, key, default):
        row = c.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def save_setting(c, key, value):
        c.execute("INSERT INTO app_settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))

    def global_defaults(c):
        return read_setting(c, "business", {})

    def category_defaults(c, cat):
        return read_setting(c, "category:" + cat, {})

    def get_photos(c, cat=None):
        result = []
        for row in c.execute("SELECT * FROM photo_library ORDER BY uploaded_at DESC,id DESC"):
            categories = json.loads(row["categories"])
            if cat is None or cat in categories:
                item = dict(row)
                item["categories_list"] = categories
                result.append(item)
        return result

    def photo_html(app, photo, compact=False):
        fn = quote(photo["filename"])
        cats = ", ".join(photo.get("categories_list", []))
        return (
            '<div class="photo-card"><a href="/photos/' + fn + '" target="_blank">'
            '<img src="/photos/' + fn + '" alt="' + app.esc(photo["original_name"]) +
            '" loading="lazy"></a><div><strong>' + app.esc(photo["original_name"]) +
            '</strong><small>' + app.esc(cats) + '</small></div></div>'
        )

    def settings_page(c):
        g = global_defaults(c)
        out = ['<h1>Application settings</h1><p>These settings are stored in SQLite and are separate from Docker deployment settings.</p>']
        out.append('<form method="post" action="/"><input type="hidden" name="action" value="settings_save">')
        out.append('<h2>Business information and shared Kijiji defaults</h2>')
        for key, label in GLOBAL_FIELDS:
            out.append('<label>' + label + '</label><input name="global_' + key +
                       '" value="' + app.esc(g.get(key, "")) + '">')
        for key, label, opts in (
            ("sold_by", "Sold by", ("Business", "Individual")),
            ("curbside_pickup", "Offers curbside pickup", ("N", "Y")),
            ("cashless_payment", "Offers cashless payment", ("N", "Y")),
        ):
            out.append('<label>' + label + '</label><select name="global_' + key + '">')
            for opt in opts:
                out.append('<option value="' + opt + '"' +
                           (' selected' if g.get(key, "Business" if key=="sold_by" else "N") == opt else '') +
                           '>' + opt + '</option>')
            out.append('</select>')
        out.append('<h2 id="kijiji-defaults">Advertisement defaults by category</h2>')
        for cat in app.CATS:
            cfg = category_defaults(c, cat)
            out.append('<section><h3>' + app.esc(cat) + '</h3>')
            for key, label in CATEGORY_FIELDS:
                value = cfg.get(key, "")
                if key == "condition":
                    out.append('<label>' + label + '</label><select name="cat_' + str(app.CATS.index(cat)) + '_' + key + '">')
                    for opt in CONDITIONS:
                        out.append('<option' + (' selected' if value == opt else '') + '>' + opt + '</option>')
                    out.append('</select>')
                else:
                    out.append('<label>' + label + '</label><input name="cat_' +
                               str(app.CATS.index(cat)) + '_' + key + '" value="' + app.esc(value) + '">')
            out.append('</section>')
        out.append('<p>Title template placeholders: {category}, {date}, {lowest_price}. Price is calculated as the lowest product price in the ad.</p>')
        out.append('<button>Save settings</button></form>')
        out.append('<h2>Data Management</h2><div id="data-management">')
        out.append('<section><h3>CSV Import</h3>' + original_page(c, "import", "", "") + '</section>')
        out.append('<section><h3>Backup and Restore</h3>' + original_page(c, "backup", "", "") + '</section></div>')
        out.append('<h2>System paths</h2><p>Database: <code>' + app.esc(app.DB) +
                   '</code><br>Photo storage: <code>' + app.esc(app.PHOTOS_DIR) +
                   '</code><br>These paths are controlled by Docker environment variables and mounts.</p>')
        return "".join(out)

    def photos_page(c):
        out = ['<h1>Photo library</h1><p>Upload reusable category photos. Files are stored on persistent server storage and can be reused for weekly renewals.</p>']
        out.append('<section><h2>Upload photos</h2><form method="post" action="/photo-upload" enctype="multipart/form-data">')
        out.append('''<label for="photo-files">Image files (JPEG, PNG or WebP; up to 15 MB each)</label>
<div id="photo-dropzone" class="upload-dropzone" tabindex="0" role="button" aria-controls="photo-files" aria-label="Choose or drop image files">
  <strong>Drop images here</strong><span>or click to browse · multiple files supported</span>
  <input id="photo-files" class="upload-file-input" type="file" name="photos" accept="image/jpeg,image/png,image/webp" multiple required>
</div>
<p id="photo-upload-feedback" class="upload-feedback" aria-live="polite">No files selected.</p>
<div id="photo-previews" class="photo-preview-grid" aria-live="polite"></div>''')
        out.append('<label>Assign to categories</label><div class="check-grid">')
        for cat in app.CATS:
            out.append('<label class="check"><input type="checkbox" name="categories" value="' +
                       app.esc(cat) + '"> ' + app.esc(cat) + '</label>')
        out.append('</div><button id="photo-upload-submit">Upload selected photos</button></form></section>')
        out.append("""
<style>
.upload-dropzone{position:relative;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;min-height:112px;margin:10px 0;padding:18px;border:2px dashed var(--border,#888);border-radius:10px;text-align:center;cursor:pointer;background:var(--panel,#f7f7f7)}
.upload-dropzone strong{font-size:1.05rem}.upload-dropzone span,.upload-feedback{font-size:.9rem;opacity:.8}
.upload-dropzone.is-dragging{border-color:var(--accent,#2878c8);background:var(--accent-bg,#eaf3ff)}
.upload-file-input{position:absolute;width:1px;height:1px;opacity:0;overflow:hidden}
.photo-preview-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin:12px 0 18px}
.photo-preview{min-width:0;border:1px solid var(--border,#ccc);border-radius:8px;padding:8px;background:var(--panel,#fff)}
.photo-preview img{display:block;width:100%;height:112px;object-fit:contain;border-radius:5px;background:#eee}
.photo-preview strong{display:block;margin-top:6px;font-size:.85rem;overflow-wrap:anywhere}
.photo-preview small{display:block;opacity:.75}.photo-preview button{margin-top:7px}
@media(max-width:600px){.photo-preview-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
<script>
(()=>{
 const form=document.querySelector('form[action="/photo-upload"]');
 if(!form)return;
 const input=document.getElementById('photo-files');
 const zone=document.getElementById('photo-dropzone');
 const previews=document.getElementById('photo-previews');
 const feedback=document.getElementById('photo-upload-feedback');
 const submit=document.getElementById('photo-upload-submit');
 const maxBytes=15*1024*1024;
 const allowed=new Set(['image/jpeg','image/png','image/webp']);
 let files=[];
 let urls=[];
 const sizeText=n=>n<1024*1024?(n/1024).toFixed(0)+' KB':(n/1024/1024).toFixed(1)+' MB';
 function syncInput(){
   const transfer=new DataTransfer();
   files.forEach(file=>transfer.items.add(file));
   input.files=transfer.files;
 }
 function render(){
   urls.forEach(url=>URL.revokeObjectURL(url));urls=[];
   previews.replaceChildren();
   files.forEach((file,index)=>{
     const url=URL.createObjectURL(file);urls.push(url);
     const card=document.createElement('div');card.className='photo-preview';
     const img=document.createElement('img');img.src=url;img.alt='Preview of '+file.name;
     const name=document.createElement('strong');name.textContent=file.name;
     const size=document.createElement('small');size.textContent=sizeText(file.size);
     const remove=document.createElement('button');remove.type='button';remove.textContent='Remove';
     remove.setAttribute('aria-label','Remove '+file.name);
     remove.addEventListener('click',()=>{files.splice(index,1);syncInput();render();});
     card.append(img,name,size,remove);previews.append(card);
   });
   feedback.textContent=files.length?files.length+' image(s) selected · '+sizeText(files.reduce((n,f)=>n+f.size,0))+' total.':'No files selected.';
   input.required=files.length===0;
   submit.disabled=files.length===0;
 }
 function addFiles(list){
   const rejected=[];
   for(const file of Array.from(list)){
     if(!allowed.has(file.type)||! /\.(jpe?g|png|webp)$/i.test(file.name)){rejected.push(file.name+' (unsupported type)');continue;}
     if(file.size>maxBytes){rejected.push(file.name+' (over 15 MB)');continue;}
     if(!files.some(f=>f.name===file.name&&f.size===file.size&&f.lastModified===file.lastModified))files.push(file);
   }
   syncInput();render();
   if(rejected.length)feedback.textContent+=' Rejected: '+rejected.join(', ')+'.';
 }
 input.addEventListener('change',()=>addFiles(input.files));
 zone.addEventListener('click',e=>{if(e.target!==input)input.click();});
 zone.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();input.click();}});
 ['dragenter','dragover'].forEach(type=>zone.addEventListener(type,e=>{e.preventDefault();zone.classList.add('is-dragging');}));
 ['dragleave','drop'].forEach(type=>zone.addEventListener(type,e=>{e.preventDefault();zone.classList.remove('is-dragging');}));
 zone.addEventListener('drop',e=>addFiles(e.dataTransfer.files));
 form.addEventListener('submit',e=>{
   syncInput();
   if(!files.length){e.preventDefault();feedback.textContent='Choose at least one image before uploading.';return;}
   submit.disabled=true;submit.textContent='Uploading…';
 });
 render();
})();
</script>""")
        for cat in app.CATS:
            photos = get_photos(c, cat)
            out.append('<section><h2>' + app.esc(cat) + '</h2>')
            out.append('<p>' + str(len(photos)) + ' reusable photo(s)</p>')
            if photos:
                out.append('<div class="photo-grid">' + "".join(photo_html(app, p) for p in photos) + '</div>')
            else:
                out.append('<p>No photos assigned to this category yet.</p>')
            out.append('</section>')
        return "".join(out)

    def publish_page(c):
        out = ['<h1>Ready to Publish</h1><p>Review approved advertisement snapshots and complete each Kijiji listing manually. Publishing is guided; this app does not submit listings to Kijiji.</p>']
        out.append('<p><a target="_blank" rel="noopener" href="https://www.kijiji.ca/p-post-ad.html">Open Kijiji in a new tab</a></p>')
        rows = c.execute("""SELECT l.id,l.day,l.category,l.title,p.status,p.kijiji_url,p.updated_at
            FROM listings l LEFT JOIN publish_progress p ON p.listing_id=l.id
            ORDER BY l.id DESC""").fetchall()
        if not rows:
            out.append('<p>No saved advertisements yet. Generate an ad in Scan Mode first.</p>')
        for r in rows:
            status = r["status"] or "ready"
            label = {"ready":"Ready to publish","in_progress":"In progress","published":"Published"}.get(status,status)
            out.append('<section><h2>' + app.esc(r["category"]) + ' · ' + app.esc(r["day"]) + '</h2>')
            out.append('<p><strong>' + app.esc(r["title"] or "Legacy saved advertisement") +
                       '</strong> · ' + app.esc(label) + '</p>')
            if r["kijiji_url"]:
                out.append('<p><a target="_blank" rel="noopener" href="' +
                           app.esc(r["kijiji_url"]) + '">Open saved Kijiji listing</a></p>')
            out.append('<a href="/?tab=guided&amp;id=' + str(r["id"]) + '">Open guided publishing workspace</a></section>')
        return "".join(out)

    def publishing_history_page(c):
        out = ['<h1>Publishing History</h1><p>Advertisements confirmed as published on Kijiji.</p>']
        rows = c.execute("""SELECT l.id,l.day,l.category,l.title,p.kijiji_url,p.published_at
            FROM listings l JOIN publish_progress p ON p.listing_id=l.id
            WHERE p.status='published' ORDER BY p.published_at DESC,l.id DESC""").fetchall()
        if not rows:
            out.append('<p>No published advertisements have been recorded yet.</p>')
        for r in rows:
            out.append('<section><h2>' + app.esc(r["category"]) + ' · ' + app.esc(r["day"]) + '</h2>')
            out.append('<p><strong>' + app.esc(r["title"] or "Saved advertisement") + '</strong></p>')
            out.append('<p>Published: ' + app.esc(r["published_at"] or "Date not recorded") + '</p>')
            if r["kijiji_url"]:
                out.append('<p><a target="_blank" rel="noopener" href="' + app.esc(r["kijiji_url"]) + '">Open Kijiji listing</a></p>')
            out.append('<a href="/?tab=guided&amp;id=' + str(r["id"]) + '">View saved ad and progress</a></section>')
        return "".join(out)

    def guided_page(c, listing_id):
        listing = c.execute("SELECT * FROM listings WHERE id=?", (listing_id,)).fetchone()
        if not listing:
            raise ValueError("Advertisement snapshot not found.")
        progress = c.execute("SELECT * FROM publish_progress WHERE listing_id=?", (listing_id,)).fetchone()
        if not progress:
            now = datetime.now().isoformat(timespec="seconds")
            c.execute("INSERT OR IGNORE INTO publish_progress(listing_id,updated_at) VALUES(?,?)",
                      (listing_id, now))
            progress = c.execute("SELECT * FROM publish_progress WHERE listing_id=?", (listing_id,)).fetchone()
        checklist = json.loads(progress["checklist"] or "{}")
        photos = json.loads(listing["photos"] or "[]")
        snapshot_settings = json.loads(listing["settings_snapshot"] or "{}")
        out = ['<h1>Guided publishing</h1><p>' + app.esc(listing["category"]) + ' · ' +
               app.esc(listing["day"]) + '</p><p><a href="/?tab=publish">Back to Publish Mode</a></p>']
        out.append('<section><h2>Approved ad snapshot</h2><p>These values are frozen for this saved advertisement. Later edits to products, templates, settings, or the photo library will not change this snapshot.</p>')
        fields = [
            ("Condition", listing["condition"], "condition"),
            ("Ad title", listing["title"], "title"),
            ("Description", listing["body"], "description"),
            ("Tags", listing["tags"], "tags"),
            ("Price", app.money(listing["price"] if listing["price"] is not None else 0), "price"),
        ]
        for label, value, key in fields:
            out.append('<div class="copy-field"><label>' + label + '</label><textarea id="copy_' + key +
                       '" readonly rows="' + ("12" if key=="description" else "2") + '">' +
                       app.esc(value) + '</textarea><button type="button" onclick="copyField(\'copy_' +
                       key + '\')">Copy ' + label + '</button></div>')
        out.append('<h3>Selected photos (' + str(len(photos)) + ')</h3>')
        if photos:
            out.append('<div class="photo-grid">')
            for p in photos:
                out.append('<div class="photo-card"><a href="/photos/' + quote(p["filename"]) +
                           '" target="_blank"><img src="/photos/' + quote(p["filename"]) +
                           '" alt="' + app.esc(p.get("original_name","Ad photo")) + '"></a><small>' +
                           app.esc(p.get("original_name","")) + '</small><a href="/photos/' +
                           quote(p["filename"]) + '" download>Open/download photo</a></div>')
            out.append('</div>')
        else:
            out.append('<p>No photos were selected for this snapshot.</p>')
        out.append('</section>')
        out.append('<section><h2>Shared Kijiji defaults captured at approval</h2><dl>')
        for k, v in snapshot_settings.get("business", {}).items():
            out.append('<dt>' + app.esc(k.replace("_"," ").title()) + '</dt><dd>' + app.esc(v) + '</dd>')
        for k, v in snapshot_settings.get("category", {}).items():
            out.append('<dt>' + app.esc(k.replace("_"," ").title()) + '</dt><dd>' + app.esc(v) + '</dd>')
        out.append('</dl></section>')
        out.append('<section><h2>Publishing checklist</h2><form method="post" action="/">')
        out.append('<input type="hidden" name="action" value="guided_update"><input type="hidden" name="listing_id" value="' + str(listing_id) + '">')
        for key, label in CHECKLIST:
            out.append('<label class="check"><input type="checkbox" name="check_' + key +
                       '" value="1"' + (' checked' if checklist.get(key) else '') + '> ' + label + '</label>')
        out.append('<label>Kijiji listing URL (paste after you publish)</label><input type="url" name="kijiji_url" value="' +
                   app.esc(progress["kijiji_url"]) + '" placeholder="https://www.kijiji.ca/...">')
        out.append('<button>Save publishing progress</button></form>')
        out.append('<p><a target="_blank" rel="noopener" href="https://www.kijiji.ca/p-post-ad.html">Open Kijiji posting page in a separate tab</a></p></section>')
        out.append('<script>async function copyField(id){const e=document.getElementById(id);try{await navigator.clipboard.writeText(e.value)}catch(x){e.select();document.execCommand("copy")}}</script>')
        return "".join(out)

    def generate_ad(c, d):
        cat = d.get("cat", "")
        if cat not in app.CATS:
            raise ValueError("Invalid category.")
        day = date.fromisoformat(d.get("day", date.today().isoformat())).isoformat()
        items, _ = app.snapshot(c, cat)
        if not items or any(i["price"] is None for i in items):
            raise ValueError("Complete all product details before generating an advertisement.")
        cfg = category_defaults(c, cat)
        business = global_defaults(c)
        condition = d.get("condition") or cfg.get("condition", "Used - Good")
        if condition not in CONDITIONS:
            raise ValueError("Select a valid condition.")
        lowest = min(i["price"] for i in items)
        title_template = cfg.get("title_template", "{category} Computers for Sale")
        title = d.get("title", "").strip() or title_template.replace("{category}", cat).replace("{date}", day).replace("{lowest_price}", app.money(lowest))
        title = title.strip()
        if not title:
            raise ValueError("Ad title cannot be empty.")
        tags = d.get("tags", cfg.get("tags", "")).strip()
        selected_ids = []
        raw_ids = d.get("photo_ids", "")
        if isinstance(raw_ids, str):
            raw_ids = raw_ids.split(",")
        for raw in raw_ids:
            if str(raw).isdigit():
                selected_ids.append(int(raw))
        selected = []
        for pid in selected_ids:
            p = c.execute("SELECT * FROM photo_library WHERE id=?", (pid,)).fetchone()
            if p and cat in json.loads(p["categories"]):
                selected.append({
                    "id": p["id"], "filename": p["filename"],
                    "original_name": p["original_name"],
                })
        selected.sort(key=lambda p: (int(d.get("photo_order_" + str(p["id"]), str(p["id"]))) if str(d.get("photo_order_" + str(p["id"]), str(p["id"]))).isdigit() else p["id"], p["id"]))
        body = app.render_listing(c, cat, items, day)
        comments_row = c.execute("SELECT comments FROM templates WHERE category=?", (cat,)).fetchone()
        comments = comments_row[0] if comments_row else ""
        comments += ("\n" if comments and d.get("comments") else "") + d.get("comments", "")
        settings_snapshot = {"business": business, "category": cfg}
        now = datetime.now().isoformat(timespec="seconds")
        cur = c.execute("""INSERT INTO listings
            (day,category,body,comments,items,title,condition,tags,price,photos,settings_snapshot,approved_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (day, cat, body, comments, json.dumps(items, ensure_ascii=False), title,
             condition, tags, lowest, json.dumps(selected, ensure_ascii=False),
             json.dumps(settings_snapshot, ensure_ascii=False), now))
        c.execute("INSERT INTO publish_progress(listing_id,status,checklist,kijiji_url,published_at,updated_at) "
                  "VALUES(?,'ready','{}','','',?)", (cur.lastrowid, now))
        return "/?tab=guided&id=" + str(cur.lastrowid)

    def mutate(c, d):
        action = d.get("action")
        if action == "generate_ad":
            return generate_ad(c, d)
        if action == "settings_save":
            business = global_defaults(c)
            for key, _ in GLOBAL_FIELDS:
                business[key] = d.get("global_" + key, "").strip()
            for key, default in (("sold_by", "Business"), ("curbside_pickup", "N"), ("cashless_payment", "Y")):
                value = d.get("global_" + key, default)
                if value not in (("Business", "Individual") if key == "sold_by" else ("N", "Y")):
                    raise ValueError("Invalid value for " + key.replace("_", " ") + ".")
                business[key] = value
            save_setting(c, "business", business)
            for i, cat in enumerate(app.CATS):
                cfg = category_defaults(c, cat)
                for key, _ in CATEGORY_FIELDS:
                    field_name = "cat_" + str(i) + "_" + key
                    if field_name in d:
                        cfg[key] = d[field_name].strip()
                if cfg["condition"] not in CONDITIONS:
                    raise ValueError("Invalid condition for " + cat + ".")
                save_setting(c, "category:" + cat, cfg)
            return "/?tab=settings&msg=" + quote("Settings saved.")
        if action == "guided_update":
            listing_id = int(d.get("listing_id", "0"))
            if not c.execute("SELECT 1 FROM listings WHERE id=?", (listing_id,)).fetchone():
                raise ValueError("Advertisement snapshot not found.")
            url = d.get("kijiji_url", "").strip()
            if url and (urlparse(url).scheme != "https" or not ((urlparse(url).hostname or "").lower() == "kijiji.ca" or (urlparse(url).hostname or "").lower().endswith(".kijiji.ca"))):
                raise ValueError("Enter a valid HTTPS Kijiji listing URL.")
            checklist = {key: d.get("check_" + key) == "1" for key, _ in CHECKLIST}
            status = "published" if url else "in_progress" if any(checklist.values()) else "ready"
            now = datetime.now().isoformat(timespec="seconds")
            c.execute("""INSERT INTO publish_progress(listing_id,status,checklist,kijiji_url,published_at,updated_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(listing_id) DO UPDATE SET
                status=excluded.status,checklist=excluded.checklist,kijiji_url=excluded.kijiji_url,
                published_at=CASE WHEN excluded.kijiji_url<>'' THEN excluded.published_at ELSE publish_progress.published_at END,
                updated_at=excluded.updated_at""",
                (listing_id, status, json.dumps(checklist), url,
                 now if url else "", now))
            return "/?tab=guided&id=" + str(listing_id) + "&msg=" + quote("Publishing progress saved.")
        return original_mutate(c, d)


    def page(c, tab, cat, msg):
        content = original_page(c, tab, cat, msg)
        if tab != "review" or not cat:
            return content
        cfg = category_defaults(c, cat)
        photos = get_photos(c, cat)
        controls = ['<label>Condition</label><select name="condition">']
        for value in CONDITIONS:
            controls.append('<option' + (' selected' if value == cfg.get("condition", "Used - Good") else '') + '>' + value + '</option>')
        controls.append('</select>')
        title_default = cfg.get("title_template", "{category} Computers for Sale")
        items, _ = app.snapshot(c, cat)
        lowest_text = app.money(min(i["price"] for i in items)) if items and all(i["price"] is not None for i in items) else ""
        title_default = title_default.replace("{category}", cat).replace("{date}", date.today().isoformat()).replace("{lowest_price}", lowest_text)
        controls.append('<label>Ad title</label><input name="title" value="' + app.esc(title_default) + '">')
        controls.append('<label>Tags</label><input name="tags" value="' + app.esc(cfg.get("tags", "")) + '">')
        controls.append('<h3>Photos for this advertisement</h3>')
        if photos:
            controls.append('<div class="photo-grid">')
            for photo in photos:
                controls.append('<label class="photo-card"><input type="checkbox" name="photo_ids" value="' + str(photo["id"]) + '" checked><img src="/photos/' + quote(photo["filename"]) + '" alt="' + app.esc(photo["original_name"]) + '"><small>' + app.esc(photo["original_name"]) + '</small><span>Order</span><input type="number" min="1" max="99" name="photo_order_' + str(photo["id"]) + '" value="' + str(len(controls)) + '"></label>')
            controls.append('</div>')
        else:
            controls.append('<p>No photos assigned. Add them in the Photo Library.</p>')
        content = content.replace('value="publish"', 'value="generate_ad"')
        marker = '<button>Save dated listing</button>'
        content = content.replace(marker, ''.join(controls) + marker.replace('Save dated listing', 'Approve and save advertisement'))
        return content

    def new_layout(content, msg, tab="weekly"):
        base = original_layout(content, msg, tab)
        photo_form = '<form method="post" action="/photo-upload" enctype="multipart/form-data">'
        base = base.replace(photo_form, photo_form + '<input type="hidden" name="token" value="' + app.TOKEN + '">')
        if 'tab=backup' in content or 'Restore database' in content:
            base = base.replace('accept=".sqlite,.db"', 'accept=".sqlite,.db,.zip"')
            base = base.replace('Download database backup', 'Download full database and photo backup')
            base = base.replace('This replaces all current data.', 'Restore a previous SQLite backup or a full ZIP backup containing the database and photos. This replaces current database data.')
        base = base.replace("main{max-width:1000px", "main{max-width:1500px")
        base = base.replace("</style>", """
        .nav-label{color:#9fc5df;font-size:12px;align-self:center;letter-spacing:.06em}
        .photo-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}
        .photo-card{border:1px solid #aab9ca;border-radius:8px;padding:8px;min-width:0}
        .photo-card img{width:100%;height:130px;object-fit:contain;background:#f1f4f7}
        .photo-card small{display:block;overflow-wrap:anywhere;margin:5px 0}
        .check-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:5px}
        .check{display:flex;align-items:center;gap:8px}.check input{width:auto}
        .copy-field{margin:14px 0}.copy-field textarea{font-family:ui-monospace,monospace!important}
        dt{font-weight:600;margin-top:8px}dd{margin-left:0}
        @media(min-width:1000px){.copy-field textarea#copy_description{min-height:260px}}
        </style>""")
        return base

    def parse_multipart(raw, content_type):
        message = BytesParser(policy=default).parsebytes(
            ("Content-Type: " + content_type + "\r\nMIME-Version: 1.0\r\n\r\n").encode() + raw)
        fields = {}
        files = []
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            payload = part.get_payload(decode=True) or b""
            filename = part.get_filename()
            if filename:
                files.append((name, filename, payload, part.get_content_type()))
            elif name:
                fields.setdefault(name, []).append(payload.decode("utf-8", "replace"))
        return fields, files

    def photo_upload(handler, raw):
        fields, files = parse_multipart(raw, handler.headers.get("Content-Type", ""))
        token = (fields.get("token") or [""])[-1]
        if not __import__("secrets").compare_digest(token, app.TOKEN):
            raise ValueError("Invalid form token. Reload the page.")
        categories = list(dict.fromkeys(x for x in fields.get("categories", []) if x in app.CATS))
        if not categories:
            raise ValueError("Assign each upload to at least one category.")
        image_files = [f for f in files if f[0] == "photos" and f[2]]
        if not image_files:
            raise ValueError("Choose at least one image.")
        saved = 0
        with app.closing(app.connect()) as c, c:
            for _, original_name, data, _ in image_files:
                if len(data) > 15 * 1024 * 1024:
                    raise ValueError("Each image must be 15 MB or smaller.")
                if data.startswith(b"\xff\xd8\xff"):
                    ext = ".jpg"
                elif data.startswith(b"\x89PNG\r\n\x1a\n"):
                    ext = ".png"
                elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                    ext = ".webp"
                else:
                    raise ValueError("Only valid JPEG, PNG, and WebP images are accepted.")
                filename = uuid.uuid4().hex + ext
                target = app.PHOTOS_DIR / filename
                target.write_bytes(data)
                c.execute("INSERT INTO photo_library(filename,original_name,categories,uploaded_at) VALUES(?,?,?,?)",
                          (filename, Path(original_name).name[:255], json.dumps(categories),
                           datetime.now().isoformat(timespec="seconds")))
                saved += 1
        return saved

    def backup_zip(handler):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            with __import__("tempfile").TemporaryDirectory() as tmp:
                dbcopy = Path(tmp) / "listings.sqlite"
                with app.closing(app.connect()) as src, app.closing(sqlite3.connect(dbcopy)) as dst:
                    src.backup(dst)
                z.write(dbcopy, "data/listings.sqlite")
            if app.PHOTOS_DIR.exists():
                for path in app.PHOTOS_DIR.iterdir():
                    if path.is_file() and path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                        z.write(path, "photos/" + path.name)
        data = buffer.getvalue()
        handler.send(200, data, "application/zip", {
            "Content-Disposition": 'attachment; filename="scan-listings-backup-' +
                                  date.today().isoformat() + '.zip"'})

    def restore_legacy_sqlite(handler, raw):
        fields, files = parse_multipart(raw, handler.headers.get("Content-Type", ""))
        if (fields.get("token") or [""])[-1] != app.TOKEN or "confirm" not in fields:
            raise ValueError("Restore confirmation required.")
        data = next((f[2] for f in files if f[0] == "file"), b"")
        if not data.startswith(b"SQLite format 3\x00"):
            raise ValueError("Not a SQLite database or supported ZIP backup.")
        with __import__("tempfile").TemporaryDirectory() as tmp:
            dbfile = Path(tmp) / "restore.sqlite"
            dbfile.write_bytes(data)
            with sqlite3.connect(dbfile) as src:
                if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Database integrity check failed.")
                for table in ("products", "templates", "listings", "drafts"):
                    src.execute("SELECT * FROM " + table + " LIMIT 1")
                with app.closing(app.connect()) as dst:
                    src.backup(dst)
        app.init()
        return True

    def restore_zip(handler, raw):
        fields, files = parse_multipart(raw, handler.headers.get("Content-Type", ""))
        if (fields.get("token") or [""])[-1] != app.TOKEN or "confirm" not in fields:
            raise ValueError("Restore confirmation required.")
        data = next((f[2] for f in files if f[0] == "file"), b"")
        if not data.startswith(b"PK"):
            return False
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            db_name = "data/listings.sqlite"
            if db_name not in names:
                raise ValueError("Backup archive does not contain data/listings.sqlite.")
            dbdata = z.read(db_name)
            if not dbdata.startswith(b"SQLite format 3\x00"):
                raise ValueError("Backup database is invalid.")
            with __import__("tempfile").TemporaryDirectory() as tmp:
                dbfile = Path(tmp) / "restore.sqlite"
                dbfile.write_bytes(dbdata)
                with sqlite3.connect(dbfile) as src:
                    if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise ValueError("Database integrity check failed.")
                    for table in ("products", "templates", "listings", "drafts"):
                        src.execute("SELECT * FROM " + table + " LIMIT 1")
                    with app.closing(app.connect()) as dst:
                        src.backup(dst)
            app.PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
            for name in names:
                if not name.startswith("photos/") or name.endswith("/"):
                    continue
                filename = Path(name).name
                if not filename or Path(filename).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                    continue
                (app.PHOTOS_DIR / filename).write_bytes(z.read(name))
        return True

    def do_get(self):
        parsed = urlparse(self.path)
        if parsed.path == "/backup":
            return backup_zip(self)
        if parsed.path.startswith("/photos/"):
            filename = Path(parsed.path.removeprefix("/photos/")).name
            if filename != parsed.path.removeprefix("/photos/"):
                return self.send(404, b"Not found", "text/plain")
            path = app.PHOTOS_DIR / filename
            if not path.is_file():
                return self.send(404, b"Not found", "text/plain")
            typ = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            return self.send(200, path.read_bytes(), typ, {"Content-Disposition": "inline"})
        q = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        tab = q.get("tab", "")
        if tab in ("settings", "kijiji_defaults", "photos", "publish", "guided", "publishing_history"):
            try:
                with app.closing(app.connect()) as c:
                    if tab in ("settings", "kijiji_defaults"):
                        content = settings_page(c)
                    elif tab == "photos":
                        content = photos_page(c)
                    elif tab == "publish":
                        content = publish_page(c)
                    elif tab == "publishing_history":
                        content = publishing_history_page(c)
                    else:
                        content = guided_page(c, int(q.get("id", "0")))
                msg = q.get("msg", "")
                return self.send(200, app.secured(new_layout(content, msg, tab)).encode())
            except Exception as e:
                return self.send(400, new_layout("<h1>Unable to open page</h1><p>" +
                                                  app.esc(e) + "</p>", "", tab).encode())
        return original_get(self)

    def do_post(self):
        if self.path in ("/photo-upload", "/restore"):
            try:
                size = int(self.headers.get("Content-Length", "0"))
                limit = int(os.environ.get("MAX_REQUEST_BYTES", str(32 * 1024 * 1024)))
                if size > limit:
                    raise ValueError("Upload exceeds the configured request limit.")
                raw = self.rfile.read(size)
                if self.path == "/photo-upload":
                    count = photo_upload(self, raw)
                    target = "/?tab=photos&msg=" + quote(str(count) + " photo(s) uploaded.")
                else:
                    if restore_zip(self, raw):
                        app.init()
                        target = "/?tab=backup&msg=" + quote("Database and photo backup restored.")
                    else:
                        restore_legacy_sqlite(self, raw)
                        target = "/?tab=backup&msg=" + quote("Database restored.")
                self.send_response(303)
                self.send_header("Location", target)
                self.end_headers()
            except Exception as e:
                self.send(400, new_layout("<h1>Could not complete request</h1><p>" +
                                          app.esc(e) + "</p>", "", "photos" if self.path == "/photo-upload" else "settings").encode())
            return
        return original_post(self)

    app.init = init
    app.mutate = mutate
    app.layout = new_layout
    app.page = page
    app.Handler.do_GET = do_get
    app.Handler.do_POST = do_post

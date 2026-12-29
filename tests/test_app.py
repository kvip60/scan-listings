import os, tempfile, unittest, sys
from pathlib import Path
tmp=tempfile.TemporaryDirectory()
os.environ["DATA_DIR"]=tmp.name
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
class ScanListingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): app.init()
    def test_inference(self):
        f=app.inferred("DELL-7080-i5-10th-16G-256SD")
        self.assertEqual(f["RAM"],"16GB")
        self.assertEqual(f["StorageType"],"SSD")
        self.assertIn("10th gen",app.description_from(f))
    def test_weekly(self):
        with app.closing(app.connect()) as c, c:
            app.mutate(c,{"action":"allscans","scans_0":"TEST-001"})
            items,_=app.snapshot(c,"Refurbished Laptops")
            self.assertEqual(items[0]["status"],"Unknown")
    def test_prices(self):
        self.assertEqual(app.cents("$449.99"),44999)
        with self.assertRaises(ValueError): app.cents("invalid")

    def test_publishing_schema_is_additive(self):
        with app.closing(app.connect()) as c:
            names={r[1] for r in c.execute("PRAGMA table_info(listings)")}
            self.assertTrue({"title","condition","tags","price","photos","settings_snapshot","approved_at"}.issubset(names))
            tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"app_settings","photo_library","publish_progress"}.issubset(tables))

    def test_generate_ad_freezes_fields_and_progress(self):
        cat="Refurbished Laptops"
        scan="TEST-PUBLISH-001"
        with app.closing(app.connect()) as c, c:
            c.execute("INSERT OR REPLACE INTO products(scan,price,description,fields,created_at) VALUES(?,?,?,?,?)",
                      (scan, 45999, "Dell Latitude / i5 / 16GB / 512GB SSD", "{}", "2026-01-01"))
            c.execute("INSERT OR REPLACE INTO drafts(category,scans) VALUES(?,?)", (cat, __import__("json").dumps([scan])))
            target=app.mutate(c, {"action":"generate_ad","cat":cat,"day":"2026-12-29",
                                  "title":"Approved laptop title","condition":"Used - Like New",
                                  "tags":"dell, laptop","photo_ids":""})
            listing_id=int(target.rsplit("=",1)[1])
            row=c.execute("SELECT * FROM listings WHERE id=?",(listing_id,)).fetchone()
            self.assertEqual(row["title"],"Approved laptop title")
            self.assertEqual(row["condition"],"Used - Like New")
            self.assertEqual(row["tags"],"dell, laptop")
            self.assertEqual(row["price"],45999)
            self.assertEqual(__import__("json").loads(row["items"])[0]["scan"],scan)
            progress=c.execute("SELECT status FROM publish_progress WHERE listing_id=?",(listing_id,)).fetchone()
            self.assertEqual(progress["status"],"ready")
            c.execute("UPDATE products SET price=1,description='Changed later' WHERE scan=?",(scan,))
            frozen=c.execute("SELECT title,body,price,items FROM listings WHERE id=?",(listing_id,)).fetchone()
            self.assertEqual(frozen["title"],"Approved laptop title")
            self.assertEqual(frozen["price"],45999)
            self.assertIn("Dell Latitude",frozen["body"])

    def test_settings_and_guided_progress(self):
        cat="Gaming Computers"
        with app.closing(app.connect()) as c, c:
            app.mutate(c, {"action":"settings_save","global_business_name":"Example Computers",
                           "global_address":"1 Main St","global_postal_code":"N0N 0N0",
                           "global_phone":"555-0100","global_hours":"Weekdays",
                           "global_kijiji_location":"Welland",
                           "global_sold_by":"Business","global_curbside_pickup":"N",
                           "global_cashless_payment":"Y",
                           "cat_4_condition":"New","cat_4_title_template":"{category}",
                           "cat_4_tags":"gaming, desktop","cat_4_kijiji_category":"Computers",
                           "cat_4_kijiji_subcategory":"Desktops"})
            cfg=c.execute("SELECT value FROM app_settings WHERE key=?",
                          ("category:"+cat,)).fetchone()
            self.assertIn('"condition": "New"',cfg["value"])
            c.execute("INSERT INTO listings(day,category,body,comments,items,title,condition,tags,price,photos,settings_snapshot,approved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("2026-12-29",cat,"Body","","[]","Title","New","gaming",100,"[]","{}","now"))
            listing_id=c.execute("SELECT last_insert_rowid()").fetchone()[0]
            app.mutate(c, {"action":"guided_update","listing_id":str(listing_id),
                           "check_condition":"1","check_title":"1","kijiji_url":"https://www.kijiji.ca/v-example"})
            progress=c.execute("SELECT status,kijiji_url FROM publish_progress WHERE listing_id=?",
                               (listing_id,)).fetchone()
            self.assertEqual(progress["status"],"published")
            self.assertEqual(progress["kijiji_url"],"https://www.kijiji.ca/v-example")

    def test_gaming_computer_flag_routes_laptops_and_desktops(self):
        laptop="TEST-GAMING-LAPTOP-001"
        desktop="TEST-GAMING-DESKTOP-001"
        regular="TEST-REGULAR-LAPTOP-001"
        with app.closing(app.connect()) as c, c:
            for scan,flag in ((laptop,"1"),(desktop,"1"),(regular,"0")):
                app.save_structured(c,{"p_scan":scan,"p_price":"499.99","p_Manufacturer":"Test",
                                       "p_Model":scan,"p_description":"Test computer","p_manual":"1",
                                       "p_is_gaming_computer":flag},"p_")
            c.execute("INSERT OR REPLACE INTO drafts(category,scans) VALUES(?,?)",
                      ("Refurbished Laptops",__import__("json").dumps([laptop,regular])))
            c.execute("INSERT OR REPLACE INTO drafts(category,scans) VALUES(?,?)",
                      ("New/Open Box Desktops",__import__("json").dumps([desktop])))
            c.execute("INSERT OR REPLACE INTO drafts(category,scans) VALUES(?,?)",
                      ("Gaming Computers",__import__("json").dumps([])))
            laptop_items,_=app.snapshot(c,"Refurbished Laptops")
            gaming_items,_=app.snapshot(c,"Gaming Computers")
            self.assertEqual({i["scan"] for i in laptop_items},{laptop,regular})
            self.assertEqual({i["scan"] for i in gaming_items},{laptop,desktop})
            body=app.render_listing(c,"Gaming Computers",gaming_items,"2026-12-29")
            self.assertIn("GAMING LAPTOPS\n===================",body)
            self.assertIn("GAMING DESKTOPS\n===================",body)
            self.assertIn("TEST-GAMING-LAPTOP-001",body)
            self.assertIn("TEST-GAMING-DESKTOP-001",body)
            self.assertNotIn("TEST-REGULAR-LAPTOP-001",body)

    def test_gaming_checkbox_is_present_in_product_editor(self):
        html=app.field_editor(None,"p_",fields={"IsGamingComputer":True})
        self.assertIn("Is a Gaming Computer",html)
        self.assertIn('name="p_is_gaming_computer"',html)
        with app.closing(app.connect()) as c, c:
            scan="TEST-GAMING-EDIT-001"
            app.save_structured(c,{"p_scan":scan,"p_price":"499.99","p_description":"Gaming computer",
                                   "p_manual":"1","p_is_gaming_computer":"1"})
            edit_html=app.enhanced_product(c,scan,"Refurbished Laptops")
            self.assertIn('name="p_is_gaming_computer" value="1" checked',edit_html)

if __name__=="__main__": unittest.main()

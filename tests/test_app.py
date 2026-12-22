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
if __name__=="__main__": unittest.main()

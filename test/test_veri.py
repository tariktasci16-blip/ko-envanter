import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "kaynak"))
import guncelle
import surum
import veri


def okuma(coin, agirlik, sunucu=4, **k):
    return {"coin": coin, "agirlik": agirlik, "sunucu": sunucu, "esya": {2: 10}, "yeni": [], "sorun": [],
            "kapali": [], "kapali_no": [], "yerler": {}, "belirsiz": [], **k}


ESKI = """CREATE TABLE hesap(id INTEGER PRIMARY KEY, ad TEXT NOT NULL, sunucu INTEGER NOT NULL UNIQUE, fiyat_sunucu INTEGER);
CREATE TABLE kayit(id INTEGER PRIMARY KEY, hesap_id INTEGER NOT NULL REFERENCES hesap(id),
  zaman TEXT NOT NULL, coin INTEGER NOT NULL, agirlik TEXT, uyari TEXT NOT NULL DEFAULT '');
CREATE TABLE ayar(ad TEXT PRIMARY KEY, deger TEXT); INSERT INTO ayar VALUES('kuruldu','1');
INSERT INTO hesap VALUES(1,'A',5,5),(2,'B',4,NULL);"""


class VeriTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.k = self.t.name

    def tearDown(self):
        if hasattr(self, "v"):
            self.v.db.close()
        self.t.cleanup()

    def test_ayni_sunucuda_iki_hesap(self):
        v = self.v = veri.Veri(self.k)
        a, b = v.hesap_yaz({"ad": "A", "sunucu": 4}), v.hesap_yaz({"ad": "B", "sunucu": 4})
        v.agirlik_ogren("1.0/1170.0", a)
        v.agirlik_ogren("1.0/2835.0", b)
        _, bek = v.okuma_isle([okuma(100, "5.0/1170.0"), okuma(200, "6.0/2835.0")])
        self.assertEqual(bek, [])
        self.assertEqual([(r["hesap_id"], r["coin"]) for r in v.q("SELECT * FROM kayit ORDER BY id")], [(a, 100), (b, 200)])
        v.okuma_isle([okuma(100, "5.0/1170.0")])
        self.assertEqual(len(v.q("SELECT 1 FROM kayit")), 2)

    def test_bilinmeyen_sorulur_ve_sunucu_guncellenir(self):
        v = self.v = veri.Veri(self.k)
        _, bek = v.okuma_isle([okuma(100, "5.0/1510.0")])
        self.assertEqual((len(bek), v.q("SELECT 1 FROM kayit")), (1, []))
        v.agirlik_ogren("5.0/1510.0", v.hesap_yaz({"ad": "A", "sunucu": 5}))
        v.okuma_isle(bek)
        self.assertEqual(v.q("SELECT sunucu FROM hesap")[0]["sunucu"], 4)
        _, bek = v.okuma_isle([okuma(100, None)])
        self.assertEqual((bek, len(v.q("SELECT 1 FROM kayit"))), ([], 1))

    def test_eski_veri_tasinir(self):
        db = sqlite3.connect(os.path.join(self.k, "kayitlar.db"))
        db.executescript(ESKI)
        for i, (h, a) in enumerate([(1, "1170.0")] * 9 + [(2, "2835.0")] * 9 + [(2, "1170.0"), (1, "1510.0")]):
            db.execute("INSERT INTO kayit(hesap_id,zaman,coin,agirlik) VALUES(?,?,?,?)", (h, f"2026-12-24 10:00:{i:02d}", i, "9.0/" + a))
        db.commit()
        db.close()
        v = self.v = veri.Veri(self.k)
        self.assertEqual(len(os.listdir(os.path.join(self.k, "Yedek"))), 1)
        self.assertEqual([(s["id"], s["oneri"]) for s in v.supheliler()], [(19, 1), (20, None)])
        v.kayit_tasi(19, 1)
        with self.assertRaises(veri.Hata):
            v.kayit_tasi(19, 2)
        v.kayit_tasi(20, v.hesap_yaz({"ad": "C", "sunucu": 5}))
        self.assertEqual(v.supheliler(), [])
        self.assertEqual(v.q("PRAGMA foreign_key_check"), [])

    def hazir(self):
        v = self.v = veri.Veri(self.k)
        v.agirlik_ogren("1.0/1170.0", v.hesap_yaz({"ad": "A", "sunucu": 4}))
        return v

    def kaydet(self, saat, coin, yerler, **k):
        esya = {i: sum(y.values()) for i, y in yerler.items()}
        return self.v.okuma_isle([okuma(coin, "5.0/1170.0", esya=esya, yerler=yerler, **k)], f"2026-12-24 {saat}:00:00")[0]

    def son(self):
        r = self.v.stok_tam(self.v.q("SELECT max(id) m FROM kayit")[0]["m"])
        return {i: (x["adet"], x["tahmini"]) for i, x in r.items()}

    def test_kapali_slot_tahmini(self):
        self.hazir()
        self.kaydet(10, 1, {2: {0: 50, 5: 30}, 3: {7: 9}, 4: {8: 6}})
        # 5 ve 7 kapalı: eski adetler; 4 numaralı eşya açık slottan kayboldu: gerçekten bitmiş
        self.kaydet(11, 2, {2: {0: 45}}, kapali=["a", "b"], kapali_no=[5, 7])
        self.assertEqual(self.son(), {2: (75, 1), 3: (9, 1)})
        # kapalı kaldıkça tahmin sürer; 3 başka slotta göründüyse eski yeri sayılmaz
        self.kaydet(12, 3, {2: {0: 45}, 3: {1: 8}}, kapali=["a", "b"], kapali_no=[5, 7])
        self.assertEqual(self.son(), {2: (75, 1), 3: (8, 0)})
        self.kaydet(13, 4, {2: {0: 45, 5: 10}, 3: {1: 8}})
        self.assertEqual(self.son(), {2: (55, 0), 3: (8, 0)})
        h = {r["id"]: (r["sat"], r["ek"]) for r in self.v.kazanc()["hesaplar"][0]["hareket"]}
        self.assertEqual(h, {2: (25, 0), 3: (1, 0), 4: (6, 0)})

    def test_sifirla(self):
        v = self.hazir()
        v.fiyat_yaz(2, 4, "5")
        self.kaydet(10, 1, {2: {0: 5}})
        yol = v.sifirla()
        self.assertEqual([len(v.q(f"SELECT 1 FROM {t}")) for t in ("kayit", "stok", "hesap", "fiyat", "hesap_agirlik")], [0, 0, 1, 1, 1])
        db = sqlite3.connect(yol)
        self.assertEqual(db.execute("SELECT count(*) FROM kayit").fetchone()[0], 1)
        db.close()

    def test_okunamayan_adet(self):
        self.hazir()
        b = [(3, 7, "adet okunamadı")]
        self.assertEqual(self.kaydet(10, 1, {2: {0: 5}}, belirsiz=b)[0][0], "hata")
        self.kaydet(11, 1, {2: {0: 5}, 3: {7: 9}})
        self.kaydet(12, 2, {2: {0: 5}}, belirsiz=b)
        self.assertEqual(self.son(), {2: (5, 0), 3: (9, 1)})

    def test_toplu_fiyat_ve_eski_hesap_uyarisi(self):
        v = self.hazir()
        v.fiyat_hepsi(2, "13.333")
        self.assertEqual({x for (i, _), x in v.fiyatlar().items() if i == 2}, {13333})
        self.kaydet(10, 1, {2: {0: 5}})
        v.agirlik_ogren("1.0/2835.0", v.hesap_yaz({"ad": "B", "sunucu": 4}))
        o = okuma(5, "1.0/2835.0")
        self.assertTrue(any("görünmeyen" in m for _, m in v.okuma_isle([o], "2026-12-24 11:00:00")[0]))
        self.assertFalse(any("görünmeyen" in m for _, m in v.okuma_isle([o], "2026-12-26 11:00:00")[0]))

    def test_kazanc_ve_gunluk(self):
        v = self.v = veri.Veri(self.k)
        a = v.hesap_yaz({"ad": "A", "sunucu": 4})
        v.agirlik_ogren("1.0/1170.0", a)
        v.fiyat_yaz(2, 4, "1.000")
        v.okuma_isle([okuma(100, "5.0/1170.0")], "2026-12-24 10:00:00")
        v.okuma_isle([okuma(600, "5.0/1170.0", esya={2: 3, 3: 7})], "2026-12-25 10:00:00")
        h = v.kazanc()["hesaplar"][0]
        self.assertEqual((h["coin_fark"], h["stok_deger"], h["kar"]), (500, 2910, 3410))
        self.assertEqual([s["ad"] for s in h["stok"] if s["fiyat"] is None], ["Rotten Eye"])
        self.assertEqual([p["toplam"] for p in v.gunluk()["pivot"]], [500, None])
        self.assertTrue(os.path.getsize(v.excel()) > 0)
        v.okuma_isle([okuma(150, "5.0/1170.0")], "2026-12-24 12:00:00")
        self.assertEqual([p["toplam"] for p in v.gunluk()["pivot"]], [450, 50])


class GuncelleTest(unittest.TestCase):
    def cevap(self, tag, veri_=b"MZ", **ek):
        a = {"name": guncelle.DOSYA, "size": len(veri_), "digest": "sha256:" + hashlib.sha256(veri_).hexdigest(),
             "browser_download_url": "https://github.com/a/b/releases/download/x/" + guncelle.DOSYA, **ek}
        return mock.patch.object(guncelle, "_ac", lambda *_: io.BytesIO(json.dumps({"tag_name": tag, "assets": [a]}).encode()))

    def test_denetle(self):
        with mock.patch.object(surum, "DEPO", "a/b"), mock.patch.object(surum, "SURUM", "2.9.0"):
            with self.cevap("v2.10.0"):
                self.assertEqual(guncelle.denetle()["surum"], "2.10.0")
            for t in ("v2.9.0", "v2.8.9", "bozuk"):
                with self.cevap(t):
                    self.assertIsNone(guncelle.denetle())
            for ek in ({"digest": None}, {"browser_download_url": "https://ornek.com/x.exe"}, {"name": "baska.exe"}):
                with self.cevap("v3.0.0", **ek), self.assertRaises(veri.Hata):
                    guncelle.denetle()

    def test_bozuk_indirme_ve_geri_alma(self):
        with tempfile.TemporaryDirectory() as k:
            g = guncelle.Guncelleyici(k, print, None, None)
            with mock.patch.object(guncelle, "_ac", lambda *_: io.BytesIO(b"bozuk")), self.assertRaises(veri.Hata):
                g.indir({"url": "x", "sha256": "0" * 64, "boyut": 5})
            yeni, hedef = os.path.join(k, "y"), os.path.join(k, "h.exe")
            for y, i in ((yeni, "yeni"), (hedef, "eski")):
                with open(y, "w") as f:
                    f.write(i)
            with self.assertRaises(veri.Hata):
                guncelle.degistir(yeni, hedef, mock.Mock(side_effect=veri.Hata("açılmadı")))
            with open(hedef) as f:
                self.assertEqual(f.read(), "eski")
            guncelle.degistir(yeni, hedef, mock.Mock())
            with open(hedef) as f:
                self.assertEqual(f.read(), "yeni")


if __name__ == "__main__":
    unittest.main()
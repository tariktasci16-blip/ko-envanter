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
import bildirim
import farm
import cv2
import guncelle
import numpy as np
import okuma as okuyucu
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

    def test_hesap_gizleme(self):
        self.v = veri.Veri(self.k)
        with self.v.db:                                   # 2.2.x verisi: sütun yok, güncellemede eklenir
            self.v.db.execute("ALTER TABLE hesap DROP COLUMN gizli")
            self.v.db.execute("PRAGMA user_version=4")
        self.v.db.close()
        self.v = veri.Veri(self.k)
        a, b = (self.v.hesap_yaz({"ad": x, "sunucu": 4}) for x in "AB")
        self.v.agirlik_ogren("1/1170.0", a)
        self.v.agirlik_ogren("1/2835.0", b)
        for saat, c in (("10", 100), ("11", 300)):
            self.v.okuma_isle([okuma(c, "5/1170.0"), okuma(c * 10, "5/2835.0")], f"2026-01-01 {saat}:00:00")
        self.v.okuma_isle([okuma(9000, "5/2835.0")], "2026-01-01 12:00:00")
        f = farm.Farm(self.v)
        no = f.baslat(b, "", "2026-01-01 12:00:00")
        with self.assertRaises(veri.Hata):                # farm sürerken gizlenmez
            self.v.hesap_gizle(b, True)
        f.bitir(no)
        once = (self.v.gunluk(), self.v.kazanc(), f.liste())
        self.v.hesap_gizle(b, True)
        g, k, l = self.v.gunluk(), self.v.kazanc(), f.liste()
        self.assertEqual((g["hesaplar"], g["pivot"][0]["toplam"]), (["A"], 200))
        self.assertEqual(([h["ad"] for h in k["hesaplar"]], k["zamanlar"][-1]), (["A"], "2026-01-01 11:00:00"))
        self.assertEqual(([h["ad"] for h in l["hesaplar"]], l["gecmis"]), (["A"], []))
        m, _ = self.v.okuma_isle([okuma(300, "5/1170.0")], "2026-01-01 13:00:00")
        self.assertFalse(any("görünmeyen" in x for _, x in m))
        import openpyxl
        w = openpyxl.load_workbook(self.v.excel(l["gecmis"]))
        self.assertFalse(any(c.value == "B" for s in w for r in s.iter_rows() for c in r) or "Luna4 B" in w.sheetnames)
        self.v.hesap_gizle(b, False)                      # geri gösterince hiçbir şey eksilmemiş
        self.assertEqual((self.v.gunluk(), self.v.kazanc(), f.liste()), once)

    def test_farm(self):
        v = self.hazir()
        f = farm.Farm(v)
        v.fiyat_yaz(2, 4, "1000")
        v.fiyat_yaz(3, 4, "100")
        pot, ruh, _ = f.giderler()
        f.gider_yaz({"id": pot["id"], "ad": "Pot", "maliyet": "10", "esya_id": 5})
        f.gider_yaz({"id": ruh["id"], "ad": "Spirit", "maliyet": "500"})
        with self.assertRaises(veri.Hata):
            f.gider_yaz({"ad": "Mana", "esya_id": 5})
        self.kaydet(10, 10000, {2: {0: 5}, 5: {1: 500}})
        i = f.baslat(1, "Harpy", "2026-12-24 10:00:00")
        with self.assertRaises(veri.Hata):
            f.bos_mu(1)
        # 10 tane 2 düştü, 5'i satıldı (4.850 coin), 200 pot içildi; sonra 400 pot alındı (4.000 coin), 100'ü içildi
        self.kaydet(11, 10000, {2: {0: 15}, 5: {1: 300}})
        self.kaydet(12, 10850, {2: {0: 10}, 3: {2: 4}, 5: {1: 600}})
        r = f.liste()["aktif"][0]
        self.assertEqual((r["coin_fark"], r["dusen"], r["satilan"], r["dakika"]), (850, 10000 + 400, 5000, 120))
        self.assertEqual((r["malzeme"][0]["kul"], r["malzeme"][0]["al"]), (200, 300))
        net = r["net"]
        self.assertTrue(r["tasindi_mi"])
        self.assertEqual(net, 850 + 10400 - 5000 + 3000 - 2000)
        # gerçekte 300 içildiği elle yazılınca alınan da düzelir, net değişmez
        f.duzenle({"id": i, "alan": "kul", "no": pot["id"], "deger": "300"})
        r = f.liste()["aktif"][0]
        self.assertEqual((r["malzeme"][0]["al"], r["gider"], r["net"]), (400, 3000, net))
        f.duzenle({"id": i, "alan": "kul", "no": ruh["id"], "deger": "2"})
        f.bitir(i)
        v.fiyat_yaz(2, 4, "9999")                # biten farm eski fiyatıyla kalır
        r = f.liste()["gecmis"][0]
        self.assertEqual((r["net"], r["saat"], r["dk"]), (net - 1000, round((net - 1000) / 2), round((net - 1000) / 120)))
        f.duzenle({"id": i, "alan": "banka", "no": 2, "deger": "5"})
        f.duzenle({"id": i, "alan": "dakika", "deger": "60"})
        r = f.liste()["gecmis"][0]
        self.assertEqual((r["net"], r["saat"]), (net - 1000 + 5000, net - 1000 + 5000))
        self.assertTrue(os.path.getsize(v.excel(f.liste()["gecmis"])) > 0)
        v.sifirla()
        self.assertEqual(len(f.liste()["gecmis"]), 1)

    def test_paket_ekleme(self):
        v = self.hazir()
        f = farm.Farm(v)
        g = f.gider_yaz({"ad": "Genie paketi", "maliyet": "100", "esya_id": 5})
        bagsiz = f.gider_yaz({"ad": "Bağsız", "maliyet": "1"})
        m = lambda r: next(x for x in r["malzeme"] if x["id"] == g)
        self.kaydet(10, 1000, {2: {0: 5}, 5: {1: 2}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")

        def ekle(zaman, adet, no=g):
            with mock.patch.object(farm, "simdi", lambda: zaman):
                f.duzenle({"id": i, "alan": "ekle", "no": no, "deger": adet})
        ekle("2026-12-24 10:30:00", "10")        # henüz okunmadı: hesaba girmez
        r = f.liste()["aktif"][0]
        self.assertEqual((m(r)["kul"], m(r)["al"], m(r)["eklenen"][0]["bekliyor"], r["net"]), (0, 0, True, 0))
        self.kaydet(11, 1000, {2: {0: 5}, 5: {1: 11}})       # 2 + 10 - 1 kullanılan
        r = f.liste()["aktif"][0]
        self.assertEqual((m(r)["kul"], m(r)["al"], m(r)["fazla"], r["net"]), (1, 0, 0, -100))
        self.kaydet(12, 1000, {2: {0: 5}, 5: {1: 20}})       # yazılmayan 10'luk paket daha
        self.assertEqual(m(f.liste()["aktif"][0])["fazla"], 8)
        for kotu in ("", "0", "abc"):
            with self.assertRaises(veri.Hata):
                ekle("2026-12-24 11:30:00", kotu)
        with self.assertRaises(veri.Hata):
            ekle("2026-12-24 11:30:00", "5", bagsiz)
        f.bitir(i)
        f.duzenle({"id": i, "alan": "ekle", "no": g, "deger": "10"})     # bittikten sonra da yazılabilir
        r = f.liste()["gecmis"][0]
        self.assertEqual((m(r)["kul"], m(r)["fazla"], r["net"]), (2, 0, -200))
        z = m(r)["eklenen"][1]["zaman"]
        f.duzenle({"id": i, "alan": "ekle_sil", "no": g, "deger": "1", "zaman": z})
        self.assertEqual(len(m(f.liste()["gecmis"][0])["eklenen"]), 1)

    def test_cop_esya_kaldirma(self):
        v = self.hazir()
        f = farm.Farm(v)
        self.kaydet(10, 1000, {2: {0: 5}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")
        self.kaydet(11, 1000, {2: {0: 5}, 3: {1: 4}, 5: {2: 1}})
        self.kaydet(12, 1600, {2: {0: 5}, 5: {2: 1}})     # 3 tüccara satıldı
        net = f.liste()["aktif"][0]["net"]
        f.duzenle({"id": i, "alan": "kaldir", "no": 3})
        r = f.liste()["aktif"][0]
        self.assertEqual(([e["id"] for e in r["esya"]], r["coin_fark"], r["net"]), ([5], 600, net))
        self.kaydet(13, 1600, {2: {0: 5}, 3: {1: 2}, 5: {2: 1}})
        self.assertEqual([e["id"] for e in f.liste()["aktif"][0]["esya"]], [5])
        f.bitir(i)
        f.duzenle({"id": i, "alan": "kaldir", "no": 5})   # biten raporda yalnız o rapordan çıkar
        self.assertEqual(f.liste()["gecmis"][0]["esya"], [])
        self.assertFalse(v.q("SELECT yoksay FROM esya WHERE id=5")[0]["yoksay"])

    def test_kullanilan_elle(self):
        v = self.hazir()
        f = farm.Farm(v)
        g = f.gider_yaz({"ad": "Genie", "maliyet": "100", "esya_id": 5})
        b = f.gider_yaz({"ad": "Bağsız", "maliyet": "1"})
        kul = lambda no=g: next(x for x in f.liste()["aktif"][0]["malzeme"] if x["id"] == no)["kul"]
        self.kaydet(10, 1000, {2: {0: 5}, 5: {1: 11}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")
        self.kaydet(11, 1000, {2: {0: 5}, 5: {1: 6}})
        a = f.bul(i)
        a["veri"]["gider"] = {str(g): {"kul": 4}}         # 2.3.0 ile yazılmış sabit sayı
        f.veri_yaz(a)
        f.sabitleri_cevir()
        self.assertEqual(kul(), 4)
        self.kaydet(12, 1000, {2: {0: 5}, 5: {1: 4}})     # iki tane daha azaldı
        self.assertEqual(kul(), 6)
        f.sabitleri_cevir()                               # ikinci açılış bir şey değiştirmez
        self.assertEqual(kul(), 6)
        f.duzenle({"id": i, "alan": "kul", "no": g, "deger": "9"})
        self.kaydet(13, 1000, {2: {0: 5}, 5: {1: 3}})
        self.assertEqual(kul(), 10)
        f.duzenle({"id": i, "alan": "kul", "no": g, "deger": ""})
        self.assertEqual(kul(), 8)
        f.duzenle({"id": i, "alan": "kul", "no": b, "deger": "3"})
        self.assertEqual(kul(b), 3)
        f.bitir(i)
        f.duzenle({"id": i, "alan": "kul", "no": g, "deger": "2"})
        self.assertEqual(next(x for x in f.liste()["gecmis"][0]["malzeme"] if x["id"] == g)["kul"], 2)

    def test_bankaya_konan(self):
        v = self.hazir()
        f = farm.Farm(v)
        v.fiyat_yaz(2, 4, "1000")
        self.kaydet(10, 0, {2: {0: 1}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")
        self.kaydet(11, 0, {2: {0: 4}})          # 3 düştü
        self.kaydet(12, 1000, {2: {0: 1}})       # 1'i satıldı, 2'si bankada
        net = lambda: f.liste()["aktif"][0]["net"]
        banka = lambda n: f.duzenle({"id": i, "alan": "banka", "no": 2, "deger": n})
        self.assertEqual(net(), 1000)
        banka("2")
        self.assertEqual(net(), 3000)
        self.kaydet(13, 1000, {2: {0: 3}})       # bankadan geri alındı
        banka("")
        self.assertEqual(net(), 3000)
        self.kaydet(14, 1000, {2: {0: 0}})       # 3'ü ve okunmadan düşen 1 tane bankada
        banka("4")
        self.assertEqual(net(), 5000 - 1000)
        with self.assertRaises(veri.Hata):
            banka("abc")
        f.duzenle({"id": i, "alan": "banka", "no": 2, "deger": "0"})
        r = f.bul(i)                              # eski sürümün genel "taşıdım" seçimi
        r["veri"] = {"azalan": "tasi"}
        f.veri_yaz(r)
        self.assertEqual(f.liste()["aktif"][0]["satilan"], 0)

    def test_banka_dusen_ve_azalani_degistirmez(self):
        v = self.hazir()
        f = farm.Farm(v)
        v.fiyat_yaz(2, 4, "1000")
        self.kaydet(10, 0, {2: {0: 1}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")
        self.kaydet(11, 0, {2: {0: 5}})
        self.kaydet(12, 0, {2: {0: 3}})          # 4 düştü, 2 azaldı

        def bak():
            r = f.liste()["aktif"][0]
            return r["esya"][0]["art"], r["esya"][0]["az"], r["net"]
        self.assertEqual(bak(), (4, 2, 2000))
        for adet, net in (("1", 3000), ("2", 4000), ("9", 4000), ("", 2000)):
            f.duzenle({"id": i, "alan": "banka", "no": 2, "deger": adet})
            self.assertEqual(bak(), (4, 2, net))
        # eski sürüm: azalan 0, bankada 3 yazılınca düşen 4+3=7 görünüyordu, kullanıcı 5'e düzeltmiş (fark -2)
        r = f.bul(i)
        r["veri"] = {"banka": {"2": 3}, "duzelt": {"2": {"az": -2, "art": -2}}}
        f.veri_yaz(r)
        f.banka_cevir()
        self.assertEqual(bak(), (5, 0, 5000))
        f.banka_cevir()                          # ikinci açılış bir şey değiştirmez
        self.assertEqual(bak(), (5, 0, 5000))

    def test_dusen_azalan_elle(self):
        v = self.hazir()
        f = farm.Farm(v)
        v.fiyat_yaz(2, 4, "1000")
        self.kaydet(10, 0, {2: {0: 1}})
        i = f.baslat(1, "", "2026-12-24 10:00:00")
        self.kaydet(11, 0, {2: {0: 5}})
        self.kaydet(12, 0, {2: {0: 3}})          # 4 düştü, 2 azaldı

        def yaz(alan, deger):
            f.duzenle({"id": i, "alan": alan, "no": 2, "deger": deger})

        def bak(tur="aktif"):
            r = f.liste()[tur][0]
            e = r["esya"][0]
            return e["art"], e["az"], r["net"], e["elle"]
        self.assertEqual(bak(), (4, 2, 2000, []))
        yaz("az", "0")
        yaz("art", "10")
        self.assertEqual(bak(), (10, 0, 10000, ["art", "az"]))
        self.kaydet(13, 0, {2: {0: 6}})          # 3 tane daha düştü: üstüne eklenir
        self.assertEqual(bak(), (13, 0, 13000, ["art", "az"]))
        yaz("art", "")
        yaz("az", "")
        self.assertEqual(bak(), (7, 2, 5000, []))
        for kotu in (("art", "abc"), ("az", "-1x")):
            with self.assertRaises(veri.Hata):
                yaz(*kotu)
        with self.assertRaises(veri.Hata):
            f.duzenle({"id": i, "alan": "art", "no": 999, "deger": "1"})
        f.bitir(i)
        yaz("art", "6")
        self.assertEqual(bak("gecmis"), (6, 2, 4000, ["art"]))

    def test_yok_sayilan_eldeki_adet_dusmus_sayilmaz(self):
        v = self.hazir()
        f = farm.Farm(v)
        v.esya_yoksay(3, True)
        v.esya_yoksay(5, True)
        self.kaydet(10, 1, {2: {0: 5}, 3: {1: 40}, 5: {2: 500}})
        f.baslat(1, "", "2026-12-24 10:00:00")
        v.esya_yoksay(3, False)
        f.gider_yaz({"ad": "Mana", "maliyet": "1", "esya_id": 5})
        v.yaz("UPDATE esya SET izle='2026-12-24 10:30:00' WHERE izle<>''")
        self.kaydet(11, 2, {2: {0: 5}, 3: {1: 45}, 5: {2: 480}})
        self.kaydet(12, 3, {2: {0: 5}, 3: {1: 47}, 5: {2: 450}})
        r = f.liste()["aktif"][0]
        self.assertEqual([(e["id"], e["art"]) for e in r["esya"]], [(3, 2)])
        self.assertEqual((r["malzeme"][-1]["kul"], r["malzeme"][-1]["al"]), (30, 0))
        # adedi okunamayan gider kaydı engellemez, bitmiş de sayılmaz
        self.kaydet(13, 4, {2: {0: 5}, 3: {1: 47}}, belirsiz=[(5, 9, "Aged Wine adedi okunamadı (1. sıra)")])
        self.assertEqual(f.liste()["aktif"][0]["malzeme"][-1]["kul"], 30)


class OkuyucuTest(unittest.TestCase):
    def test_yalniz_rengi_farkli_simge(self):
        """Biçimi aynı, rengi farklı iki parşömen ayrı eşyadır; aynı simge ikinci kez eklenmez."""
        r = np.random.default_rng(1)
        a = cv2.GaussianBlur(r.integers(0, 256, (43, 43, 3), np.uint8), (0, 0), 2)
        a = cv2.normalize(a, None, 0, 255, cv2.NORM_MINMAX)
        b = np.clip(a * .7 + .3 * cv2.normalize(a[::-1], None, 0, 255, cv2.NORM_MINMAX), 0, 255).astype(np.uint8)
        self.assertTrue(okuyucu.ESIK_SIMGE < okuyucu.simge_benzer(a, b) < okuyucu.ESIK_SIMGE_ACIK)
        with tempfile.TemporaryDirectory() as k:
            v = veri.Veri(k)
            v.agirlik_ogren("1.0/1170.0", v.hesap_yaz({"ad": "A", "sunucu": 4}))
            once = len(v.simgeler())
            for coin in (1, 2):
                v.okuma_isle([okuma(coin, "5.0/1170.0", esya={}, yeni=[(a, 5, True, 0), (b, 1, True, 1)])],
                             f"2026-12-24 1{coin}:00:00")
            self.assertEqual(len(v.simgeler()), once + 2)
            self.assertEqual(sorted(x["adet"] for x in v.stok_tam(2).values()), [1, 5])
            v.db.close()

    def test_bir_bolumu_karartilmis_slot(self):
        """Alt yarısına yarı saydam pencere binmiş slot aynı eşya sayılır, yeni eşya öğrenilmez."""
        with tempfile.TemporaryDirectory() as k:
            v = veri.Veri(k)
            es = v.simgeler()

            def karart(r):
                r = r.astype(np.float32)
                r[24:] *= .43
                return r.astype(np.uint8)
            no, temiz, _ = min((e for e in es if okuyucu.ustu_acik(e[1])), key=lambda e: okuyucu.simge_benzer(karart(e[1]), e[1]))
            koyu = karart(temiz)
            self.assertTrue(okuyucu.esit_isik(temiz) and okuyucu.ustu_acik(temiz))
            self.assertFalse(okuyucu.esit_isik(koyu) or okuyucu.ustu_acik(koyu))
            self.assertLess(okuyucu.simge_benzer(koyu, temiz), okuyucu.ESIK_SIMGE_ACIK)
            self.assertEqual(okuyucu.golgeli_bul(koyu, [(i, r) for i, r, _ in es]), no)
            self.assertIsNone(okuyucu.golgeli_bul(koyu, [(i, r) for i, r, _ in es if i != no]))
            # önceki sürümün ayrı eklediği eşya açılışta birleşir
            v.agirlik_ogren("1.0/1170.0", v.hesap_yaz({"ad": "A", "sunucu": 4}))
            f = farm.Farm(v)
            v.okuma_isle([okuma(1, "5.0/1170.0", esya={no: 5}, yerler={no: {0: 5}})], "2026-12-24 10:00:00")
            f.baslat(1, "", "2026-12-24 10:00:00")
            x = v.yaz("INSERT INTO esya(ad,resim) VALUES('Yanlış',?)", (cv2.imencode(".png", koyu)[1].tobytes())).lastrowid
            v.fiyat_yaz(x, 4, "70")
            v.okuma_isle([okuma(2, "5.0/1170.0", esya={no: 3, x: 2}, yerler={no: {0: 3}, x: {1: 2}})], "2026-12-24 11:00:00")
            self.assertEqual(sum(e["az"] + e["art"] for e in f.liste()["aktif"][0]["esya"]), 4)
            self.assertEqual(v.golgelileri_birlestir(), [("Yanlış", v.esya_adi(no))])
            self.assertEqual(v.golgelileri_birlestir(), [])
            self.assertEqual(f.liste()["aktif"][0]["esya"], [])
            self.assertEqual(v.stok_tam(2), {no: {"adet": 5, "tahmini": 0, "slotlar": {0: 3, 1: 2}}})
            self.assertEqual(v.fiyatlar()[no, 4], 70)
            v.db.close()

    def test_coin_basindaki_leke(self):
        g = {}
        for f in os.listdir(os.path.join(okuyucu.KOK, "sablon", "yazi")):
            g.setdefault(f.split("_")[0], okuyucu.parlak(okuyucu.png_oku(os.path.join(okuyucu.KOK, "sablon", "yazi", f))))
        im = np.zeros((18 * okuyucu.K, 92 * okuyucu.K), np.uint8)
        x = 40 * okuyucu.K
        for c in "567":
            t = g[c]
            im[8:8 + t.shape[0], x:x + t.shape[1]] = np.maximum(im[8:8 + t.shape[0], x:x + t.shape[1]], t)
            x += 7 * okuyucu.K
        v = g["virgul"]
        x = round(36.5 * okuyucu.K)                       # virgül biçiminde sönük leke
        im[8:8 + v.shape[0], x:x + v.shape[1]] = np.maximum(im[8:8 + v.shape[0], x:x + v.shape[1]], (v * .2).astype(np.uint8))
        self.assertEqual(okuyucu.satir_oku(im, "0123456789,")[0], "567")


class BildirimTest(unittest.TestCase):
    def test_sinirin_altina_dusunce(self):
        with tempfile.TemporaryDirectory() as k:
            v = veri.Veri(k)
            a, b = (v.hesap_yaz({"ad": x, "sunucu": 4}) for x in ("Farmci", "Pazarci"))
            v.agirlik_ogren("1/1170.0", a)
            v.agirlik_ogren("1/1510.0", b)
            bl = bildirim.Bildirim(v)
            v.esya_yoksay(3, True)                       # pot "yok say" olsa da sayılır
            ufak, buyuk = bl.yaz({"esya_id": 2}), bl.yaz({"esya_id": 3})
            bl.yaz({"id": ufak, "ad": "Ufak pot", "esik": "200", "acik": False})
            bl.yaz({"id": buyuk, "ad": "Büyük pot", "esik": "200", "acik": True})
            n, giden, bozuk = iter(range(1000)), [], []

            def ac(istek, timeout):
                if bozuk:
                    raise OSError("yok")
                self.assertEqual(istek.full_url, "https://ntfy.sh/")
                giden.append(json.loads(istek.data))
                return io.BytesIO(b"{}")

            def oku(adet, sinir="1170.0", **ek):
                giden.clear()
                o = okuma(next(n), "5.0/" + sinir, esya=adet, yerler={i: {i: x} for i, x in adet.items()}, **ek)
                with mock.patch("urllib.request.urlopen", ac):
                    v.okuma_isle([o], f"2026-01-01 10:{next(n) % 60:02d}:00")
                    m = bl.denetle()
                return [x["message"] for x in giden], m
            self.assertEqual(oku({3: 150})[0], [])       # kanal yazılmadı: yalnız programda uyarır
            self.assertEqual(len(oku({3: 150})[1]), 1)
            bl.ayar_yaz({"kanal": "https://ntfy.sh/deneme-kanal_1"})
            self.assertEqual(v.ayar("ntfy"), "deneme-kanal_1")
            self.assertEqual(oku({2: 5, 3: 200})[0], [])     # tam sınırda; ufak pot seçili değil
            bozuk.append(1)
            self.assertEqual(oku({3: 199})[1][-1][0], "hata")
            bozuk.clear()
            self.assertEqual(oku({3: 199})[0], ["Farmci: Büyük pot azaldı, 199 kaldı (sınır 200)."])   # yeniden denendi
            self.assertEqual(giden[0]["topic"], "deneme-kanal_1")
            self.assertEqual(oku({3: 120})[0], [])           # aynı düşüş bir kez bildirilir
            self.assertEqual(oku({}, kapali=["x"], kapali_no=[9])[0], [])        # kapalı slotta olabilir
            self.assertEqual(oku({3: 20}, belirsiz=[(3, 8, "okunamadı")])[0], [])
            self.assertEqual(oku({})[0], ["Farmci: Büyük pot bitti."])
            self.assertEqual(oku({3: 900})[0], [])
            self.assertEqual(len(oku({3: 10})[0]), 1)        # doldurulunca yeniden kurulur
            self.assertEqual(oku({}, "1510.0")[0], [])       # hiç taşımayan karakter için "bitti" denmez
            bl.ayar_yaz({"hesap": a})
            self.assertEqual(oku({3: 5}, "1510.0")[0], [])   # seçilmeyen karakter
            self.assertEqual(v.stok(v.q("SELECT max(id) m FROM kayit")[0]["m"]), {3: 5})
            self.assertNotIn(3, [s["id"] for h in v.kazanc()["hesaplar"] for s in h.get("stok", [])])
            bl.ayar_yaz({"hesap": 0})                        # Maestro pot: coin sınırı
            c = bl.yaz({"coin": 1})
            bl.yaz({"id": c, "ad": "Coin", "esik": "1.000.000", "acik": True})
            with self.assertRaises(veri.Hata):
                bl.yaz({"coin": 1})
            v.sayim = {a: ({3: 900, None: 1000000}, set())}
            self.assertEqual(bl.denetle(), [])
            v.sayim = {a: ({3: 900, None: 950000}, {0})}
            with mock.patch("urllib.request.urlopen", ac):
                giden.clear()
                self.assertEqual((len(bl.denetle()), bl.denetle()), (1, []))
            self.assertEqual(giden[0]["message"], "Farmci: Coin azaldı, 950.000 kaldı (sınır 1.000.000).")
            self.assertNotIn(None, bl.liste()["cantada"])
            oku({3: 900})
            self.assertEqual(v.sayim[a][0][None], v.q("SELECT coin FROM kayit ORDER BY id DESC LIMIT 1")[0]["coin"])
            for kotu in ({"kanal": "a b"}, {"kanal": "baska.com/x"}):
                with self.assertRaises(veri.Hata):
                    bl.ayar_yaz(kotu)
            with self.assertRaises(veri.Hata):
                bl.yaz({"id": ufak, "ad": "x", "esik": "", "acik": True})
            v.db.close()


class IsimTest(unittest.TestCase):
    """Karakter adı: yazı() bir adı oyundaki gibi gri şeride çizer."""
    def yazi(self, ad):
        im = np.zeros((42, 434), np.uint8)
        cv2.putText(im, ad, (2, 30), cv2.FONT_HERSHEY_SIMPLEX, .8, 235, 2)
        return im

    def test_panelden_ad(self):
        im = np.full((400, 900, 3), 40, np.uint8)
        x0, y0 = 60, 90                                   # sol süsün merkezi
        for ad, dx in (("isim_sol", 0), ("isim_sag", 212)):
            t = okuyucu.sablon(ad)
            h, w = t.shape[:2]
            im[y0 - h // 2:y0 - h // 2 + h, x0 + dx - w // 2:x0 + dx - w // 2 + w] = t
        p = okuyucu.Pencere(im, 800., 300., 1., 1., 1.)
        self.assertIsNone(okuyucu.isim_oku(im, p))        # yazı yok
        cv2.putText(im, "Lv57", (x0 + 15, y0 - 19), cv2.FONT_HERSHEY_PLAIN, .8, (170, 235, 255))
        cv2.putText(im, "Abcde", (x0 + 52, y0 - 19), cv2.FONT_HERSHEY_PLAIN, .8, (170, 235, 255))
        s = okuyucu.isim_oku(im, p)
        ad = okuyucu.isim_kirp(s)
        v, bitti = okuyucu.isim_benzer(s, ad)
        self.assertTrue(v > .98 and bitti)
        self.assertIsNone(okuyucu.isim_oku(im, okuyucu.Pencere(im, 30., 300., 1., 1., 1.)))      # panel bu envanterin değil

    def test_addan_hesap(self):
        with tempfile.TemporaryDirectory() as k:
            v = veri.Veri(k)
            a, b = (v.hesap_yaz({"ad": x, "sunucu": 4}) for x in ("Kuzey", "KuzeyLi"))
            v.agirlik_ogren("1/1170.0", a)
            v.agirlik_ogren("1/1510.0", b)
            n = iter(range(10, 60))
            oku = lambda ad, sinir: v.okuma_isle([okuma(next(n), f"5.0/{sinir}" if sinir else None,
                                                        isim=None if ad is None else self.yazi(ad))], f"2026-01-01 10:{next(n)}:00")[1]
            son = lambda: v.q("SELECT hesap_id FROM kayit ORDER BY id DESC LIMIT 1")[0]["hesap_id"]
            self.assertEqual((oku("Kuzey", "1170.0"), son()), ([], a))        # adlar ilk okumada öğrenilir
            self.assertEqual((oku("KuzeyLi", "1510.0"), son()), ([], b))
            self.assertEqual(len(v.q("SELECT * FROM hesap_isim")), 2)
            self.assertEqual((oku("Kuzey", "1175.0"), son()), ([], a))        # seviye atladı: sorulmaz
            self.assertEqual((oku(None, "1175.0"), son()), ([], a))
            self.assertEqual((oku("KuzeyLi", None), son()), ([], b))          # ağırlık okunamasa da ad yeter
            self.assertEqual(len(oku("Kuzey", "1510.0")), 1)                  # ad ile sınır çelişiyor: sorulur
            self.assertEqual(len(oku("Bambaska", "1170.0")), 1)               # aynı sınırda yeni karakter: sorulur
            self.assertEqual(len(v.q("SELECT * FROM kayit")), 5)
            v.agirlik_ogren("1/1510.0", a)                                    # kullanıcı seçti: iki karakter aynı sınırda
            self.assertEqual((oku("Kuzey", "1510.0"), son()), ([], a))
            self.assertEqual((oku("KuzeyLi", "1510.0"), son()), ([], b))
            v.isim_ogren(self.yazi("Bambaska"), veri.YOKSAY_HESAP, True)      # "hep atla" denen karakter
            m, bek = v.okuma_isle([okuma(1, "5.0/99.0", isim=self.yazi("Bambaska"))], "2026-01-01 12:00:00", False)
            self.assertEqual((m, bek), ([], []))
            v.db.close()


class ArkadaTest(unittest.TestCase):
    def test_arkada_kalan_pencere(self):
        import program
        o = lambda coin, ag, sv=None: {"coin": coin, "agirlik": ag, "sunucu": sv}
        on, yarim, arka = o(5, "1/1505.0", 5), o(None, None), o(9, "1/1510.0", 4)
        ps = [{"h": 1, "ad": "Oyun", "kucuk": False, "yonetici": True}, {"h": 2, "ad": "Parsec", "kucuk": False, "yonetici": False}]
        p = mock.Mock(spec=program.Program)
        p.goruntuden.return_value = [arka]
        p.kucukleri_oku.return_value = ([arka], [])
        with mock.patch.object(program.pencere, "ortulu", lambda h, _: h == 2), \
                mock.patch.object(program.pencere, "alan", lambda h: (0, 0, 9, 9)), \
                mock.patch.object(program.ekran, "arkadan", return_value=1) as resim:
            bak = lambda en: program.Program.arkadakileri_oku(p, ps, en)
            self.assertEqual(bak([on, yarim]), ([on, arka], []))       # yarım okuma yerine tamı geçer
            self.assertEqual(bak([on]), ([on, arka], []))
            self.assertEqual(bak([arka, yarim]), ([arka, yarim], []))  # aynı hesap iki kez yazılmaz
            resim.reset_mock()
            self.assertEqual(bak([on, arka]), ([on, arka], []))        # hepsi okunduysa pencereye bakılmaz
            resim.assert_not_called()
            p.kucukleri_oku.assert_not_called()
            resim.return_value = None                                  # Windows resim vermedi: kısa süre öne alınır
            self.assertEqual(bak([on, yarim]), ([on, arka], []))
            p.kucukleri_oku.assert_called_once_with([ps[1]])
            p.goruntuden.return_value, resim.return_value = [], 1
            en, m = bak([on, yarim])
            self.assertEqual((en, m[0][0]), ([on, yarim], "uyari"))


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
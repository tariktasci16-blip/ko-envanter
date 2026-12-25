"""SQLite kayıtları, kazanç hesabı ve Excel çıktısı."""
import base64
import collections
import datetime as dt
import os
import sqlite3
import threading

import cv2
import numpy as np

import okuma

KOMISYON = 3               # yüzde
SUNUCULAR = (3, 4, 5)
# sablon/esya/NN.png sırası; boş ad = simgenin adı henüz bilinmiyor
ILK_ADLAR = ["Memento of a Dead Soldier", "Golden Goblet", "Rotten Eye", "Silver Feather", "Aged Wine",
             "Wings of Harpy", "Gargoyle Skin", "Feather of Harpy", "Evidence of Pagan", "Bones of Troll",
             "Medal of the Leader", "Apples of Maradon", "", "", "", ""]
TUM_ADLAR = [a for a in ILK_ADLAR if a] + ["Oak of Darkness", "Fragment of Rage", "Animal Blood"]

SEMA = """
CREATE TABLE IF NOT EXISTS hesap(id INTEGER PRIMARY KEY, ad TEXT NOT NULL, sunucu INTEGER NOT NULL,
  fiyat_sunucu INTEGER);
CREATE TABLE IF NOT EXISTS esya(id INTEGER PRIMARY KEY, ad TEXT NOT NULL DEFAULT '', resim BLOB NOT NULL,
  adetli INTEGER NOT NULL DEFAULT 1, yoksay INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS fiyat(esya_id INTEGER REFERENCES esya(id) ON DELETE CASCADE, sunucu INTEGER,
  fiyat INTEGER NOT NULL, PRIMARY KEY(esya_id, sunucu));
CREATE TABLE IF NOT EXISTS kayit(id INTEGER PRIMARY KEY, hesap_id INTEGER NOT NULL REFERENCES hesap(id),
  zaman TEXT NOT NULL, coin INTEGER NOT NULL, agirlik TEXT, uyari TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS stok(kayit_id INTEGER REFERENCES kayit(id) ON DELETE CASCADE, esya_id INTEGER
  REFERENCES esya(id) ON DELETE CASCADE, adet INTEGER NOT NULL, PRIMARY KEY(kayit_id, esya_id));
CREATE TABLE IF NOT EXISTS ayar(ad TEXT PRIMARY KEY, deger TEXT);
CREATE TABLE IF NOT EXISTS hesap_agirlik(azami TEXT NOT NULL, hesap_id INTEGER NOT NULL,
  PRIMARY KEY(azami, hesap_id));
CREATE INDEX IF NOT EXISTS kayit_i ON kayit(hesap_id, zaman);
"""


class Hata(Exception):
    """Kullanıcıya olduğu gibi gösterilecek hata."""


def sayi(m):
    """'1.200.000' / '1 200 000' -> 1200000; boş -> None"""
    t = str("" if m is None else m).strip()
    for c in ". ,\u00a0":
        t = t.replace(c, "")
    if not t:
        return None
    if not (t.isascii() and t.isdigit()) or len(t) > 13:
        raise Hata(f"“{m}” geçerli bir fiyat değil. Yalnızca rakam yaz, örneğin 150000 veya 150.000.")
    return int(t)


def bin_ayir(n):
    return f"{n:,}".replace(",", ".")


def azami(agirlik):
    """'1121.4/1170.0' -> '1170.0'. Karakterin ağırlık sınırı; hesabı ayırt eden işaret budur."""
    p = (agirlik or "").split("/")
    return p[1] if len(p) == 2 and p[1] else None


YOKSAY_HESAP = 0           # hesap_agirlik.hesap_id: bu karakteri hiç kaydetme


class Veri:
    def __init__(self, klasor):
        self.klasor = klasor
        os.makedirs(klasor, exist_ok=True)
        self.yol = os.path.join(klasor, "kayitlar.db")
        self.kilit = threading.RLock()
        eski = os.path.isfile(self.yol) and os.path.getsize(self.yol) > 0
        self.db = sqlite3.connect(self.yol, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if eski and self.db.execute("PRAGMA user_version").fetchone()[0] < 2:
            self.yedekle("guncelleme-oncesi")
            self._surum2()
        self.db.execute("PRAGMA foreign_keys=ON")
        with self.db:
            self.db.executescript(SEMA)
            if not self.db.execute("SELECT 1 FROM ayar WHERE ad='kuruldu'").fetchone():
                for i, ad in enumerate(ILK_ADLAR):
                    with open(os.path.join(okuma.KOK, "sablon", "esya", f"{i + 1:02d}.png"), "rb") as f:
                        self.db.execute("INSERT INTO esya(ad,resim) VALUES(?,?)", (ad, f.read()))
                self.db.execute("INSERT INTO ayar VALUES('kuruldu','1')")
            self.db.execute("PRAGMA user_version=2")

    def _surum2(self):
        """1.x verisi: aynı sunucuda birden çok hesaba izin ver, ağırlık sınırlarını geçmişten öğren."""
        self.db.execute("PRAGMA foreign_keys=OFF")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("CREATE TABLE hesap_yeni(id INTEGER PRIMARY KEY, ad TEXT NOT NULL, "
                            "sunucu INTEGER NOT NULL, fiyat_sunucu INTEGER)")
            self.db.execute("INSERT INTO hesap_yeni SELECT id,ad,sunucu,fiyat_sunucu FROM hesap")
            self.db.execute("DROP TABLE hesap")
            self.db.execute("ALTER TABLE hesap_yeni RENAME TO hesap")
            self.db.execute("CREATE TABLE hesap_agirlik(azami TEXT NOT NULL, hesap_id INTEGER NOT NULL, "
                            "PRIMARY KEY(azami, hesap_id))")
            say = collections.defaultdict(collections.Counter)
            for h, a in self.db.execute("SELECT hesap_id, agirlik FROM kayit").fetchall():
                if azami(a):
                    say[azami(a)][h] += 1
            for a, c in say.items():
                (h, n), diger = c.most_common(1)[0], sum(c.values())
                if n >= 3 and n >= .75 * diger:       # birkaç yanlış kayıt sonucu değiştirmesin
                    self.db.execute("INSERT INTO hesap_agirlik VALUES(?,?)", (a, h))
            self.db.execute("PRAGMA user_version=2")

    def q(self, sql, *a):
        with self.kilit:
            return [dict(r) for r in self.db.execute(sql, a)]

    def yaz(self, sql, *a):
        with self.kilit, self.db:
            return self.db.execute(sql, a)

    def ayar(self, ad, varsayilan=""):
        r = self.q("SELECT deger FROM ayar WHERE ad=?", ad)
        return r[0]["deger"] if r else varsayilan

    def ayar_yaz(self, ad, deger):
        self.yaz("INSERT OR REPLACE INTO ayar VALUES(?,?)", ad, str(deger))

    # ------------------------------------------------------------ okuma kaydı
    def simgeler(self):
        return [(r["id"], cv2.imdecode(np.frombuffer(r["resim"], np.uint8), 1), bool(r["adetli"]))
                for r in self.q("SELECT id,resim,adetli FROM esya")]

    def esya_adi(self, i):
        r = self.q("SELECT ad FROM esya WHERE id=?", i)
        return (r[0]["ad"] if r else "") or f"Adsız #{i}"

    def hesap_bul(self, o):
        """Okunan envanterin hesabı: (hesap satırı | None, neden). Tahmin yürütmez."""
        az = azami(o["agirlik"])
        if az is None:
            return None, "agirlik"
        idler = {r["hesap_id"] for r in self.q("SELECT hesap_id FROM hesap_agirlik WHERE azami=?", az)}
        if idler == {YOKSAY_HESAP}:
            return None, "yoksay"
        hs = [h for h in self.q("SELECT * FROM hesap") if h["id"] in idler]
        if len(hs) > 1:                     # aynı sınırlı iki karakter: sunucu ayırıyorsa onu kullan
            hs = [h for h in hs if h["sunucu"] == o["sunucu"]]
        return (hs[0], "") if len(hs) == 1 else (None, "bilinmiyor")

    def agirlik_ogren(self, agirlik, hesap_id):
        if azami(agirlik):
            self.yaz("INSERT OR IGNORE INTO hesap_agirlik VALUES(?,?)", azami(agirlik), hesap_id)

    def okuma_isle(self, okumalar, zaman=None, eksik_uyar=True):
        """ekran_oku çıktısını kaydeder. ([(tür, mesaj)], [hesabı bilinmeyen okuma]) döner."""
        zaman = zaman or dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        mesaj, gorulen, bekleyen = [], set(), []
        with self.kilit, self.db:
            es = {r["id"]: r for r in self.q("SELECT id,ad,yoksay FROM esya")}
            yoksay = {i for i, r in es.items() if r["yoksay"]}
            for o in okumalar:
                h, neden = self.hesap_bul(o)
                coin = "okunamayan" if o["coin"] is None else bin_ayir(o["coin"])
                if neden == "agirlik":
                    mesaj.append(("hata", f"{coin} coinli envanterin ağırlık yazısı okunamadı, hangi hesap olduğu "
                                  "bilinmediği için kaydedilmedi. Weight satırının önü açık olsun."))
                    continue
                if neden == "yoksay":
                    continue
                if h is None:
                    bekleyen.append(o)
                    mesaj.append(("uyari", f"{coin} coinli envanterin (ağırlık sınırı {azami(o['agirlik'])}) hangi hesaba "
                                  "ait olduğunu bilmiyorum. Aşağıdan seç; bir daha sormam."))
                    continue
                if h["id"] in gorulen:
                    mesaj.append(("uyari", f"{h['ad']}: bu hesabın envanteri ekranda iki kez göründü, ikincisi atlandı."))
                    continue
                gorulen.add(h["id"])
                if o["sorun"]:
                    mesaj.append(("hata", f"{h['ad']}: kaydedilmedi. " + "; ".join(o["sorun"]) + "."))
                    continue
                if o["sunucu"] and o["sunucu"] != h["sunucu"]:
                    self.db.execute("UPDATE hesap SET sunucu=? WHERE id=?", (o["sunucu"], h["id"]))
                    mesaj.append(("bilgi", f"{h['ad']} artık LUNA{o['sunucu']} sunucusunda görünüyor "
                                  f"(önceden LUNA{h['sunucu']}); hesap güncellendi."))
                    h["sunucu"] = o["sunucu"]
                stok = dict(o["esya"])
                uyari = list(o.get("ikaz", []))
                for resim, adet, adetli in o["yeni"]:
                    # aynı okumada diğer pencerede eklenmiş olabilir
                    en = max(((okuma.simge_benzer(resim, r), i) for i, r, _ in self.simgeler()), default=(0, 0))
                    if en[0] >= okuma.ESIK_SIMGE:
                        i = en[1]
                    else:
                        i = self.db.execute("INSERT INTO esya(resim,adetli) VALUES(?,?)",
                                            (cv2.imencode(".png", resim)[1].tobytes(), int(adetli))).lastrowid
                        mesaj.append(("bilgi", f"{h['ad']}: yeni eşya eklendi (Adsız #{i}). "
                                      "Adını Eşyalar ve fiyatlar sekmesinde yazabilirsin."))
                    if adet is None:
                        uyari.append(f"{self.esya_adi(i)} adedi okunamadı, sayılmadı")
                        continue
                    stok[i] = stok.get(i, 0) + adet
                stok = {i: a for i, a in stok.items() if i not in yoksay}
                onceki = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman DESC, id DESC LIMIT 1", h["id"])
                if onceki:
                    e = {i: a for i, a in self.stok(onceki[0]["id"]).items() if i not in yoksay}
                    kayip = [es[i]["ad"] for i in e if i not in stok and es[i]["ad"]]
                    if kayip and o["kapali"]:
                        uyari.append(f"{len(o['kapali'])} slotun üstü kapalıydı; önceki kayıtta olup şimdi görünmeyen: " +
                                     ", ".join(kayip))
                    ag = onceki[0]["agirlik"] in (None, o["agirlik"])
                    if e == stok and onceki[0]["coin"] == o["coin"] and ag:
                        mesaj.append(("bilgi", f"{h['ad']}: değişiklik yok, yeni kayıt eklenmedi."))
                        continue
                k = self.db.execute("INSERT INTO kayit(hesap_id,zaman,coin,agirlik,uyari) VALUES(?,?,?,?,?)",
                                    (h["id"], zaman, o["coin"], o["agirlik"], ". ".join(uyari))).lastrowid
                self.db.executemany("INSERT INTO stok VALUES(?,?,?)", [(k, i, a) for i, a in stok.items()])
                mesaj.append(("iyi", f"{h['ad']} (LUNA{h['sunucu']}): {bin_ayir(o['coin'])} coin ve "
                              f"{len(stok)} çeşit eşya kaydedildi."))
                mesaj += [("uyari", f"{h['ad']}: {u}.") for u in uyari]
            if eksik_uyar and not bekleyen:
                for h in self.q("SELECT * FROM hesap WHERE id IN (SELECT hesap_id FROM kayit)"):
                    if h["id"] not in gorulen:
                        mesaj.append(("bilgi", f"{h['ad']}: envanteri ekranda görünmüyor, bu hesap için kayıt eklenmedi."))
        return mesaj, bekleyen

    # ------------------------------------------------------------ yanlış hesaba yazılmış kayıtlar
    def supheliler(self):
        """Ağırlık sınırı, yazıldığı hesabınkine uymayan kayıtlar; varsa doğru hesap önerisiyle."""
        bilinen = collections.defaultdict(set)
        for r in self.q("SELECT * FROM hesap_agirlik"):
            bilinen[r["azami"]].add(r["hesap_id"])
        dolu = {h for s in bilinen.values() for h in s}
        out = []
        for k in self.q("SELECT k.*, h.ad FROM kayit k JOIN hesap h ON h.id=k.hesap_id ORDER BY k.zaman, k.id"):
            a = azami(k["agirlik"])
            if a is None or k["hesap_id"] in bilinen[a] or (not bilinen[a] and k["hesap_id"] not in dolu):
                continue
            on = [i for i in bilinen[a] if i != YOKSAY_HESAP]
            out.append({"id": k["id"], "zaman": k["zaman"], "coin": k["coin"], "agirlik": k["agirlik"], "hesap": k["ad"],
                        "oneri": on[0] if len(on) == 1 else None})
        return out

    def kayit_tasi(self, kayit_id, hesap_id):
        k = self.q("SELECT * FROM kayit WHERE id=?", kayit_id)
        if not k or not self.q("SELECT 1 FROM hesap WHERE id=?", hesap_id):
            raise Hata("Kayıt ya da hesap bulunamadı. Sayfayı yenileyip yeniden dene.")
        a = azami(k[0]["agirlik"])
        sahip = {r["hesap_id"] for r in self.q("SELECT hesap_id FROM hesap_agirlik WHERE azami=?", a)} if a else set()
        if sahip and hesap_id not in sahip:
            raise Hata(f"{a} ağırlık sınırı başka bir hesaba tanımlı. Önce Hesaplar tablosunda o sınırı “unut”.")
        self.yaz("UPDATE kayit SET hesap_id=? WHERE id=?", hesap_id, kayit_id)
        self.agirlik_ogren(k[0]["agirlik"], hesap_id)

    def esya_sil(self, i):
        r = self.q("SELECT * FROM esya WHERE id=?", i)
        if r and r[0]["ad"]:
            raise Hata("Adı olan eşya silinemez. İstemiyorsan “Yok say” işaretle.")
        self.yaz("DELETE FROM esya WHERE id=?", i)

    def hesaplar(self):
        r = self.q("SELECT * FROM hesap ORDER BY sunucu DESC, id")
        ag = self.q("SELECT * FROM hesap_agirlik ORDER BY azami")
        for h in r:
            h["agirlik"] = [a["azami"] for a in ag if a["hesap_id"] == h["id"]]
        return {"hesaplar": r, "yoksay": [a["azami"] for a in ag if a["hesap_id"] == YOKSAY_HESAP]}

    def stok(self, kayit_id):
        return {r["esya_id"]: r["adet"] for r in self.q("SELECT * FROM stok WHERE kayit_id=?", kayit_id)}

    # ------------------------------------------------------------ hesaplar
    def fiyatlar(self):
        return {(r["esya_id"], r["sunucu"]): r["fiyat"] for r in self.q("SELECT * FROM fiyat")}

    def kazanc(self, t1=None, t2=None):
        zamanlar = [r["zaman"] for r in self.q("SELECT DISTINCT zaman FROM kayit ORDER BY zaman")]
        if not zamanlar:
            return {"zamanlar": [], "hesaplar": []}
        t1, t2 = t1 or zamanlar[0], t2 or zamanlar[-1]
        if t1 > t2:
            t1, t2 = t2, t1
        fy = self.fiyatlar()
        esya = {r["id"]: r for r in self.q("SELECT id,ad,yoksay FROM esya")}

        def deger(stok, sunucu):       # yüzde bir coinlik tam sayı hesabı, sonda yuvarlanır
            t = sum(a * fy[i, sunucu] for i, a in stok.items() if (i, sunucu) in fy and not esya[i]["yoksay"])
            return (t * (100 - KOMISYON) + 50) // 100

        out = []
        for h in self.q("SELECT * FROM hesap ORDER BY sunucu DESC, id"):
            ks = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman, id", h["id"])
            son = [k for k in ks if k["zaman"] <= t2]
            if not son:
                out.append({"ad": h["ad"], "sunucu": h["sunucu"], "var": False})
                continue
            bas = [k for k in ks if k["zaman"] <= t1] or ks[:1]
            b, s = bas[-1], son[-1]
            sb, ss = self.stok(b["id"]), self.stok(s["id"])
            f = h["fiyat_sunucu"] or h["sunucu"]
            cf, dg, db_ = s["coin"] - b["coin"], deger(ss, f), deger(sb, f)
            satir = [{"id": i, "ad": self.esya_adi(i), "adet": ss.get(i, 0), "ilk": sb.get(i, 0),
                      "fiyat": fy.get((i, f)), "deger": deger({i: ss.get(i, 0)}, f) if (i, f) in fy else None}
                     for i in sorted(set(ss) | set(sb)) if not esya[i]["yoksay"]]
            out.append({"ad": h["ad"], "sunucu": h["sunucu"], "var": True, "fiyat_sunucu": f,
                        "ilk_zaman": b["zaman"], "son_zaman": s["zaman"], "ilk_coin": b["coin"], "son_coin": s["coin"],
                        "coin_fark": cf, "stok_deger": dg, "kar": cf + dg, "stok_degisim": dg - db_,
                        "karsilastir": {n: deger(ss, n) for n in SUNUCULAR},
                        "fiyatli": {n: sum((i, n) in fy for i in ss if not esya[i]["yoksay"]) for n in SUNUCULAR},
                        "cesit": sum(not esya[i]["yoksay"] for i in ss), "stok": satir})
        return {"zamanlar": zamanlar, "t1": t1, "t2": t2, "hesaplar": out}

    def gunluk(self):
        hs = self.q("SELECT * FROM hesap ORDER BY sunucu DESC, id")
        gunler, tablolar = {}, []
        for h in hs:
            ks = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman, id", h["id"])
            on = None
            son = {}
            for k in ks:
                k["fark"] = None if on is None else k["coin"] - on
                on = k["coin"]
                son[k["zaman"][:10]] = k["coin"]
            on = None
            for g in sorted(son):
                gunler.setdefault(g, {})[h["id"]] = None if on is None else son[g] - on
                on = son[g]
            tablolar.append({"id": h["id"], "ad": h["ad"], "sunucu": h["sunucu"], "kayitlar": ks[::-1]})
        pivot = []
        for g in sorted(gunler, reverse=True):
            d = [gunler[g].get(h["id"]) for h in hs]
            v = [x for x in d if x is not None]
            pivot.append({"gun": g, "deger": d, "toplam": sum(v) if v else None})
        return {"hesaplar": [h["ad"] for h in hs], "pivot": pivot, "tablolar": tablolar}

    def esyalar(self):
        fy = self.fiyatlar()
        r = self.q("SELECT * FROM esya ORDER BY yoksay, ad='', ad COLLATE NOCASE, id")
        for e in r:
            e["resim"] = base64.b64encode(e["resim"]).decode()
            e["fiyat"] = {n: fy.get((e["id"], n)) for n in SUNUCULAR}
        return r

    def fiyat_yaz(self, esya, sunucu, deger):
        v = sayi(deger)
        if int(sunucu) not in SUNUCULAR:
            raise Hata("Bilinmeyen sunucu.")
        if v is None:
            self.yaz("DELETE FROM fiyat WHERE esya_id=? AND sunucu=?", esya, sunucu)
        else:
            self.yaz("INSERT OR REPLACE INTO fiyat VALUES(?,?,?)", esya, sunucu, v)
        return v

    def hesap_yaz(self, d):
        ad, sv = str(d.get("ad", "")).strip(), int(d["sunucu"])
        fs = int(d["fiyat_sunucu"]) if d.get("fiyat_sunucu") else None
        if not ad:
            raise Hata("Hesap adı boş olamaz.")
        if sv not in SUNUCULAR or fs not in (None,) + SUNUCULAR:
            raise Hata("Sunucu Luna3, Luna4 veya Luna5 olmalı.")
        if self.q("SELECT 1 FROM hesap WHERE ad=? COLLATE NOCASE AND id<>?", ad, d.get("id") or 0):
            raise Hata(f"“{ad}” adında bir hesap zaten var.")
        if d.get("id"):
            self.yaz("UPDATE hesap SET ad=?,sunucu=?,fiyat_sunucu=? WHERE id=?", ad, sv, fs, d["id"])
        else:
            return self.yaz("INSERT INTO hesap(ad,sunucu,fiyat_sunucu) VALUES(?,?,?)", ad, sv, fs).lastrowid
        return d["id"]

    # ------------------------------------------------------------ dışa aktarma
    def yedekle(self, ek=""):
        k = os.path.join(self.klasor, "Yedek")
        os.makedirs(k, exist_ok=True)
        yol = os.path.join(k, f"kayitlar_{dt.datetime.now():%Y-%m-%d_%H%M%S}{'_' + ek if ek else ''}.db")
        hedef = sqlite3.connect(yol)
        with self.kilit:
            self.db.backup(hedef)
        hedef.close()
        return yol

    def excel(self):
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
        wb = Workbook()
        wb.remove(wb.active)

        def sayfa(ad, baslik, satirlar):
            for c in "[]:*?/\\'":
                ad = ad.replace(c, " ")
            w = wb.create_sheet(ad[:31])
            w.append(baslik)
            for r in satirlar:
                w.append(r)
            for row in w.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and c.value[:1] in "=+-@":
                        c.data_type = "s"
                    if isinstance(c.value, int):
                        c.number_format = "#,##0"
                    if isinstance(c.value, dt.datetime):
                        c.number_format = "dd.mm.yyyy hh:mm"
                    elif isinstance(c.value, dt.date):
                        c.number_format = "dd.mm.yyyy"
            for c in w[1]:
                c.font = Font(bold=True)
            for i, c in enumerate(zip(*w.iter_rows(values_only=True)), 1):
                w.column_dimensions[get_column_letter(i)].width = min(45, max(13, *(len(str(x or "")) + 3 for x in c)))
            w.freeze_panes = "A2"

        z = dt.datetime.fromisoformat
        g, k = self.gunluk(), self.kazanc()
        hs = [h for h in k["hesaplar"] if h["var"]]
        sayfa("Kazanç", ["Hesap", "İlk kayıt", "Son kayıt", "İlk coin", "Son coin", "Coin farkı",
                         "Stok değeri (%3 düşülmüş)", "Öngörülen kâr", "Yalnızca stok değişimi", "Fiyat sunucusu"],
              [[h["ad"], z(h["ilk_zaman"]), z(h["son_zaman"]), h["ilk_coin"], h["son_coin"], h["coin_fark"],
                h["stok_deger"], h["kar"], h["stok_degisim"], f"Luna{h['fiyat_sunucu']}"] for h in hs])
        sayfa("Günlük kazanç", ["Gün"] + g["hesaplar"] + ["Toplam"],
              [[z(p["gun"]).date()] + p["deger"] + [p["toplam"]] for p in g["pivot"]])
        for t in g["tablolar"]:
            sayfa(f"Luna{t['sunucu']} {t['ad']}", ["Tarih-saat", "Coin", "Fark", "Ağırlık", "Uyarı"],
                  [[z(r["zaman"]), r["coin"], r["fark"], r["agirlik"], r["uyari"]] for r in t["kayitlar"]])
        sayfa("Stok geçmişi", ["Tarih-saat", "Hesap", "Eşya", "Adet"],
              [[z(r["zaman"]), r["had"], r["ead"] or f"Adsız #{r['esya_id']}", r["adet"]] for r in self.q(
                  "SELECT k.zaman, h.ad had, e.ad ead, s.esya_id, s.adet FROM stok s JOIN kayit k ON k.id=s.kayit_id "
                  "JOIN hesap h ON h.id=k.hesap_id JOIN esya e ON e.id=s.esya_id ORDER BY k.zaman DESC, h.ad, e.ad")])
        sayfa("Fiyatlar", ["Eşya", "Luna3", "Luna4", "Luna5"],
              [[e["ad"] or f"Adsız #{e['id']}"] + [e["fiyat"][n] for n in SUNUCULAR]
               for e in self.esyalar() if not e["yoksay"]])
        kl = os.path.join(self.klasor, "Excel")
        os.makedirs(kl, exist_ok=True)
        yol = os.path.join(kl, f"KO-Envanter_{dt.datetime.now():%Y-%m-%d_%H%M%S}.xlsx")
        wb.save(yol)
        return yol

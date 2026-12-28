"""SQLite kayıtları, kazanç hesabı ve Excel çıktısı."""
import base64
import collections
import datetime as dt
import json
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
  fiyat_sunucu INTEGER, gizli INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS esya(id INTEGER PRIMARY KEY, ad TEXT NOT NULL DEFAULT '', resim BLOB NOT NULL,
  adetli INTEGER NOT NULL DEFAULT 1, yoksay INTEGER NOT NULL DEFAULT 0, izle TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS fiyat(esya_id INTEGER REFERENCES esya(id) ON DELETE CASCADE, sunucu INTEGER,
  fiyat INTEGER NOT NULL, PRIMARY KEY(esya_id, sunucu));
CREATE TABLE IF NOT EXISTS kayit(id INTEGER PRIMARY KEY, hesap_id INTEGER NOT NULL REFERENCES hesap(id),
  zaman TEXT NOT NULL, coin INTEGER NOT NULL, agirlik TEXT, uyari TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS stok(kayit_id INTEGER REFERENCES kayit(id) ON DELETE CASCADE, esya_id INTEGER
  REFERENCES esya(id) ON DELETE CASCADE, adet INTEGER NOT NULL, tahmini INTEGER NOT NULL DEFAULT 0,
  slotlar TEXT NOT NULL DEFAULT '', PRIMARY KEY(kayit_id, esya_id));
CREATE TABLE IF NOT EXISTS ayar(ad TEXT PRIMARY KEY, deger TEXT);
CREATE TABLE IF NOT EXISTS hesap_agirlik(azami TEXT NOT NULL, hesap_id INTEGER NOT NULL,
  PRIMARY KEY(azami, hesap_id));
CREATE TABLE IF NOT EXISTS hesap_isim(id INTEGER PRIMARY KEY, hesap_id INTEGER NOT NULL, resim BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS gider(id INTEGER PRIMARY KEY, ad TEXT NOT NULL, maliyet INTEGER,
  esya_id INTEGER REFERENCES esya(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS bildirim(id INTEGER PRIMARY KEY, esya_id INTEGER UNIQUE REFERENCES esya(id) ON DELETE CASCADE,
  ad TEXT NOT NULL, esik INTEGER NOT NULL, acik INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS bildirim_durum(bildirim_id INTEGER REFERENCES bildirim(id) ON DELETE CASCADE, hesap_id INTEGER,
  adet INTEGER NOT NULL, seviye INTEGER NOT NULL, PRIMARY KEY(bildirim_id, hesap_id));
CREATE TABLE IF NOT EXISTS farm(id INTEGER PRIMARY KEY, hesap_id INTEGER NOT NULL REFERENCES hesap(id),
  yer TEXT NOT NULL DEFAULT '', bas TEXT NOT NULL, son TEXT, bas_kayit INTEGER NOT NULL, veri TEXT NOT NULL DEFAULT '{}');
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
        self.okunan = {}                    # hesap: envanterinin son başarılı okunduğu an (değişiklik olmasa da)
        self.sayim = {}                     # son okuma: {hesap: (stok, adedi bilinmeyen eşyalar)}; stok[None]: coin, 0: kapalı slot var
        eski = os.path.isfile(self.yol) and os.path.getsize(self.yol) > 0
        self.db = sqlite3.connect(self.yol, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        no = self.db.execute("PRAGMA user_version").fetchone()[0]
        if eski and no < 5:
            self.yedekle("guncelleme-oncesi")
            if no < 2:
                self._surum2()
            if no < 3:
                self._surum3()
            if no < 4:
                self._surum4()
            self._surum5()
        self.db.execute("PRAGMA foreign_keys=ON")
        with self.db:
            self.db.executescript(SEMA)
            if not self.db.execute("SELECT 1 FROM ayar WHERE ad='kuruldu'").fetchone():
                for i, ad in enumerate(ILK_ADLAR):
                    with open(os.path.join(okuma.KOK, "sablon", "esya", f"{i + 1:02d}.png"), "rb") as f:
                        self.db.execute("INSERT INTO esya(ad,resim) VALUES(?,?)", (ad, f.read()))
                self.db.execute("INSERT INTO ayar VALUES('kuruldu','1')")
            if not self.db.execute("SELECT 1 FROM ayar WHERE ad='gider_kuruldu'").fetchone():
                self.db.executemany("INSERT INTO gider(ad) VALUES(?)", [("Pot",), ("Spirit of Genie",), ("Genie Hammer",)])
                self.db.execute("INSERT INTO ayar VALUES('gider_kuruldu','1')")
            self.db.execute("PRAGMA user_version=5")

    def _surum5(self):
        """2.3.0: gizlenen hesap. Eski sürüme dönülüp yeniden güncellenmişse sütun zaten vardır."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            sutun = [r["name"] for r in self.db.execute("PRAGMA table_info(hesap)")]
            if sutun and "gizli" not in sutun:
                self.db.execute("ALTER TABLE hesap ADD COLUMN gizli INTEGER NOT NULL DEFAULT 0")
            self.db.execute("PRAGMA user_version=5")

    def _surum4(self):
        """2.1.0: eşyanın izlenmeye başladığı an (yok say kalkınca ya da gidere bağlanınca)."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='esya'").fetchone():
                self.db.execute("ALTER TABLE esya ADD COLUMN izle TEXT NOT NULL DEFAULT ''")
            self.db.execute("PRAGMA user_version=4")

    def _surum3(self):
        """2.0.1: stokta tahmini adet işareti ve eşyanın durduğu slotlar."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='stok'").fetchone():
                self.db.execute("ALTER TABLE stok ADD COLUMN tahmini INTEGER NOT NULL DEFAULT 0")
                self.db.execute("ALTER TABLE stok ADD COLUMN slotlar TEXT NOT NULL DEFAULT ''")
            self.db.execute("PRAGMA user_version=3")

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
        """Okunan envanterin hesabı: (hesap satırı | None, neden). Tahmin yürütmez.
        Önce karakter adına bakar; ad okunamadıysa ağırlık sınırına. İkisi çelişirse sorulur."""
        az = azami(o["agirlik"])
        idler = {r["hesap_id"] for r in self.q("SELECT hesap_id FROM hesap_agirlik WHERE azami=?", az)} if az else set()
        isim, baska = self.isim_bul(o.get("isim"))
        if isim is not None:
            if idler and isim not in idler:
                return None, "bilinmiyor"
            h = self.q("SELECT * FROM hesap WHERE id=?", isim)
            return (h[0], "") if h else (None, "yoksay")
        if az is None:
            return None, "agirlik"
        if idler and idler <= baska:            # sınır tutuyor ama ad başka: yeni bir karakter
            return None, "bilinmiyor"
        if idler == {YOKSAY_HESAP}:
            return None, "yoksay"
        hs = [h for h in self.q("SELECT * FROM hesap") if h["id"] in idler]
        if len(hs) > 1:                     # aynı sınırlı iki karakter: sunucu ayırıyorsa onu kullan
            hs = [h for h in hs if h["sunucu"] == o["sunucu"]]
        return (hs[0], "") if len(hs) == 1 else (None, "bilinmiyor")

    def isim_bul(self, serit):
        """(adı tutan tek hesap | None, adı kesinlikle tutmayan hesaplar)"""
        if serit is None:
            return None, set()
        puan = collections.defaultdict(list)
        for r in self.q("SELECT * FROM hesap_isim"):
            puan[r["hesap_id"]].append(okuma.isim_benzer(serit, cv2.imdecode(np.frombuffer(r["resim"], np.uint8), 0)))
        ayni = sorted(((max(v for v, son in p if son), h) for h, p in puan.items() if any(son for _, son in p)), reverse=True)
        baska = {h for h, p in puan.items() if all(v < okuma.ESIK_ISIM_BASKA for v, _ in p)}
        if ayni and ayni[0][0] >= okuma.ESIK_ISIM and (len(ayni) < 2 or ayni[0][0] - ayni[1][0] >= .03):
            return ayni[0][1], baska
        return None, baska

    def isim_ogren(self, serit, hesap_id, elle=False):
        """Hesabın adını saklar: ilk okumada kendiliğinden, sonra yalnızca kullanıcı hesabı seçtiğinde."""
        ad = okuma.isim_kirp(serit)
        if ad is None or self.isim_bul(serit)[0] is not None or \
                not elle and self.q("SELECT 1 FROM hesap_isim WHERE hesap_id=?", hesap_id):
            return
        self.yaz("INSERT INTO hesap_isim(hesap_id,resim) VALUES(?,?)", hesap_id, cv2.imencode(".png", ad)[1].tobytes())

    def agirlik_ogren(self, agirlik, hesap_id):
        if azami(agirlik):
            self.yaz("INSERT OR IGNORE INTO hesap_agirlik VALUES(?,?)", azami(agirlik), hesap_id)

    def okuma_isle(self, okumalar, zaman=None, eksik_uyar=True):
        """ekran_oku çıktısını kaydeder. ([(tür, mesaj)], [hesabı bilinmeyen okuma]) döner."""
        zaman = zaman or dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        mesaj, gorulen, bekleyen = [], set(), []
        self.sayim = {}
        with self.kilit, self.db:
            es = {r["id"]: r for r in self.q("SELECT id,ad,yoksay FROM esya")}
            gider = {r["esya_id"] for r in self.q("SELECT esya_id FROM gider WHERE esya_id IS NOT NULL")}
            # bildirim için izlenen eşya "yok say" olsa da kaydedilir; farm ve kazançta yine görünmez
            gider |= {r["id"] for r in self.q("SELECT id FROM esya WHERE yoksay=1 AND id IN (SELECT esya_id FROM bildirim)")}
            yoksay = {i for i, r in es.items() if r["yoksay"]} - gider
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
                if o.get("isim") is not None:
                    self.isim_ogren(o["isim"], h["id"])
                if azami(o["agirlik"]):         # adından tanındıysa yeni sınır sorulmadan öğrenilir
                    self.agirlik_ogren(o["agirlik"], h["id"])
                if o["sorun"]:
                    mesaj.append(("hata", f"{h['ad']}: kaydedilmedi. " + "; ".join(o["sorun"]) + "."))
                    continue
                if o["sunucu"] and o["sunucu"] != h["sunucu"]:
                    self.db.execute("UPDATE hesap SET sunucu=? WHERE id=?", (o["sunucu"], h["id"]))
                    mesaj.append(("bilgi", f"{h['ad']} artık LUNA{o['sunucu']} sunucusunda görünüyor "
                                  f"(önceden LUNA{h['sunucu']}); hesap güncellendi."))
                    h["sunucu"] = o["sunucu"]
                stok = dict(o["esya"])
                yerler = {i: dict(y) for i, y in o.get("yerler", {}).items()}
                uyari = []
                for resim, adet, adetli, *yer in o["yeni"]:
                    # aynı okumada diğer pencerede eklenmiş olabilir
                    en = max(((okuma.simge_benzer(resim, r), i) for i, r, _ in self.simgeler()), default=(0, 0))
                    if en[0] >= okuma.ESIK_SIMGE_ACIK:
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
                    if yer:
                        yerler.setdefault(i, {})[yer[0]] = adet
                onceki = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman DESC, id DESC LIMIT 1", h["id"])
                eski = self.stok_tam(onceki[0]["id"]) if onceki else {}
                tahmini, engel = self.tahmin_et(stok, yerler, eski, o, gider, uyari)
                if engel:
                    mesaj.append(("hata", f"{h['ad']}: kaydedilmedi. " + "; ".join(engel) + "."))
                    continue
                self.sayim[h["id"]] = ({**stok, None: o["coin"]}, {b[0] for b in o.get("belirsiz", []) if b[0] not in tahmini} |
                                       ({0} if o["kapali"] else set()))
                stok = {i: a for i, a in stok.items() if i not in yoksay}
                self.okunan[h["id"]] = zaman
                adli = [es[i]["ad"] for i in sorted(tahmini) if i in es and es[i]["ad"] and i not in yoksay]
                if adli:
                    uyari.append("Üstü kapalı slot için son bilinen adet kullanıldı: " + ", ".join(adli))
                if onceki:
                    e = {i: r["adet"] for i, r in eski.items() if i not in yoksay}
                    kayip = [es[i]["ad"] for i in e if i not in stok and es[i]["ad"] and not eski[i]["slotlar"]]
                    if kayip and o["kapali"]:
                        uyari.append(f"{len(o['kapali'])} slotun üstü kapalıydı; önceki kayıtta olup şimdi görünmeyen: " +
                                     ", ".join(kayip))
                    ag = onceki[0]["agirlik"] in (None, o["agirlik"])
                    if e == stok and onceki[0]["coin"] == o["coin"] and ag:
                        mesaj.append(("bilgi", f"{h['ad']}: değişiklik yok, yeni kayıt eklenmedi."))
                        continue
                k = self.db.execute("INSERT INTO kayit(hesap_id,zaman,coin,agirlik,uyari) VALUES(?,?,?,?,?)",
                                    (h["id"], zaman, o["coin"], o["agirlik"], ". ".join(uyari))).lastrowid
                self.db.executemany("INSERT INTO stok VALUES(?,?,?,?,?)", [
                    (k, i, a, int(i in tahmini), json.dumps(yerler[i]) if yerler.get(i) else "") for i, a in stok.items()])
                mesaj.append(("iyi", f"{h['ad']} (LUNA{h['sunucu']}): {bin_ayir(o['coin'])} coin ve "
                              f"{len(stok)} çeşit eşya kaydedildi."))
                mesaj += [("uyari", f"{h['ad']}: {u}.") for u in uyari]
            if eksik_uyar and not bekleyen:
                # son bir günde kaydı olmayan (artık kullanılmayan) hesap için uyarı verme
                sinir = (dt.datetime.fromisoformat(zaman) - dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
                yok = [h["ad"] for h in self.q("SELECT * FROM hesap WHERE gizli=0 AND id IN (SELECT hesap_id FROM kayit WHERE zaman>?)",
                                               sinir) if h["id"] not in gorulen]
                if yok:
                    mesaj.append(("bilgi", "Envanteri ekranda görünmeyen: " + ", ".join(yok) + "."))
        return mesaj, bekleyen

    def tahmin_et(self, stok, yerler, eski, o, gider=(), uyari=None):
        """Üstü kapalı ya da adedi okunamayan slotlarda önceki kaydın adedini kullanır (stok ve yerler'i
        günceller). (tahmini eşya kümesi, giderilemeyen sorunlar) döner. Farm gideri kaydı engellemez, uyarı olur."""
        tahmini, engel = set(), []

        def ekle(i, n, a):
            stok[i] = stok.get(i, 0) + a
            yerler.setdefault(i, {})[n] = a
            tahmini.add(i)
        for i, n, metin in o.get("belirsiz", []):
            r = eski.get(i)
            adet = r and (r["slotlar"].get(n) or (r["adet"] if not r["slotlar"] and i not in stok else None))
            if adet:
                ekle(i, n, adet)
            else:
                (uyari if i in gider else engel).append(metin)
        kapali = set(o.get("kapali_no", []))
        for i, r in eski.items():
            simdi = set(yerler.get(i, {}))
            if simdi - set(r["slotlar"]):       # eşya başka slota taşınmış, eski yeri artık onun değil
                continue
            for n, a in r["slotlar"].items():
                if n in kapali and n not in simdi:
                    ekle(i, n, a)
        return tahmini, engel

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

    def sifirla(self):
        """Tüm kayıtları siler; hesap, eşya adı, fiyat ve ayarlar kalır. Önce yedek alır, yolunu döner."""
        with self.kilit:
            yol = self.yedekle("sifirlama-oncesi")
            self.yaz("DELETE FROM kayit")
            self.yaz("DELETE FROM farm WHERE son IS NULL")      # süren farmın başlangıç kaydı kalmadı
        return yol

    def esya_yoksay(self, i, deger):
        """Yok say kalkınca elde duran adet "düştü" sayılmasın: izleme o an başlar."""
        if deger:
            self.yaz("UPDATE esya SET yoksay=1 WHERE id=?", i)
        else:
            self.yaz("UPDATE esya SET yoksay=0, izle=? WHERE id=? AND yoksay=1",
                     dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), i)

    def golgelileri_birlestir(self):
        """2.2.4-2.3.2: bir bölümü karartılmış slot yeni eşya sanılıyordu. Böyle öğrenilmiş simgeyi asıl
        eşyasına bağlar, adetlerini ona taşır. [(eski ad, asıl ad)] döner."""
        rs = [(i, r) for i, r, _ in self.simgeler()]
        temiz = [(i, r) for i, r in rs if okuma.esit_isik(r)]
        cift = [(i, okuma.golgeli_bul(r, temiz)) for i, r in rs if not okuma.esit_isik(r)]
        cift = [(x, y) for x, y in cift if y is not None]
        if not cift:
            return []
        self.yedekle("birlestirme-oncesi")
        out = []
        for x, y in cift:
            out.append((self.esya_adi(x), None))
            with self.kilit, self.db:
                self._birlestir(x, y)
            out[-1] = (out[-1][0], self.esya_adi(y))
        return out

    def _birlestir(self, x, y):
        a, b = (self.q("SELECT * FROM esya WHERE id=?", i)[0] for i in (x, y))
        for r in self.q("SELECT * FROM stok WHERE esya_id=?", x):
            e = self.q("SELECT * FROM stok WHERE esya_id=? AND kayit_id=?", y, r["kayit_id"])
            yer = {**json.loads(e[0]["slotlar"] or "{}" if e else "{}"), **json.loads(r["slotlar"] or "{}")}
            self.db.execute("INSERT OR REPLACE INTO stok VALUES(?,?,?,?,?)", (
                r["kayit_id"], y, r["adet"] + (e[0]["adet"] if e else 0), max(r["tahmini"], e[0]["tahmini"] if e else 0),
                json.dumps(yer) if yer else ""))
        self.db.execute("INSERT OR IGNORE INTO fiyat SELECT ?,sunucu,fiyat FROM fiyat WHERE esya_id=?", (y, x))
        self.db.execute("UPDATE gider SET esya_id=? WHERE esya_id=?", (y, x))
        self.db.execute("UPDATE OR IGNORE bildirim SET esya_id=? WHERE esya_id=?", (y, x))
        for f in self.q("SELECT id,veri FROM farm"):
            v = json.loads(f["veri"])
            if str(x) in v.get("banka", {}):
                v["banka"][str(y)] = v["banka"].get(str(y), 0) + v["banka"].pop(str(x))
            v.get("duzelt", {}).pop(str(x), None)           # elle düzeltme ayrı sayılan eşyaya göreydi
            es = v.get("durum", {}).get("esya", [])
            eski, asil = (next((s for s in es if s["id"] == i), None) for i in (x, y))
            if eski and asil:
                asil["art"], asil["az"] = asil["art"] + eski["art"], asil["az"] + eski["az"]
                es.remove(eski)
            elif eski:
                eski["id"] = y
            self.db.execute("UPDATE farm SET veri=? WHERE id=?", (json.dumps(v, ensure_ascii=False), f["id"]))
        self.db.execute("DELETE FROM esya WHERE id=?", (x,))
        self.db.execute("UPDATE esya SET ad=?, adetli=? WHERE id=?", (b["ad"] or a["ad"], max(a["adetli"], b["adetli"]), y))

    def esya_sil(self, i):
        r = self.q("SELECT * FROM esya WHERE id=?", i)
        if r and r[0]["ad"]:
            raise Hata("Adı olan eşya silinemez. İstemiyorsan “Yok say” işaretle.")
        self.yaz("DELETE FROM esya WHERE id=?", i)

    def hesaplar(self):
        r = self.q("SELECT * FROM hesap ORDER BY gizli, sunucu DESC, id")
        ag = self.q("SELECT * FROM hesap_agirlik ORDER BY azami")
        for h in r:
            h["agirlik"] = [a["azami"] for a in ag if a["hesap_id"] == h["id"]]
            h["isim"] = [base64.b64encode(a["resim"]).decode() for a in self.q(
                "SELECT resim FROM hesap_isim WHERE hesap_id=? ORDER BY id", h["id"])]
        return {"hesaplar": r, "yoksay": [a["azami"] for a in ag if a["hesap_id"] == YOKSAY_HESAP]}

    def stok(self, kayit_id):
        return {r["esya_id"]: r["adet"] for r in self.q("SELECT * FROM stok WHERE kayit_id=?", kayit_id)}

    def stok_tam(self, kayit_id):
        return {r["esya_id"]: {"adet": r["adet"], "tahmini": r["tahmini"],
                               "slotlar": {int(n): a for n, a in json.loads(r["slotlar"] or "{}").items()}}
                for r in self.q("SELECT * FROM stok WHERE kayit_id=?", kayit_id)}

    def hareket(self, hesap_id, kayitlar, ilk=None):
        """Ardışık kayıtlar arasında azalan (satılan) ve artan (düşen) adetler: {eşya: [azalan, artan]}.
        Tahmini ve üstü kapalı olduğu için görünmeyen eşyalar, yeniden görülene dek beklenir.
        ilk: {eşya: zaman}; o ana dek kaydedilmeyen eşyanın sonraki ilk adedi başlangıç sayılır."""
        ilk = dict(ilk or {})
        adlar = {r["id"]: r["ad"] for r in self.q("SELECT id,ad FROM esya")}
        stok = collections.defaultdict(dict)
        for r in self.q("SELECT s.* FROM stok s JOIN kayit k ON k.id=s.kayit_id WHERE k.hesap_id=?", hesap_id):
            stok[r["kayit_id"]][r["esya_id"]] = (r["adet"], r["tahmini"])
        bilinen, out = None, collections.defaultdict(lambda: [0, 0])
        for k in kayitlar:
            s = stok[k["id"]]
            if bilinen is None:
                bilinen = {i: a for i, (a, _) in s.items()}
                continue
            for i in set(bilinen) | set(s) | set(ilk):
                a, tah = s.get(i, (0, 0))
                gizli = i not in s and ("kapalıydı" in k["uyari"] or "okunamadı" in k["uyari"]) \
                    and (adlar.get(i) or f"Adsız #{i}") in k["uyari"]
                if i in ilk:
                    if k["zaman"] >= ilk[i] and not gizli:
                        bilinen[i] = a
                        del ilk[i]
                    continue
                if tah or gizli:
                    continue
                d = a - bilinen.get(i, 0)
                out[i][d > 0] += abs(d)
                bilinen[i] = a
        return {i: v for i, v in out.items() if any(v)}

    # ------------------------------------------------------------ hesaplar
    def fiyatlar(self):
        return {(r["esya_id"], r["sunucu"]): r["fiyat"] for r in self.q("SELECT * FROM fiyat")}

    def kazanc(self, t1=None, t2=None):
        zamanlar = [r["zaman"] for r in self.q("SELECT DISTINCT zaman FROM kayit WHERE hesap_id IN "
                                               "(SELECT id FROM hesap WHERE gizli=0) ORDER BY zaman")]
        if not zamanlar:
            return {"zamanlar": [], "hesaplar": []}
        t1, t2 = t1 or zamanlar[0], t2 or zamanlar[-1]
        if t1 > t2:
            t1, t2 = t2, t1
        fy = self.fiyatlar()
        esya = {r["id"]: r for r in self.q("SELECT id,ad,yoksay,izle FROM esya")}

        def deger(stok, sunucu):       # yüzde bir coinlik tam sayı hesabı, sonda yuvarlanır
            t = sum(a * fy[i, sunucu] for i, a in stok.items() if (i, sunucu) in fy and not esya[i]["yoksay"])
            return (t * (100 - KOMISYON) + 50) // 100

        out = []
        for h in self.q("SELECT * FROM hesap WHERE gizli=0 ORDER BY sunucu DESC, id"):
            ks = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman, id", h["id"])
            son = [k for k in ks if k["zaman"] <= t2]
            if not son:
                out.append({"ad": h["ad"], "sunucu": h["sunucu"], "var": False})
                continue
            bas = [k for k in ks if k["zaman"] <= t1] or ks[:1]
            b, s = bas[-1], son[-1]
            sb, ss = self.stok(b["id"]), self.stok(s["id"])
            tah = {i for i, r in self.stok_tam(s["id"]).items() if r["tahmini"]}
            f = h["fiyat_sunucu"] or h["sunucu"]
            cf, dg, db_ = s["coin"] - b["coin"], deger(ss, f), deger(sb, f)
            satir = [{"id": i, "ad": self.esya_adi(i), "adet": ss.get(i, 0), "ilk": sb.get(i, 0),
                      "tahmini": i in tah,
                      "fiyat": fy.get((i, f)), "deger": deger({i: ss.get(i, 0)}, f) if (i, f) in fy else None}
                     for i in sorted(set(ss) | set(sb)) if not esya[i]["yoksay"]]
            hrk = [{"id": i, "ad": self.esya_adi(i), "sat": x, "ek": y, "fiyat": fy.get((i, f)),
                    "gelir": deger({i: x}, f) if (i, f) in fy else None}
                   for i, (x, y) in self.hareket(
                       h["id"], ks[ks.index(b):ks.index(s) + 1],
                       {i: r["izle"] for i, r in esya.items() if r["izle"] > b["zaman"]}).items()
                   if esya[i]["ad"] and not esya[i]["yoksay"]]
            hrk.sort(key=lambda r: (-(r["gelir"] or 0), -r["sat"], r["ad"]))
            out.append({"ad": h["ad"], "sunucu": h["sunucu"], "var": True, "hesap": h["id"], "hareket": hrk, "fiyat_sunucu": f,
                        "ilk_zaman": b["zaman"], "son_zaman": s["zaman"], "ilk_coin": b["coin"], "son_coin": s["coin"],
                        "coin_fark": cf, "stok_deger": dg, "kar": cf + dg, "stok_degisim": dg - db_,
                        "karsilastir": {n: deger(ss, n) for n in SUNUCULAR},
                        "fiyatli": {n: sum((i, n) in fy for i in ss if not esya[i]["yoksay"]) for n in SUNUCULAR},
                        "cesit": sum(not esya[i]["yoksay"] for i in ss), "stok": satir})
        return {"zamanlar": zamanlar, "t1": t1, "t2": t2, "hesaplar": out}

    def grafik(self):
        """Grafik sekmesi: gün gün kazanç ve hesap başına coin seyri."""
        g = self.gunluk()
        return {"hesaplar": [{"id": t["id"], "ad": t["ad"]} for t in g["tablolar"]],
                "gunler": [{"gun": p["gun"], "deger": p["deger"], "toplam": p["toplam"]} for p in g["pivot"][::-1]],
                "seyir": [[[r["zaman"], r["coin"]] for r in t["kayitlar"][::-1]] for t in g["tablolar"]]}

    def gunluk(self):
        hs = self.q("SELECT * FROM hesap WHERE gizli=0 ORDER BY sunucu DESC, id")
        gunler, tablolar = {}, []
        for h in hs:
            ks = self.q("SELECT * FROM kayit WHERE hesap_id=? ORDER BY zaman, id", h["id"])
            on = None
            son = {}
            for k in ks:
                k["fark"] = None if on is None else k["coin"] - on
                on = k["coin"]
                son[k["zaman"][:10]] = k["coin"]
            # ilk günün öncesi yok: o günün ilk kaydı başlangıç sayılır (tek kayıt varsa boş kalır)
            on = ks[0]["coin"] if len(ks) > 1 and ks[0]["zaman"][:10] == ks[1]["zaman"][:10] else None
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

    def fiyat_hepsi(self, esya, deger):
        """Aynı fiyatı üç sunucuya birden yazar."""
        return [self.fiyat_yaz(esya, n, deger) for n in SUNUCULAR][0]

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

    def hesap_gizle(self, i, deger):
        """Gizli hesap hiçbir tabloda, toplamda ve Excel'de görünmez; kayıtları silinmez."""
        if deger and self.q("SELECT 1 FROM farm WHERE hesap_id=? AND son IS NULL", i):
            raise Hata("Bu hesapta süren bir farm var. Önce onu bitir, sonra gizle.")
        self.yaz("UPDATE hesap SET gizli=? WHERE id=?", int(deger), i)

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

    def excel(self, farmlar=()):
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
        sayfa("Satışlar", ["Hesap", "Eşya", "Azalan (satılan)", "Artan (düşen)", "Satış fiyatı", "Tahmini gelir"],
              [[h["ad"], r["ad"], r["sat"], r["ek"], r["fiyat"], r["gelir"]] for h in hs for r in h["hareket"]])
        if farmlar:
            sayfa("Farm", ["Hesap", "Slot", "Başlangıç", "Bitiş", "Dakika", "İlk coin", "Son coin", "Coin farkı", "Düşen eşya",
                           "Satılan eşya", "Alınan malzeme", "Gider", "Net kazanç", "Dakikalık", "Saatlik"],
                  [[r["hesap"], r["yer"], z(r["bas"]), z(r["okuma"]), r["dakika"], r["ilk_coin"], r["son_coin"], r["coin_fark"],
                    r["dusen"], -r["satilan"], r["alinan"], -r["gider"], r["net"], r["dk"], r["saat"]] for r in farmlar])
            sayfa("Farm ayrıntısı", ["Başlangıç", "Slot", "Tür", "Ad", "Adet", "Birim fiyat", "Tutar"],
                  [x for r in farmlar for x in
                   [[z(r["bas"]), r["yer"], "Düşen", s["ad"], s["art"], s["fiyat"], s["deger"]] for s in r["esya"] if s["art"]] +
                   [[z(r["bas"]), r["yer"], "Gider", s["ad"], s["kul"], s["maliyet"], s["tutar"]] for s in r["malzeme"] if s["kul"]]])
        for t in g["tablolar"]:
            sayfa(f"Luna{t['sunucu']} {t['ad']}", ["Tarih-saat", "Coin", "Fark", "Ağırlık", "Uyarı"],
                  [[z(r["zaman"]), r["coin"], r["fark"], r["agirlik"], r["uyari"]] for r in t["kayitlar"]])
        sayfa("Stok geçmişi", ["Tarih-saat", "Hesap", "Eşya", "Adet"],
              [[z(r["zaman"]), r["had"], r["ead"] or f"Adsız #{r['esya_id']}", r["adet"]] for r in self.q(
                  "SELECT k.zaman, h.ad had, e.ad ead, s.esya_id, s.adet FROM stok s JOIN kayit k ON k.id=s.kayit_id "
                  "JOIN hesap h ON h.id=k.hesap_id JOIN esya e ON e.id=s.esya_id WHERE h.gizli=0 ORDER BY k.zaman DESC, h.ad, e.ad")])
        sayfa("Fiyatlar", ["Eşya", "Luna3", "Luna4", "Luna5"],
              [[e["ad"] or f"Adsız #{e['id']}"] + [e["fiyat"][n] for n in SUNUCULAR]
               for e in self.esyalar() if not e["yoksay"]])
        kl = os.path.join(self.klasor, "Excel")
        os.makedirs(kl, exist_ok=True)
        yol = os.path.join(kl, f"KO-Farm-Takip_{dt.datetime.now():%Y-%m-%d_%H%M%S}.xlsx")
        wb.save(yol)
        return yol

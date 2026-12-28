"""KO Envanter Defteri: yerel sunucu + pencere. Yalnızca bu bilgisayardan (127.0.0.1) erişilir."""
import base64
import http.server
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser

import cv2
import numpy as np

import bildirim
import ekran
import farm
import guncelle
import okuma
import pencere
import surum
from veri import TUM_ADLAR, YOKSAY_HESAP, Hata, Veri, azami

KLASOR = os.environ.get("KO_KLASOR") or os.path.join(os.path.expanduser("~"), "KO Envanter")
DEVRAL = os.environ.pop("KO_DEVRAL", "")       # güncelleme sonrası: eski kopyanın portu ve anahtarı
TOKEN = DEVRAL.partition(":")[2] or secrets.token_urlsafe(24)


def gunluge_yaz(m):
    try:
        with open(os.path.join(KLASOR, "hata.txt"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + m + "\n")
    except OSError:
        pass


class Program:
    def __init__(self):
        self.v = Veri(KLASOR)
        self.f = farm.Farm(self.v)
        self.b = bildirim.Bildirim(self.v, gunluge_yaz)
        self.f.sabitleri_cevir()
        self.f.banka_cevir()
        self.okuyor = threading.Lock()
        self.son = {"zaman": None, "mesajlar": []}
        b = self.v.golgelileri_birlestir()
        if b:
            self.son = {"zaman": time.strftime("%Y-%m-%d %H:%M:%S"), "mesajlar": [("bilgi", "Yanlışlıkla ayrı sayılan eşya "
                        "asıl eşyasıyla birleştirildi: " + ", ".join(x if x == a else f"{x} → {a}" for x, a in b) + ".")]}
        self.sonraki = None
        self.kapan = threading.Event()
        self.pencereler = set()             # açık arayüz pencereleri
        self.kapandi = None                 # son pencerenin kapandığı an
        self.bekleyen, self.bekleyen_no = [], 0
        self.port = 0
        self.isler, self.sonuclar, self.is_no = queue.Queue(), {}, 0
        self.yardim_son = 0                 # yönetici yardımcısının son görüldüğü an
        self.yardim_gerek = False
        self.guncel = guncelle.Guncelleyici(KLASOR, gunluge_yaz, self.v.yedekle, self.devret)
        self.aralik_kur(int(self.v.ayar("aralik", "0")))

    # ---------------------------------------------------------- okuma
    def goruntuden(self, resimler):
        simge, out = self.v.simgeler(), []
        for im in resimler:
            out += okuma.ekran_oku(im, simge)
        return self.ikaz_ayir(out)

    def ikaz_ayir(self, okumalar):
        """Adı ve fiyatı girilmemiş ya da yok sayılan eşyanın okunamayan adedi sessizce atlanır."""
        onemsiz = {r["id"] for r in self.v.q("SELECT id FROM esya WHERE (yoksay=1 OR ad='') AND "
                                               "id NOT IN (SELECT esya_id FROM gider WHERE esya_id IS NOT NULL "
                                               "UNION SELECT esya_id FROM bildirim WHERE esya_id IS NOT NULL)")}
        fiyatli = {i for i, _ in self.v.fiyatlar()}
        for o in okumalar:
            kalan, o["belirsiz"] = [], []
            for s in o["sorun"]:
                if isinstance(s, tuple):
                    i, yer, n = s
                    if i not in onemsiz or i in fiyatli:
                        o["belirsiz"].append((i, n, f"{self.v.esya_adi(i)} adedi okunamadı ({yer})"))
                else:
                    kalan.append(s)
            o["sorun"] = kalan
        return okumalar

    def devret(self, exe):
        """Güncelleme: yeni kopyayı başlatır, süren okuma bitince bu kopyayı kapatır."""
        guncelle.baslat(exe, f"{self.port}:{TOKEN}")
        self.kapan.set()

    def kaydet(self, okumalar):
        m, self.bekleyen = self.v.okuma_isle(okumalar)
        self.bekleyen_no += 1
        return m + self.b.denetle()

    # ---------------------------------------------------------- simge durumundaki pencereler
    def yardim_var(self):
        return time.time() - self.yardim_son < 25

    def pencere_isi(self, ad, p):
        """Pencereyi açar/kapatır; oyun yönetici yetkisindeyse yardımcıya yaptırır."""
        if not p["yonetici"] or pencere.yonetici_miyim():
            return {"ac": pencere.ac, "kapat": pencere.kapat}[ad](p["h"])
        if not self.yardim_var():
            return False
        self.is_no += 1
        no, olay = self.is_no, threading.Event()
        self.sonuclar[no] = [olay, False]
        self.isler.put({"no": no, "is": ad, "h": p["h"]})
        olay.wait(8)
        return self.sonuclar.pop(no)[1]

    def arkadakileri_oku(self, acik, en):
        """Önü başka pencereyle kapalı oyunları okur: önce yerinden oynatmadan, Windows izin vermezse kısa süre
        öne alarak. en: ekranın tümünden okunanlar. (tüm okumalar, mesajlar) döner."""
        def tam(o):
            return o["coin"] is not None and azami(o["agirlik"]) is not None
        m = []
        if sum(map(tam, en)) >= len(acik):
            return en, m
        for p in acik:
            if not pencere.ortulu(p["h"], ekran.BASLIK):
                continue
            im = ekran.arkadan(p["h"], pencere.alan(p["h"]))
            if im is None:
                yeni, uy = self.kucukleri_oku([p])
            else:
                yeni, uy = self.goruntuden([im]), []
                if not yeni:
                    uy = [("uyari", f"{p['ad']} arkada kalmış, bakıldı ama envanteri açık değil. Envanteri (I) açık bırak.")]
            m += uy
            for o in filter(tam, yeni):
                if any(tam(x) and azami(x["agirlik"]) == azami(o["agirlik"]) and
                       (None in (x["sunucu"], o["sunucu"]) or x["sunucu"] == o["sunucu"]) for x in en):
                    continue                    # zaten okunmuştu
                yarim = [x for x in en if not tam(x)]
                if yarim:                       # aynı envanterin önü kapalı hali
                    en = [x for x in en if x is not yarim[0]]
                en = en + [o]
        return en, m

    def kucukleri_oku(self, kucukler):
        """Küçültülmüş ya da arkada kalmış her oyun penceresini kısa süre öne alıp okur, hemen eski haline
        döndürür. (okumalar, mesajlar)"""
        out, m = [], []
        for p in kucukler:
            if not self.pencere_isi("ac", p):
                self.yardim_gerek = p["yonetici"]
                m.append(("uyari", f"{p['ad']} {'simge durumunda ve açılamadı' if p['kucuk'] else 'arkada kalmış ve öne alınamadı'}." + (
                    " Aşağıdaki “İzin ver” düğmesiyle bir kez izin vermen gerekiyor." if p["yonetici"] else "")))
                continue
            self.yardim_gerek = False
            try:
                time.sleep(2.5)             # eski kare kalmasın; görüntü yenilensin
                bitis = time.time() + 5
                while True:
                    im = ekran.pencere_resmi(pencere.alan(p["h"]))
                    o = self.goruntuden([im]) if im is not None else []
                    if any(r["coin"] is not None for r in o) or time.time() > bitis:
                        break
                    time.sleep(.6)
            finally:
                self.pencere_isi("kapat", p)
            if o:
                out += o
            else:
                m.append(("uyari", f"{p['ad']} açılıp bakıldı ama envanter görünmüyordu. Küçültmeden önce envanteri (I) açık bırak."))
        return out, m

    def acilista_izin(self):
        """Daha önce izin verildiyse ve oyun yönetici yetkisiyle açıksa Windows onayını açılışta ister."""
        if self.v.ayar("yardim", "0") == "1" and self.v.ayar("kucuk", "1") == "1" and not pencere.yonetici_miyim() \
                and any(o["yonetici"] for o in pencere.oyunlar()):
            try:
                self.yardim_iste()
            except Hata:
                pass

    def yardim_iste(self):
        if self.yardim_var() or not ekran.WIN:
            return
        if not pencere.yardimci_baslat(self.port, TOKEN):
            raise Hata("İzin verilmedi. Oyun simge durumundayken okunamaz; ekranda açıkken okuma çalışmaya devam eder.")
        self.v.ayar_yaz("yardim", 1)
        self.yardim_gerek = False

    def oku(self):
        if not self.okuyor.acquire(blocking=False):
            raise Hata("Bir okuma zaten sürüyor, birkaç saniye bekle.")
        try:
            hatalar, en, resim, ek = [], [], None, []
            test = os.environ.get("KO_TEST_GORUNTU")
            oyunlar = pencere.oyunlar() if self.v.ayar("kucuk", "1") == "1" and not test else []
            kucukler = [p for p in oyunlar if p["kucuk"]]
            siyah = False
            for ad, al in ekran.yontemler():
                try:
                    with ekran.kendini_gizle():
                        rs = al()
                    if not rs:
                        raise RuntimeError("görüntü gelmedi")
                except Exception as e:
                    hatalar.append(f"{ad}: {e}")
                    continue
                resim = max(rs, key=lambda r: r.size)
                if all(r.max() < 12 for r in rs):
                    siyah = True
                    hatalar.append(f"{ad}: siyah görüntü")
                    continue
                o = self.goruntuden(rs)
                if len(o) > len(en):
                    en = o
                if en:
                    break
            if resim is not None:
                okuma.png_yaz(os.path.join(KLASOR, "son_goruntu.png"), resim)
            if hatalar:
                gunluge_yaz(" | ".join(hatalar))
            en, ek = self.arkadakileri_oku([p for p in oyunlar if not p["kucuk"]], en)
            if kucukler:
                yeni, ek2 = self.kucukleri_oku(kucukler)
                ek += ek2
                gorulen = {(o["coin"], o["agirlik"]) for o in en}
                en += [o for o in yeni if (o["coin"], o["agirlik"]) not in gorulen]
            if en:
                m = self.kaydet(en) + ek
            elif ek:
                m = ek
            elif resim is None:
                m = [("hata", "Ekran görüntüsü alınamadı (" + "; ".join(hatalar) + ").")]
            elif siyah and resim.max() < 12:
                m = [("hata", "Ekran görüntüsü siyah geldi. Oyunu tam ekran yerine pencere modunda çalıştırıp yeniden dene.")]
            else:
                m = [("hata", "Ekranda envanter penceresi bulunamadı. Envanteri (I) aç, üstünü başka pencere "
                      "kapatmasın.")]
        except Hata as e:
            m = [("hata", str(e))]
        except Exception as e:
            gunluge_yaz(traceback.format_exc())
            m = [("hata", f"Beklenmeyen hata: {e}. Ayrıntı veri klasöründeki hata.txt dosyasında.")]
        finally:
            self.okuyor.release()
        self.son = {"zaman": time.strftime("%Y-%m-%d %H:%M:%S"), "mesajlar": m}
        return self.son

    def aralik_kur(self, dk):
        self.aralik = dk
        self.sonraki = time.time() + dk * 60 if dk else None

    def zamanlayici(self):
        while not self.kapan.wait(1):
            if self.sonraki and time.time() >= self.sonraki:
                self.sonraki = time.time() + self.aralik * 60
                try:
                    self.oku()
                except Hata:
                    pass
            # pencere kapandıysa ve yeniden açılmadıysa programı bitir
            if self.kapandi and not self.pencereler and time.time() - self.kapandi > 6 and not self.guncel.asama:
                self.kapan.set()

    # ---------------------------------------------------------- hesabı bilinmeyen envanter
    def hesap_sec(self, d, sunucu):
        """Seçilen hesabın numarası; yeni_ad verildiyse hesabı açar."""
        if d.get("yeni_ad"):
            return self.v.hesap_yaz({"ad": d["yeni_ad"], "sunucu": sunucu or 4})
        return int(d["hesap"])

    def bekleyen_ata(self, d):
        if int(d["no"]) != self.bekleyen_no or not 0 <= int(d["i"]) < len(self.bekleyen):
            raise Hata("Bu arada yeni bir okuma yapıldı. Listeyi yeniden kontrol et.")
        o = self.bekleyen[int(d["i"])]
        if d.get("yoksay"):
            self.v.agirlik_ogren(o["agirlik"], YOKSAY_HESAP)
            self.v.isim_ogren(o.get("isim"), YOKSAY_HESAP, True)
            m = [("bilgi", f"Ağırlık sınırı {azami(o['agirlik'])} olan karakter bundan sonra atlanacak.")]
        else:
            h = self.hesap_sec(d, o["sunucu"])
            self.v.isim_ogren(o.get("isim"), h, True)
            self.v.agirlik_ogren(o["agirlik"], h)
            m, kalan = self.v.okuma_isle([o], eksik_uyar=False)
            if kalan:
                raise Hata("Aynı ağırlık sınırında birden çok hesap var ve sunucuları da aynı; ayırt edilemiyor.")
            m += self.b.denetle()
        self.bekleyen.pop(int(d["i"]))
        self.bekleyen_no += 1
        self.son = {"zaman": time.strftime("%Y-%m-%d %H:%M:%S"), "mesajlar": m}
        return self.son

    # ---------------------------------------------------------- farm
    def hesabi_oku(self, hesap):
        """Envanterleri okur; istenen hesap okunamadıysa nedeniyle birlikte hata verir. Okuma anını döner."""
        t = farm.simdi()
        m = self.oku()["mesajlar"]
        if self.v.okunan.get(hesap, "") < t:
            ad = self.v.q("SELECT ad FROM hesap WHERE id=?", hesap)[0]["ad"]
            raise Hata(f"{ad} envanteri okunamadı. " + " ".join(x for tur, x in m if tur != "iyi"))
        return self.v.okunan[hesap]

    def farm_baslat(self, d):
        h = int(d.get("hesap") or 0)
        self.f.bos_mu(h)
        self.f.baslat(h, d.get("yer"), self.hesabi_oku(h))
        return {"zaman": self.son["zaman"]}

    def farm_bitir(self, d):
        f = self.f.bul(int(d["id"]))
        if not d.get("okumadan"):
            self.hesabi_oku(f["hesap_id"])
        self.f.bitir(f["id"])
        return {"zaman": self.son["zaman"]}

    # ---------------------------------------------------------- arayüz çağrıları
    def api(self, ad, d):
        v = self.v
        if ad == "durum":
            if d.get("pencere"):
                self.pencereler.add(str(d["pencere"]))
            return {"surum": surum.SURUM, "guncel": self.guncel.durum(),
                    "yardim": {"gerek": self.yardim_gerek and not self.yardim_var(), "var": self.yardim_var(),
                               "oto": v.ayar("yardim", "0") == "1", "kucuk": v.ayar("kucuk", "1") == "1"},
                    "bekleyen": self.bekleyen_no if self.bekleyen else 0,
                    "son": self.son, "aralik": self.aralik, "okuyor": self.okuyor.locked(),
                    "kalan": max(0, round(self.sonraki - time.time())) if self.sonraki else None, "klasor": KLASOR}
        if ad == "oku":
            r = self.oku()
            if self.aralik:
                self.aralik_kur(self.aralik)
            return r
        if ad == "bekleyen":
            return {"no": self.bekleyen_no, "hesaplar": v.hesaplar()["hesaplar"], "liste": [
                {"i": i, "coin": o["coin"], "agirlik": o["agirlik"], "sunucu": o["sunucu"],
                 "resim": base64.b64encode(cv2.imencode(".png", o["resim"])[1]).decode()}
                for i, o in enumerate(self.bekleyen)]}
        if ad == "bekleyen_ata":
            return self.bekleyen_ata(d)
        if ad == "guncel_bak":
            y = self.guncel.denetle()
            return {"surum": y and y["surum"]}
        if ad == "guncelle":
            self.guncel.kur()
            return {}
        if ad == "yardim_is":               # yönetici yardımcısı iş bekler
            self.yardim_son = time.time()
            try:
                i = self.isler.get(timeout=10)
            except queue.Empty:
                i = {}
            self.yardim_son = time.time()
            return {**i, "surum": surum.SURUM}
        if ad == "yardim_sonuc":
            s = self.sonuclar.get(int(d["no"]))
            if s:
                s[1] = bool(d["sonuc"])
                s[0].set()
            return {}
        if ad == "yardim_iste":
            self.yardim_iste()
            return {}
        if ad == "ayar":
            if d["ad"] not in ("yardim", "kucuk"):
                raise Hata("Bilinmeyen ayar.")
            v.ayar_yaz(d["ad"], int(bool(d["deger"])))
            return {}
        if ad == "farm":
            return self.f.liste()
        if ad == "farm_baslat":
            return self.farm_baslat(d)
        if ad == "farm_bitir":
            return self.farm_bitir(d)
        if ad == "farm_duzenle":
            self.f.duzenle(d)
            return {}
        if ad == "farm_sil":
            self.f.sil(int(d["id"]))
            return {}
        if ad == "gider_yaz":
            return {"id": self.f.gider_yaz(d)}
        if ad == "gider_sil":
            self.f.gider_sil(int(d["id"]))
            return {}
        if ad == "bildirimler":
            return {**self.b.liste(), "aralik": self.aralik}
        if ad == "bildirim_ayar":
            self.b.ayar_yaz(d)
            return {}
        if ad == "bildirim_yaz":
            return {"id": self.b.yaz(d)}
        if ad == "bildirim_sil":
            self.b.sil(int(d["id"]))
            return {}
        if ad == "bildirim_dene":
            self.b.gonder("KO Envanter", "Deneme bildirimi. Bunu görüyorsan bildirimler çalışıyor.")
            return {}
        if ad == "grafik":
            return v.grafik()
        if ad == "fiyat_hepsi":
            return {"fiyat": v.fiyat_hepsi(int(d["id"]), d["deger"])}
        if ad == "supheliler":
            return v.supheliler()
        if ad == "kayit_tasi":
            v.kayit_tasi(int(d["id"]), self.hesap_sec(d, d.get("sunucu")))
            return {}
        if ad == "agirlik_unut":
            v.yaz("DELETE FROM hesap_agirlik WHERE azami=? AND hesap_id=?", str(d["azami"]), int(d["id"]))
            if int(d["id"]) == YOKSAY_HESAP:        # "Yeniden sor": adı da unutulmazsa yine atlanır
                v.yaz("DELETE FROM hesap_isim WHERE hesap_id=?", YOKSAY_HESAP)
            return {}
        if ad == "isim_unut":
            v.yaz("DELETE FROM hesap_isim WHERE hesap_id=?", int(d["id"]))
            return {}
        if ad == "sifirla":
            with self.okuyor:               # süren okuma bitsin, araya kayıt girmesin
                return {"yol": v.sifirla()}
        if ad == "esya_sil":
            v.esya_sil(int(d["id"]))
            return {}
        if ad == "aralik":
            dk = int(d["dk"])
            if not 0 <= dk <= 1440:
                raise Hata("Aralık 1 ile 1440 dakika arasında olmalı.")
            v.ayar_yaz("aralik", dk)
            self.aralik_kur(dk)
            return {}
        if ad == "kazanc":
            return v.kazanc(d.get("t1"), d.get("t2"))
        if ad == "gunluk":
            return v.gunluk()
        if ad == "stok":
            return [{"id": i, "ad": v.esya_adi(i), "adet": r["adet"], "tahmini": r["tahmini"]}
                    for i, r in v.stok_tam(int(d["id"])).items()]
        if ad == "kayit_sil":
            v.yaz("DELETE FROM kayit WHERE id=?", int(d["id"]))
            return {}
        if ad == "esyalar":
            return {"esyalar": v.esyalar(), "adlar": TUM_ADLAR}
        if ad == "esya_ad":
            y = str(d["ad"]).strip()[:80]
            if y and v.q("SELECT 1 FROM esya WHERE ad=? COLLATE NOCASE AND id<>?", y, int(d["id"])):
                raise Hata(f"“{y}” adı başka bir simgede kullanılıyor.")
            v.yaz("UPDATE esya SET ad=? WHERE id=?", y, int(d["id"]))
            return {}
        if ad == "esya_yoksay":
            v.esya_yoksay(int(d["id"]), bool(d["deger"]))
            return {}
        if ad == "fiyat":
            return {"fiyat": v.fiyat_yaz(int(d["id"]), int(d["sunucu"]), d["deger"])}
        if ad == "hesaplar":
            return v.hesaplar()
        if ad == "hesap":
            v.hesap_yaz(d)
            return {}
        if ad == "hesap_gizle":
            v.hesap_gizle(int(d["id"]), bool(d["deger"]))
            return {}
        if ad == "excel":
            f = self.f.liste()
            return {"yol": v.excel(f["aktif"] + f["gecmis"])}
        if ad == "yedek":
            return {"yol": v.yedekle()}
        if ad == "klasor":
            pencere.klasor_ac(KLASOR)
            return {"yol": KLASOR}
        if ad == "dene":
            im = cv2.imdecode(np.frombuffer(base64.b64decode(d["resim"]), np.uint8), 1)
            if im is None:
                raise Hata("Bu dosya resim olarak açılamadı. PNG ekran görüntüsü seç.")
            return [{"sunucu": o["sunucu"], "coin": o["coin"], "agirlik": o["agirlik"], "olcek": o["olcek"],
                     "sorun": o["sorun"] + [b[2] for b in o["belirsiz"]], "kapali": o["kapali"], "yeni": len(o["yeni"]),
                     "esya": [{"ad": v.esya_adi(i), "adet": a} for i, a in o["esya"].items()]}
                    for o in self.goruntuden([im])]
        if ad == "kapandi":
            self.pencereler.discard(str(d.get("pencere")))
            self.kapandi = time.time()
            return {}
        raise Hata("Bilinmeyen işlem.")


def sunucu_yap(p, port=0):
    with open(os.path.join(okuma.KOK, "arayuz.html"), encoding="utf-8") as f:
        sayfa = f.read()
    with open(os.path.join(okuma.KOK, "logo.svg"), encoding="utf-8") as f:
        logo = f.read().strip()
    sayfa = sayfa.replace("__IKON__", base64.b64encode(logo.encode()).decode()).replace("__LOGO__", logo)

    class Isle(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def gonder(self, kod, veri, tur="application/json"):
            b = veri.encode() if isinstance(veri, str) else json.dumps(veri, ensure_ascii=False).encode()
            self.send_response(kod)
            self.send_header("Content-Type", tur + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(b)

        def yerel(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if self.yerel() and self.path == "/" + TOKEN:
                return self.gonder(200, sayfa.replace("__TOKEN__", TOKEN), "text/html")
            if self.yerel() and self.path == "/ping":
                return self.gonder(200, {"ko": 1, "surum": surum.SURUM})
            self.gonder(404, {"hata": "yok"})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not self.yerel() or n > 80_000_000:
                    return self.gonder(403, {"hata": "izin yok"})
                d = json.loads(self.rfile.read(n) or b"{}")
                if not secrets.compare_digest(str(d.pop("token", "")), TOKEN):
                    return self.gonder(403, {"hata": "izin yok"})
                ad = self.path.rsplit("/", 1)[-1]
                self.gonder(200, p.api(ad, d))
            except Hata as e:
                self.gonder(400, {"hata": str(e)})
            except PermissionError as e:
                self.gonder(400, {"hata": f"Dosyaya yazılamadı: {e.filename}. Dosya Excel'de açıksa kapat."})
            except Exception as e:
                gunluge_yaz(traceback.format_exc())
                self.gonder(500, {"hata": f"Beklenmeyen hata: {e}"})

    class Sunucu(http.server.ThreadingHTTPServer):
        allow_reuse_address = False         # Windows'ta aynı portu iki kopyanın dinlemesini önler

    s = Sunucu(("127.0.0.1", port), Isle)
    s.daemon_threads = True
    return s


def pencere_ac(url):
    """Edge (yoksa Chrome) ile sekmesiz program penceresi; hiçbiri yoksa varsayılan tarayıcı."""
    if ekran.WIN:
        for kok in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
            for alt in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                y = os.path.join(os.environ.get(kok, ""), alt)
                if os.path.isfile(y):
                    return subprocess.Popen([y, f"--app={url}", "--user-data-dir=" + os.path.join(KLASOR, "pencere"),
                                             "--no-first-run", "--no-default-browser-check",
                                             "--disable-background-mode", "--window-size=1180,860"])
    webbrowser.open(url)
    return None


def kutu(m, tur=0x10):
    if ekran.WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, m, ekran.BASLIK, tur)
    else:
        print(m)


def devral(p):
    """Güncelleme sonrası eski kopyanın portunu bekleyip alır; olmazsa None."""
    try:
        port = int(DEVRAL.partition(":")[0])
    except ValueError:
        return None
    for _ in range(120):
        try:
            return sunucu_yap(p, port)
        except OSError:
            time.sleep(.5)
    return None


def main():
    ekran.dpi_ayarla()
    if len(sys.argv) == 4 and sys.argv[1] == "--yardimci":
        pencere.yardimci(int(sys.argv[2]), sys.argv[3], surum.SURUM)
        return
    os.makedirs(KLASOR, exist_ok=True)
    kilit = os.path.join(KLASOR, "calisiyor.json")
    try:                                    # zaten açıksa ikinci kopya başlatma
        with open(kilit) as f:
            e = json.load(f)
        with urllib.request.urlopen(f"http://127.0.0.1:{int(e['port'])}/ping", timeout=1) as r:
            c = json.load(r)
            if c.get("ko") and not DEVRAL:
                if c.get("surum") != surum.SURUM:
                    kutu("Programın başka bir sürümü şu an açık. Önce onun penceresini kapat, "
                         "10 saniye bekle, sonra bunu yeniden aç.", 0x40)
                    return
                pencere_ac(f"http://127.0.0.1:{int(e['port'])}/{e['token']}")
                return
    except Exception:
        pass
    if DEVRAL:                              # eski kopya veritabanını bırakmadan açma
        bitis = time.time() + 60
        while time.time() < bitis:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{int(DEVRAL.partition(':')[0])}/ping", timeout=1):
                    time.sleep(.5)
            except Exception:
                break
    p = Program()
    s = devral(p) if DEVRAL else None
    devraldi = s is not None
    s = s or sunucu_yap(p)
    p.port = s.server_port
    with open(kilit, "w") as f:
        json.dump({"port": s.server_port, "token": TOKEN}, f)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    threading.Thread(target=p.zamanlayici, daemon=True).start()
    threading.Thread(target=p.guncel.dongu, args=(p.kapan,), daemon=True).start()
    threading.Thread(target=guncelle.eskiyi_temizle, daemon=True).start()
    threading.Thread(target=p.acilista_izin, daemon=True).start()
    url = f"http://127.0.0.1:{s.server_port}/{TOKEN}"
    if os.environ.get("KO_TEST_GORUNTU"):
        print(url, flush=True)
    elif devraldi:                          # açık pencere kendini yeniler; kapatılmışsa yenisini aç
        time.sleep(15)
        if not p.pencereler:
            pencere_ac(url)
    else:
        pencere_ac(url)
    p.kapan.wait()
    with p.okuyor:                          # süren okuma bitsin
        pass
    s.shutdown()
    s.server_close()
    if not p.guncel.asama:                  # güncellemede kilit dosyası yeni kopyanındır
        try:
            os.remove(kilit)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        os.makedirs(KLASOR, exist_ok=True)
        gunluge_yaz(traceback.format_exc())
        kutu(f"Program başlatılamadı:\n{e}\n\nAyrıntı: {KLASOR}\\hata.txt")
        sys.exit(1)

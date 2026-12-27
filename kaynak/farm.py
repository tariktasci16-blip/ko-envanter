"""Farm raporu: başlangıç ve bitiş okuması arasında düşen eşya, gider ve dakikalık/saatlik kazanç.

Net = coin farkı + düşen eşya - satılan eşya (parası zaten coinde) + farmda alınan malzeme (parası coinden çıktı)
      - kullanılan malzeme. Pazar komisyonu farmda düşülmez. Biten farm kendi fiyat ve adetlerini saklar; sonraki fiyat değişikliği onu bozmaz."""
import datetime as dt
import json

from veri import KOMISYON, Hata, sayi

BICIM = "%Y-%m-%d %H:%M:%S"


def simdi():
    return dt.datetime.now().strftime(BICIM)


def adet_oku(m):
    try:
        return sayi(m)
    except Hata:
        raise Hata(f"“{m}” geçerli bir adet değil. Yalnızca rakam yaz.") from None


class Farm:
    def __init__(self, v):
        self.v = v

    # ------------------------------------------------------------ gider türleri
    def giderler(self):
        return self.v.q("SELECT * FROM gider ORDER BY id")

    def gider_yaz(self, d):
        v, ad, i = self.v, str(d.get("ad", "")).strip()[:60], d.get("id")
        maliyet, esya = sayi(d.get("maliyet")), int(d["esya_id"]) if d.get("esya_id") else None
        if not ad:
            raise Hata("Giderin adını yaz, örneğin Pot.")
        if v.q("SELECT 1 FROM gider WHERE ad=? COLLATE NOCASE AND id<>?", ad, i or 0):
            raise Hata(f"“{ad}” zaten listede var.")
        if esya:
            r = v.q("SELECT yoksay FROM esya WHERE id=?", esya)
            if not r:
                raise Hata("Seçilen simge bulunamadı. Sayfayı yenileyip yeniden dene.")
            b = v.q("SELECT id,ad FROM gider WHERE esya_id=?", esya)
            if b and b[0]["id"] != i:
                raise Hata(f"Bu simge “{b[0]['ad']}” giderine bağlı.")
            if not b and r[0]["yoksay"]:         # şimdiye dek kaydedilmiyordu; ilk görülen adet başlangıç olsun
                v.yaz("UPDATE esya SET izle=? WHERE id=?", simdi(), esya)
        if i:
            v.yaz("UPDATE gider SET ad=?,maliyet=?,esya_id=? WHERE id=?", ad, maliyet, esya, int(i))
            return int(i)
        return v.yaz("INSERT INTO gider(ad,maliyet,esya_id) VALUES(?,?,?)", ad, maliyet, esya).lastrowid

    def gider_sil(self, i):
        self.v.yaz("DELETE FROM gider WHERE id=?", i)

    # ------------------------------------------------------------ farm kaydı
    def sabitleri_cevir(self):
        """2.3.0 ve öncesinde elle yazılan "kullanılan" sabitti, sonraki azalmalar sayılmazdı. Süren farmda
        ekrandaki sayı aynı kalacak biçimde farka çevrilir."""
        for r in self.v.q("SELECT id FROM farm WHERE son IS NULL"):
            f = self.bul(r["id"])
            eski = {no: el["kul"] for no, el in f["veri"].get("gider", {}).items() if el.get("kul") is not None}
            for no, kul in eski.items():
                try:
                    self.duzenle({"id": f["id"], "alan": "kul", "no": no, "deger": str(kul)})
                except Hata:                     # kayıtları silinmiş farm ya da silinmiş malzeme
                    pass

    def banka_cevir(self):
        """2.4.0 ve öncesinde azalandan fazla banka adedi düşene ekleniyordu. Elle yazılmış düşen sayıları o
        fazlalığın üstüne yazılmıştı; bir kez, ekranda görünen sayı aynı kalacak biçimde düzeltilir."""
        if self.v.ayar("banka_ayri"):
            return
        for r in self.v.q("SELECT id FROM farm"):
            f = self.bul(r["id"])
            a, degisti = f["veri"], False
            try:
                esya = self.rapor(f)["esya"]
            except Hata:                         # kayıtları silinmiş farm
                continue
            for e in esya:
                el, fazla = a.get("duzelt", {}).get(str(e["id"]), {}), e["banka"] - e["az"]
                if "art" in el and fazla > 0:
                    el["art"] = max(0, e["sayilan"]["art"] + fazla + el["art"]) - e["sayilan"]["art"]
                    degisti = True
                    if not el["art"]:
                        del el["art"]
                    if not el:
                        del a["duzelt"][str(e["id"])]
            if degisti:
                self.veri_yaz(f)
        self.v.ayar_yaz("banka_ayri", "1")

    def bul(self, i):
        r = self.v.q("SELECT f.*, h.ad hesap, h.sunucu, h.fiyat_sunucu FROM farm f JOIN hesap h ON h.id=f.hesap_id "
                     "WHERE f.id=?", i)
        if not r:
            raise Hata("Farm kaydı bulunamadı. Sayfayı yenileyip yeniden dene.")
        r[0]["veri"] = json.loads(r[0]["veri"])
        return r[0]

    def veri_yaz(self, f):
        self.v.yaz("UPDATE farm SET veri=? WHERE id=?", json.dumps(f["veri"], ensure_ascii=False), f["id"])

    def bos_mu(self, hesap_id):
        if not self.v.q("SELECT 1 FROM hesap WHERE id=?", hesap_id):
            raise Hata("Önce hesabı seç.")
        if self.v.q("SELECT 1 FROM farm WHERE hesap_id=? AND son IS NULL", hesap_id):
            raise Hata("Bu hesapta süren bir farm var. Önce onu bitir.")

    def baslat(self, hesap_id, yer, zaman):
        """Hesabın az önce okunmuş son kaydını başlangıç alır."""
        self.bos_mu(hesap_id)
        k = self.v.q("SELECT id FROM kayit WHERE hesap_id=? ORDER BY zaman DESC, id DESC LIMIT 1", hesap_id)
        if not k:
            raise Hata("Bu hesabın kaydı yok. Envanteri açıp yeniden dene.")
        return self.v.yaz("INSERT INTO farm(hesap_id,yer,bas,bas_kayit) VALUES(?,?,?,?)", hesap_id,
                          str(yer or "").strip()[:60], zaman, k[0]["id"]).lastrowid

    def canli(self, f):
        """Süren farmın şu ana dek okunan durumu; bitirirken saklanan da budur."""
        v = self.v
        ks = v.q("SELECT * FROM kayit WHERE hesap_id=? AND id>=? ORDER BY zaman, id", f["hesap_id"], f["bas_kayit"])
        if not ks:
            raise Hata("Bu farmın kayıtları silinmiş, rapor çıkarılamıyor. Farmı sil.")
        es = {r["id"]: r for r in v.q("SELECT id,ad,yoksay,izle FROM esya")}
        gider = self.giderler()
        bagli = {g["esya_id"] for g in gider if g["esya_id"]}
        hrk = v.hareket(f["hesap_id"], ks, {i: r["izle"] for i, r in es.items() if r["izle"] > f["bas"]})
        fy, sunucu = v.fiyatlar(), f["fiyat_sunucu"] or f["sunucu"]
        son = max(ks[-1]["zaman"], v.okunan.get(f["hesap_id"], ""), f["bas"])
        return son, {
            "coin": [ks[0]["coin"], ks[-1]["coin"]], "uyari": ks[-1]["uyari"],
            "esya": [{"id": i, "ad": v.esya_adi(i), "az": az, "art": art, "fiyat": fy.get((i, sunucu))}
                     for i, (az, art) in hrk.items() if i not in bagli and not es[i]["yoksay"]],
            "malzeme": [{"id": g["id"], "ad": g["ad"], "maliyet": g["maliyet"], "esya_id": g["esya_id"],
                         "az": hrk.get(g["esya_id"], (0, 0))[0], "art": hrk.get(g["esya_id"], (0, 0))[1]} for g in gider]}

    def rapor(self, f):
        a = f["veri"]
        r = {k: f[k] for k in ("id", "hesap", "hesap_id", "yer", "bas", "son")}
        son, d = (f["son"], a["durum"]) if f["son"] else self.canli(f)
        tasi = a.get("azalan") == "tasi"
        esya, dusen, satilan = [], 0, 0
        for e in d["esya"]:
            p = e["fiyat"]
            # bankadaki adet hâlâ kullanıcının: azalanın o kadarı satış değildir; düşen ve azalan sayısını değiştirmez
            # elle düzeltme fark olarak saklanır: sonraki okumalarda sayılanlar üstüne eklenir
            el = a.get("duzelt", {}).get(str(e["id"]), {})
            az = max(0, e["az"] + el.get("az", 0))
            b = a.get("banka", {}).get(str(e["id"]), az if tasi else 0)
            e = {**e, "banka": b, "az": az, "art": max(0, e["art"] + el.get("art", 0)), "elle": sorted(el),
                 "sayilan": {"az": e["az"], "art": e["art"]}}
            e = {**e, "deger": None if p is None else e["art"] * p}
            if p is not None:
                dusen += e["deger"]
                satilan += max(0, e["az"] - b) * p
            esya.append(e)
        esya.sort(key=lambda e: (e["deger"] is not None, -(e["deger"] or 0), e["ad"]))
        malzeme, gider, alinan = [], 0, 0
        for g in d["malzeme"]:
            el = a.get("gider", {}).get(str(g["id"]), {})
            ek = [{**x, "bekliyor": x["zaman"] > son} for x in a.get("eklenen", {}).get(str(g["id"]), [])]
            konan = sum(x["adet"] for x in ek if not x["bekliyor"])     # okumada henüz görülmeyen paket beklesin
            # elle yazılan paket varsa: kullanılan = baştaki + konan - şimdiki
            kul = max(0, konan + g["az"] - g["art"]) if ek else g["az"]
            kul_elle = el.get("kul") is not None or "kul_fark" in el
            fazla = max(0, g["art"] - g["az"] - konan) if ek and not kul_elle else 0
            sayilan = kul                        # elle yazılan fark olarak saklanır, sonraki azalmalar üstüne eklenir
            kul = el["kul"] if el.get("kul") is not None else max(0, kul + el.get("kul_fark", 0))
            al = el.get("al")
            if al is None and ek:                # konan paket kazanç değildir
                al = 0
            if al is None:                       # envanterdeki fark + kullanılan = alınan
                al = max(0, g["art"] - g["az"] + kul) if g["esya_id"] else 0
            m = g["maliyet"]
            gider += kul * (m or 0)
            alinan += al * (m or 0)
            malzeme.append({**g, "kul": kul, "al": al, "eklenen": ek, "fazla": fazla, "elle": bool(el), "kul_elle": kul_elle, "sayilan": sayilan,
                             "tutar": None if m is None else kul * m})
        t = [dt.datetime.strptime(x, BICIM) for x in (f["bas"], son)]
        dakika = a.get("dakika") or round((t[1] - t[0]).total_seconds() / 60, 1)
        fark = d["coin"][1] - d["coin"][0]
        net = fark + dusen - satilan + alinan - gider
        hiz = dakika >= 1
        return {**r, "okuma": son, "dakika": dakika, "dakika_elle": bool(a.get("dakika")),
                "ilk_coin": d["coin"][0], "son_coin": d["coin"][1], "coin_fark": fark, "dusen": dusen, "satilan": satilan,
                "alinan": alinan, "gider": gider, "net": net, "dk": round(net / dakika) if hiz else None,
                "saat": round(net * 60 / dakika) if hiz else None, "esya": esya, "malzeme": malzeme, "uyari": d["uyari"],
                # coin bu kadar artmamış: satılmamış olabilir (pazarda satılanın komisyonu payı bırakılır)
                "tasindi_mi": satilan * (100 - KOMISYON) > 100 * max(0, fark + alinan),
                "eksik": [e["ad"] for e in esya if e["fiyat"] is None and e["art"]] +
                         [m["ad"] for m in malzeme if m["maliyet"] is None and m["kul"]]}

    def bitir(self, i):
        f = self.bul(i)
        if f["son"]:
            raise Hata("Bu farm zaten bitmiş.")
        son, f["veri"]["durum"] = self.canli(f)
        with self.v.kilit:
            self.veri_yaz(f)
            self.v.yaz("UPDATE farm SET son=? WHERE id=?", son, i)

    def duzenle(self, d):
        f = self.bul(int(d["id"]))
        a, alan, deger = f["veri"], d["alan"], d.get("deger")
        if alan == "yer":
            return self.v.yaz("UPDATE farm SET yer=? WHERE id=?", str(deger or "").strip()[:60], f["id"])
        if alan == "banka":
            adet = adet_oku(deger)
            a.setdefault("banka", {})[str(int(d["no"]))] = adet or 0
        elif alan in ("art", "az"):
            no, adet = str(int(d["no"])), adet_oku(deger)
            e = next((x for x in self.rapor(f)["esya"] if str(x["id"]) == no), None)
            if e is None:
                raise Hata("Bu eşya raporda yok. Sayfayı yenileyip yeniden dene.")
            el = a.setdefault("duzelt", {}).setdefault(no, {})
            el.pop(alan, None)
            if adet is not None and adet != e["sayilan"][alan]:
                el[alan] = adet - e["sayilan"][alan]
            if not el:
                del a["duzelt"][no]
        elif alan == "kaldir":                   # çöp eşya: satılınca parası zaten coin farkında
            no = int(d["no"])
            if not f["son"]:
                return self.v.esya_yoksay(no, True)     # sonraki okuma ve farmlarda da çıkmaz
            a["durum"]["esya"] = [x for x in a["durum"]["esya"] if x["id"] != no]
        elif alan == "dakika":
            a["dakika"] = adet_oku(deger) or None
        elif alan == "kul":
            no, adet = str(int(d["no"])), adet_oku(deger)
            m = next((x for x in self.rapor(f)["malzeme"] if str(x["id"]) == no), None)
            if m is None:
                raise Hata("Bu malzeme raporda yok. Sayfayı yenileyip yeniden dene.")
            el = a.setdefault("gider", {}).setdefault(no, {})
            el.pop("kul", None)
            el.pop("kul_fark", None)
            if adet is not None and adet != m["sayilan"]:
                el["kul_fark"] = adet - m["sayilan"]
            if all(x is None for x in el.values()):
                del a["gider"][no]
        elif alan == "al":
            a.setdefault("gider", {}).setdefault(str(int(d["no"])), {})[alan] = adet_oku(deger)
            if all(x is None for x in a["gider"][str(int(d["no"]))].values()):
                del a["gider"][str(int(d["no"]))]
        elif alan == "ekle":
            adet, no = adet_oku(deger), int(d["no"])
            if not adet:
                raise Hata("Kaç adet eklediğini yaz, örneğin 10.")
            if no not in {g["id"] for g in self.giderler() if g["esya_id"]}:
                raise Hata("Önce Giderler sekmesinde bu malzemeyi çantadaki simgesine bağla.")
            a.setdefault("eklenen", {}).setdefault(str(no), []).append({"adet": adet, "zaman": f["son"] or simdi()})
        elif alan == "ekle_sil":
            ek = a.get("eklenen", {}).get(str(int(d["no"])), [])
            i = int(deger)
            if not 0 <= i < len(ek) or ek[i]["zaman"] != d.get("zaman"):
                raise Hata("Bu ekleme bulunamadı. Sayfayı yenileyip yeniden dene.")
            ek.pop(i)
        elif alan in ("fiyat", "maliyet"):
            p, no = sayi(deger), int(d["no"])
            if f["son"]:                         # biten farmın kendi fiyatı değişir
                for x in a["durum"]["esya" if alan == "fiyat" else "malzeme"]:
                    if x["id"] == no:
                        x[alan] = p
            elif alan == "maliyet":
                self.v.yaz("UPDATE gider SET maliyet=? WHERE id=?", p, no)
            else:
                self.v.fiyat_yaz(no, f["fiyat_sunucu"] or f["sunucu"], p)
        else:
            raise Hata("Bilinmeyen alan.")
        self.veri_yaz(f)

    def sil(self, i):
        self.v.yaz("DELETE FROM farm WHERE id=?", i)

    def liste(self):
        out, bozuk = [], []
        for r in self.v.q("SELECT f.id FROM farm f JOIN hesap h ON h.id=f.hesap_id WHERE h.gizli=0 "
                          "ORDER BY f.bas DESC, f.id DESC"):
            f = self.bul(r["id"])
            try:
                out.append(self.rapor(f))
            except Hata as e:
                bozuk.append({"id": f["id"], "hesap": f["hesap"], "bas": f["bas"], "hata": str(e)})
        yer = {}
        for r in out:
            if r["son"] and r["dakika"] >= 1:
                y = yer.setdefault((r["yer"] or "Adsız slot").casefold(), {"yer": r["yer"] or "Adsız slot", "say": 0, "dakika": 0, "net": 0})
                y["say"] += 1
                y["dakika"] = round(y["dakika"] + r["dakika"], 1)
                y["net"] += r["net"]
        for y in yer.values():
            y["saat"] = round(y["net"] * 60 / y["dakika"])
        return {"aktif": [r for r in out if not r["son"]], "gecmis": [r for r in out if r["son"]], "bozuk": bozuk,
                "slotlar": sorted(yer.values(), key=lambda y: -y["saat"]), "giderler": self.giderler(),
                "hesaplar": [h for h in self.v.hesaplar()["hesaplar"] if not h["gizli"]]}

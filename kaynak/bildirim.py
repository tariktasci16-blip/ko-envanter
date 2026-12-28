"""Pot, Wolf gibi malzeme belirlenen sayının altına düşünce telefona ntfy.sh bildirimi gönderir.

Kanal adı yalnızca kullanıcının kendi veri dosyasında durur. Her düşüş bir kez bildirilir (azaldı, sonra bitti);
adet yeniden sınıra çıkınca uyarı da yeniden kurulur. Emin olunamayan adet için bildirim gönderilmez."""
import json
import re
import urllib.request

from veri import Hata, bin_ayir, sayi

ADRES = "https://ntfy.sh/"


def kanal_oku(m):
    """'ntfy.sh/ad', 'https://ntfy.sh/ad' ya da 'ad' -> 'ad'; boş -> ''"""
    t = re.sub(r"^(https?://)?ntfy\.sh/", "", str(m or "").strip(), flags=re.I).strip("/")
    if t and not re.fullmatch(r"[-_A-Za-z0-9]{1,64}", t):
        raise Hata("Kanal adı geçersiz. ntfy.sh/kanal-adi biçiminde yaz; Türkçe harf ve boşluk olmaz.")
    return t


class Bildirim:
    def __init__(self, v, gunluk=lambda m: None):
        self.v, self.gunluk = v, gunluk

    # ------------------------------------------------------------ ayarlar
    def liste(self):
        v = self.v
        r = v.q("SELECT * FROM bildirim ORDER BY id")
        for b in r:
            b["son"] = v.q("SELECT h.ad, d.adet FROM bildirim_durum d JOIN hesap h ON h.id=d.hesap_id "
                           "WHERE d.bildirim_id=? AND h.gizli=0 ORDER BY h.id", b["id"])
        cantada = {}
        for stok, _ in v.sayim.values():
            for i, a in stok.items():
                if i is not None:
                    cantada[i] = cantada.get(i, 0) + a
        return {"liste": r, "kanal": v.ayar("ntfy"), "hesap": int(v.ayar("ntfy_hesap", "0")), "cantada": cantada,
                "hesaplar": v.q("SELECT id,ad FROM hesap WHERE gizli=0 ORDER BY id")}

    def ayar_yaz(self, d):
        if "kanal" in d:
            self.v.ayar_yaz("ntfy", kanal_oku(d["kanal"]))
        if "hesap" in d:
            self.v.ayar_yaz("ntfy_hesap", int(d["hesap"] or 0))

    def yaz(self, d):
        v, i = self.v, d.get("id")
        if not i and d.get("coin"):              # Maestro pot gibi coinden harcayanlar için
            if v.q("SELECT 1 FROM bildirim WHERE esya_id IS NULL"):
                raise Hata("Coin zaten listede.")
            return v.yaz("INSERT INTO bildirim(esya_id,ad,esik) VALUES(NULL,'Coin',1000000)").lastrowid
        if not i:
            e = v.q("SELECT ad FROM esya WHERE id=?", int(d["esya_id"]))
            if not e:
                raise Hata("Seçilen simge bulunamadı. Sayfayı yenileyip yeniden dene.")
            if v.q("SELECT 1 FROM bildirim WHERE esya_id=?", int(d["esya_id"])):
                raise Hata("Bu simge zaten listede.")
            g = v.q("SELECT ad FROM gider WHERE esya_id=?", int(d["esya_id"]))
            ad = g[0]["ad"] if g else e[0]["ad"] or "Pot"
            return v.yaz("INSERT INTO bildirim(esya_id,ad,esik) VALUES(?,?,100)", int(d["esya_id"]), ad).lastrowid
        ad, esik = str(d.get("ad", "")).strip()[:60], sayi(d.get("esik"))
        if not ad:
            raise Hata("Bildirimde görünecek adı yaz, örneğin Büyük pot.")
        if not esik:
            raise Hata("Kaçın altına düşünce haber vereceğimi yaz, örneğin 200.")
        with v.kilit:
            v.yaz("UPDATE bildirim SET ad=?,esik=?,acik=? WHERE id=?", ad, esik, int(bool(d.get("acik"))), int(i))
            if not d.get("acik"):                # yeniden seçilince baştan izlensin
                v.yaz("DELETE FROM bildirim_durum WHERE bildirim_id=?", int(i))
        return int(i)

    def sil(self, i):
        self.v.yaz("DELETE FROM bildirim WHERE id=?", i)

    # ------------------------------------------------------------ gönderme
    def gonder(self, baslik, metin):
        kanal = self.v.ayar("ntfy")
        if not kanal:
            raise Hata("Önce ntfy kanalını yaz.")
        veri = json.dumps({"topic": kanal, "title": baslik, "message": metin, "priority": 4, "tags": ["warning"]}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(ADRES, veri, {"Content-Type": "application/json"}), timeout=8) as r:
                r.read()
        except OSError as e:                     # URLError, HTTPError ve zaman aşımı da OSError'dur
            self.gunluk(f"ntfy: {e}")
            raise Hata("Bildirim gönderilemedi. İnternet bağlantını kontrol et.") from None

    def denetle(self):
        """Son okumadaki adetlere bakar, sınırın altına yeni düşenleri bildirir. Mesaj listesi döner."""
        v, satir, durum = self.v, [], []
        secili = int(v.ayar("ntfy_hesap", "0"))
        for h, (stok, belirsiz) in v.sayim.items():
            if secili and h != secili:
                continue
            for b in v.q("SELECT * FROM bildirim WHERE acik=1"):
                adet = stok.get(b["esya_id"], 0)
                e = v.q("SELECT * FROM bildirim_durum WHERE bildirim_id=? AND hesap_id=?", b["id"], h)
                if b["esya_id"] in belirsiz or not adet and (not e or 0 in belirsiz):
                    continue                     # adedi belli değil ya da bu karakter onu hiç taşımadı
                seviye = 2 if not adet else 1 if adet < b["esik"] else 0
                if seviye > (e[0]["seviye"] if e else 0):
                    ad = v.q("SELECT ad FROM hesap WHERE id=?", h)[0]["ad"]
                    satir.append(f"{ad}: {b['ad']} " + (
                        f"azaldı, {bin_ayir(adet)} kaldı (sınır {bin_ayir(b['esik'])})." if adet else "bitti."))
                    durum.append((b["id"], h, adet, seviye))
                else:
                    self._durum(b["id"], h, adet, seviye)
        if not satir or not v.ayar("ntfy"):
            return [("uyari", s + " Telefona haber vermem için Farm > Bildirimler'de kanalını yaz.") for s in satir]
        try:
            self.gonder("KO Farm Takip", "\n".join(satir))
        except Hata as e:                        # durum yazılmadı: sonraki okumada yeniden denenir
            return [("uyari", s) for s in satir] + [("hata", str(e) + " Sonraki okumada yeniden denenecek.")]
        for d in durum:
            self._durum(*d)
        return [("uyari", s + " Telefonuna bildirim gönderildi.") for s in satir]

    def _durum(self, bildirim, hesap, adet, seviye):
        self.v.yaz("INSERT OR REPLACE INTO bildirim_durum VALUES(?,?,?,?)", bildirim, hesap, adet, seviye)

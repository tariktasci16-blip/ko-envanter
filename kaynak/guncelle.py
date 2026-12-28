"""GitHub Releases üzerinden güncelleme: denetle, indir, doğrula, exe'yi değiştir.

Kullanıcı düğmeye basmadan hiçbir şey indirilmez. Hiçbir kişisel veri gönderilmez.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import surum
from veri import Hata

DOSYA = "KO-Envanter.exe"    # değiştirme: kurulu eski sürümler güncellemeyi bu adla arar
EN_BUYUK = 400_000_000


def paketli():
    return bool(getattr(sys, "frozen", False))


def sayisal(s):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", s or "")
    return tuple(map(int, m.groups())) if m else None


def _ac(url, sure=15):
    return urllib.request.urlopen(urllib.request.Request(url, headers={
        "User-Agent": "KO-Envanter", "Accept": "application/vnd.github+json" if url.startswith(surum.API) else "*/*"}),
        timeout=sure)


def denetle():
    """Yeni sürüm varsa {surum, not, url, sha256, boyut}, yoksa None."""
    if not surum.DEPO:
        raise Hata("Bu exe'ye GitHub deposu tanımlanmamış. Güncelleme alabilmek için programı GitHub "
                   "sürümler sayfasından bir kez indir.")
    try:
        with _ac(f"{surum.API}/repos/{surum.DEPO}/releases/latest") as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Hata("GitHub'da yayımlanmış sürüm bulunamadı. Depo gizli (private) ya da adı değişmiş olabilir.")
        if e.code in (403, 429):
            raise Hata("GitHub şu an çok fazla istek aldığını söylüyor. Bir saat sonra yeniden dene.")
        raise Hata(f"GitHub yanıt vermedi (hata {e.code}). Daha sonra yeniden dene.")
    except (OSError, ValueError):
        raise Hata("Güncelleme denetlenemedi. İnternet bağlantını kontrol et.")
    yeni = sayisal(d.get("tag_name"))
    if not yeni or yeni <= sayisal(surum.SURUM):
        return None
    ek = next((a for a in d.get("assets", []) if a.get("name") == DOSYA), None)
    if not ek:
        raise Hata("Yeni sürüm yayımlanmış ama exe dosyası henüz yüklenmemiş. Birkaç dakika sonra yeniden dene.")
    url, oz = ek.get("browser_download_url", ""), (ek.get("digest") or "").lower()
    if not url.lower().startswith(f"{surum.INDIR}/{surum.DEPO}/releases/download/".lower()):
        raise Hata("İndirme adresi beklenen GitHub deposuna ait değil, güncelleme durduruldu.")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", oz):
        raise Hata("Yeni sürümün doğrulama özeti yok, güvenlik için indirilmedi.")
    return {"surum": ".".join(map(str, yeni)), "not": (d.get("body") or "").strip()[:2000],
            "url": url, "sha256": oz[7:], "boyut": int(ek.get("size") or 0)}


class Guncelleyici:
    """Arka planda denetleme ve kurma; durum() arayüze gider."""

    def __init__(self, klasor, gunluk, yedekle, yeniden_baslat):
        self.klasor, self.gunluk, self.yedekle, self.yeniden_baslat = klasor, gunluk, yedekle, yeniden_baslat
        self.yeni, self.asama, self.yuzde, self.hata = None, "", 0, ""
        self.kilit = threading.Lock()

    def durum(self):
        return {"yeni": self.yeni and {k: self.yeni[k] for k in ("surum", "not", "boyut")},
                "asama": self.asama, "yuzde": self.yuzde, "hata": self.hata}

    def denetle(self):
        self.yeni = denetle()
        return self.yeni

    def dongu(self, kapan):
        """Açılışta ve günde iki kez sessizce bakar."""
        while surum.DEPO and not self.asama:
            try:
                self.denetle()
            except Hata as e:
                self.gunluk(f"Güncelleme denetimi: {e}")
            if kapan.wait(12 * 3600):
                return

    def kur(self):
        if not paketli():
            raise Hata("Güncelleme yalnızca exe sürümünde çalışır.")
        with self.kilit:
            if self.asama:
                return
            if not self.yeni and not self.denetle():
                raise Hata("Program zaten güncel.")
            self.asama, self.yuzde, self.hata = "indiriliyor", 0, ""
        threading.Thread(target=self._kur, daemon=True).start()

    def _kur(self):
        try:
            yol = self.indir(self.yeni)
            self.asama = "kuruluyor"
            self.yedekle("guncelleme-oncesi")
            degistir(yol, sys.executable, self.yeniden_baslat)
        except Hata as e:
            self.hata, self.asama = str(e), ""
        except Exception as e:
            self.gunluk(f"Güncelleme hatası: {e!r}")
            self.hata, self.asama = f"Güncelleme kurulamadı: {e}. Eski sürüm çalışmaya devam ediyor.", ""

    def indir(self, y):
        k = os.path.join(self.klasor, "Guncelleme")
        os.makedirs(k, exist_ok=True)
        yol = os.path.join(k, "yeni.exe")
        oz, n = hashlib.sha256(), 0
        try:
            with _ac(y["url"], 30) as r, open(yol, "wb") as f:
                while b := r.read(1 << 18):
                    n += len(b)
                    if n > EN_BUYUK:
                        raise Hata("İndirilen dosya beklenenden çok büyük, güncelleme durduruldu.")
                    oz.update(b)
                    f.write(b)
                    self.yuzde = min(99, n * 100 // y["boyut"]) if y["boyut"] else 0
        except OSError as e:
            self.gunluk(f"İndirme: {e!r}")
            raise Hata("İndirme yarıda kaldı. İnternet bağlantını ve disk alanını kontrol edip yeniden dene.")
        if oz.hexdigest() != y["sha256"]:
            os.remove(yol)
            raise Hata("İndirilen dosya doğrulanamadı (bozuk ya da eksik). Yeniden dene.")
        return yol


def degistir(yeni, hedef, baslat):
    """Çalışan exe'nin adı değiştirilebilir (silinemez). Yeni exe başlamazsa eskisi geri konur."""
    eski, ara = f"{hedef}.{int(time.time())}.eski", hedef + ".yeni"
    try:
        import shutil
        shutil.copyfile(yeni, ara)          # önce aynı diske; takas yalnızca iki ad değişikliği olsun
        os.replace(hedef, eski)
    except OSError as e:
        raise Hata(f"Exe'nin bulunduğu klasöre yazılamıyor ({os.path.dirname(hedef)}). Programı Masaüstü gibi bir "
                   f"yere taşıyıp yeniden dene. Ayrıntı: {e.strerror}")
    try:
        os.replace(ara, hedef)
        baslat(hedef)
    except Exception:
        try:
            os.remove(hedef)
        except OSError:
            pass
        os.replace(eski, hedef)
        raise
    try:
        os.remove(yeni)
    except OSError:
        pass


def eskiyi_temizle():
    """Güncellemeden kalan eski exe'yi siler; önceki kopya tam kapanana kadar birkaç kez dener."""
    if not paketli():
        return
    for _ in range(30):
        kalan = False
        for y in glob.glob(glob.escape(sys.executable) + "*.eski"):
            try:
                os.remove(y)
            except OSError:
                kalan = True
        if not kalan:
            return
        time.sleep(2)


def baslat(yol, devral):
    """Yeni kopyayı başlatır. devral: 'port:anahtar', açık pencere aynı adresten devam eder."""
    ortam = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
    ortam.update(PYINSTALLER_RESET_ENVIRONMENT="1", KO_DEVRAL=devral)
    p = subprocess.Popen([yol], env=ortam, cwd=os.path.dirname(yol))
    time.sleep(4)
    if p.poll() is not None:
        raise Hata("Yeni sürüm açılamadı (virüs koruması engellemiş olabilir). Eski sürüm geri kondu.")

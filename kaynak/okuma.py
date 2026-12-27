"""Ekran görüntüsünden envanter okuma (yalnızca resim işler, oyuna dokunmaz)."""
import os
import sys

import cv2
import numpy as np

KOK = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
K = 4                      # rakamlar bu büyütmeyle karşılaştırılır
ADIM = 49                  # slot aralığı (1,00 ölçekte piksel)
SUTUN, SATIR = 7, 4
SLOT = 43
# Referans penceredeki noktalar, yenile düğmesinin merkezine göre (1,00 ölçek)
R0 = (1155.0, 376.5)
SLOT0 = (997 - R0[0], 421 - R0[1])
CAPALAR = {"x": (1329.0, 104.0), "baslik": (1169.0, 107.0),
           "weight": (1019.0, 368.0), "cop": (1312.0, 377.0)}

ESIK_CAPA = 0.80
ESIK_RAKAM = 0.72          # bir rakamın en düşük benzerliği
ESIK_FARK = 0.04           # en iyi rakam ile ikinci arasındaki en az fark
ESIK_ADET, ESIK_ADET_FARK = 0.80, 0.07
ESIK_ADET_VAR = 0.72       # altı: slotta adet yazısı yok (kılıç, zırh gibi tek parça eşya)
ESIK_BITIS = 0.60          # bunun altı "burada rakam yok" demektir
ESIK_SIMGE = 0.86
ESIK_SIMGE_FARK = 0.05
ESIK_SIMGE_ACIK = 0.96     # üstü açık slotta aynı eşya en az bu kadar benzer (yalnız rengi farklı parşömenler ~0,94)
ESIK_SIMGE_ACIK_FARK = 0.02
ESIK_KENAR = 0.57          # çerçevenin bir bölümü bundan sönükse slotun bir kısmı karartılmıştır
ESIK_ISIM, ESIK_ISIM_BASKA = 0.90, 0.75      # karakter adı: üstü aynı, altı kesin başka; arası belirsiz
ESIK_YAZI_ISIK = 0.4       # satırın en parlak yerine göre bundan sönük leke karakter sayılmaz


class OkumaHatasi(Exception):
    pass


def png_oku(yol):
    return cv2.imdecode(np.fromfile(yol, np.uint8), cv2.IMREAD_COLOR)


def png_yaz(yol, im):
    cv2.imencode(".png", im)[1].tofile(yol)


_SAB = {}


def sablon(ad):
    if ad not in _SAB:
        im = png_oku(os.path.join(KOK, "sablon", ad + ".png"))
        if im is None:
            raise OkumaHatasi(f"Şablon dosyası eksik: {ad}.png")
        _SAB[ad] = im
    return _SAB[ad]


def parlak(im):
    return im.max(axis=2) if im.ndim == 3 else im


def olcekle(t, s):
    return cv2.resize(t, None, fx=s, fy=s,
                      interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)


# ---------------------------------------------------------------- pencere bulma
class Pencere:
    """Ekrandaki bir envanter penceresi: ekran = o + s * (referans göreli konum)."""

    def __init__(self, im, ox, oy, sx, sy, guven):
        self.im, self.ox, self.oy, self.sx, self.sy, self.guven = im, ox, oy, sx, sy, guven

    def bolge(self, x, y, w, h, k):
        """Göreli (x,y,w,h) bölgesini k büyütmeyle, 1,00 ölçeğe çevrilmiş verir."""
        kucult = k / self.sx < 0.8
        kk = k * 2 if kucult else k
        M = np.array([[self.sx / kk, 0, self.ox + self.sx * (x + .5 / kk) - .5],
                      [0, self.sy / kk, self.oy + self.sy * (y + .5 / kk) - .5]], np.float64)
        r = cv2.warpAffine(self.im, M, (round(w * kk), round(h * kk)),
                           flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
                           borderMode=cv2.BORDER_CONSTANT)
        return cv2.resize(r, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA) if kucult else r


def _yerel_ara(im, t, cx, cy, s, pay):
    en = (-1, 0, 0)
    tt = olcekle(t, s)
    h, w = tt.shape[:2]
    x0, y0 = int(max(0, cx - w / 2 - pay)), int(max(0, cy - h / 2 - pay))
    r = im[y0:int(cy + h / 2 + pay) + 1, x0:int(cx + w / 2 + pay) + 1]
    if r.shape[0] < h or r.shape[1] < w:
        return en
    m = cv2.matchTemplate(r, tt, cv2.TM_CCOEFF_NORMED)
    _, v, _, (px, py) = cv2.minMaxLoc(m)

    def alt(a, i):          # parabol ile piksel altı konum
        if 0 < i < len(a) - 1:
            d = a[i - 1] - 2 * a[i] + a[i + 1]
            if d < 0:
                return i + .5 * (a[i - 1] - a[i + 1]) / d
        return i
    return v, x0 + alt(m[py], px) + w / 2, y0 + alt(m[:, px], py) + h / 2


def pencereleri_bul(im):
    t = sablon("yenile")
    adaylar = []
    kucuk = cv2.resize(im, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    for s in np.geomspace(0.6, 2.6, 38):
        tt = olcekle(t, s / 2)
        h, w = tt.shape[:2]
        if h > kucuk.shape[0] or w > kucuk.shape[1]:
            continue
        m = cv2.matchTemplate(kucuk, tt, cv2.TM_CCOEFF_NORMED)
        for _ in range(4):
            _, v, _, (px, py) = cv2.minMaxLoc(m)
            if v < 0.5:
                break
            adaylar.append((v, s, px * 2 + w, py * 2 + h))
            cv2.circle(m, (px, py), int(w * .6), -1, -1)
    adaylar.sort(reverse=True)
    ayri = []
    for a in adaylar:
        if all(np.hypot(a[2] - b[2], a[3] - b[3]) > 40 * a[1] for b in ayri):
            ayri.append(a)
    sonuc = []
    for _, s, cx, cy in ayri[:24]:
        en = max((_yerel_ara(im, t, cx, cy, ss, 6) + (ss,) for ss in np.linspace(s * .96, s * 1.04, 17)),
                 key=lambda q: q[0])
        v, cx, cy, s = en
        if v < ESIK_CAPA:
            continue
        nok = [(0., 0., cx, cy)]
        for ad, (ax, ay) in CAPALAR.items():
            dx, dy = ax - R0[0], ay - R0[1]
            vv, X, Y = _yerel_ara(im, sablon(ad), cx + dx * s, cy + dy * s, s, 14 * s)
            if vv >= ESIK_CAPA:
                nok.append((dx, dy, X, Y))
        a = np.array(nok)
        if len(nok) < 3 or np.ptp(a[:, 0]) < 60 or np.ptp(a[:, 1]) < 60:
            continue        # envanter penceresi değil ya da üstü kapalı
        sx, ox = np.polyfit(a[:, 0], a[:, 2], 1)
        sy, oy = np.polyfit(a[:, 1], a[:, 3], 1)
        if abs(sx / s - 1) > .1 or abs(sy / s - 1) > .1 or abs(sx / sy - 1) > .06:
            continue
        if abs(sx - 1) < .006 and abs(sy - 1) < .006:      # birebir görüntü: piksele oturt
            sx = sy = 1.
            ox, oy = np.floor(cx) + (t.shape[1] / 2) % 1, np.floor(cy) + (t.shape[0] / 2) % 1
        sonuc.append(Pencere(im, ox, oy, sx, sy, v))
    return sorted(sonuc, key=lambda p: p.ox)


# ---------------------------------------------------------------- rakam okuma
_GLIF = {}


def glifler(tur):
    if tur not in _GLIF:
        g = {}
        kls = os.path.join(KOK, "sablon", tur)
        for f in sorted(os.listdir(kls)):
            ad = {"nokta": ".", "virgul": ",", "bolu": "/"}.get(f.split("_")[0], f[0])
            t = parlak(png_oku(os.path.join(kls, f)))
            g.setdefault(ad, []).append(_glif(t) if tur == "adet" else yumusat(t))
        _GLIF[tur] = g
    return _GLIF[tur]


def _glif(t):
    """Rakam şablonu ve maskesi: yazı + 1 piksellik siyah çevresi; dışı yok sayılır."""
    m = cv2.dilate((t > 90).astype(np.uint8), np.ones((2 * K + 1, 2 * K + 1), np.uint8))
    return yumusat(t).astype(np.float32), m.astype(np.float32)


def _esle(a, tm):
    t, m = tm
    r = cv2.matchTemplate(a.astype(np.float32), t, cv2.TM_CCOEFF_NORMED, mask=m)
    r[~np.isfinite(r) | (np.abs(r) > 1.01)] = -1
    return r


def yumusat(a):
    """Keskin (oyun) ve bulanık (Parsec) yazıyı birbirine yaklaştırır."""
    return cv2.GaussianBlur(a, (0, 0), .4 * K)


def adet_satiri(serit):
    """Adet yazısı: soldan başlar, her rakam 6 piksel. (metin, güven, fark) döner."""
    b, g, r = (serit[:, :, i].astype(np.int16) for i in range(3))
    beyaz = _adet_tek(parlak(serit))
    if beyaz[1] >= .85 and beyaz[2] >= .1:
        return beyaz
    # beyaz yazı için en düşük kanal, kırmızı yazı için kırmızı fazlası
    hepsi = [beyaz] + [_adet_tek(np.clip(x, 0, 255).astype(np.uint8))
                       for x in (np.minimum(np.minimum(b, g), r), r - np.maximum(b, g))]
    return max(hepsi, key=lambda q: q[1] + q[2] if q[0] else -1)


def _adet_tek(ham):
    g = glifler("adet")
    a = yumusat(ham)
    har = sorted(g)
    S = np.full((len(har), a.shape[1]), -1., np.float32)
    for i, c in enumerate(har):
        for t in g[c]:
            m = _esle(a, t)
            S[i, :m.shape[1]] = np.maximum(S[i, :m.shape[1]], m.max(axis=0))
    en = ("", 0., 0., -9.)
    for x0 in range(0, 3 * K + 1):
        metin, guven, fark, puan, x = "", 1., 1., 0., x0
        while x < S.shape[1]:
            sk = S[:, max(0, x - 1):x + 2].max(axis=1)
            i = int(sk.argmax())
            v = float(sk[i])
            if v < ESIK_BITIS:
                break
            metin += har[i]
            guven = min(guven, v)
            fark = min(fark, v - float(np.partition(sk, -2)[-2]))
            puan += v - ESIK_BITIS
            x += 6 * K
        if metin and puan > en[3]:
            en = (metin, guven, fark, puan)
    return en[:3]


ILERI = {".": 3.5, ",": 3.5, "/": 4.5}      # karakter genişlikleri (rakam: 7 piksel)


def satir_oku(serit, izinli="0123456789"):
    """Coin, ağırlık ve sunucu satırı. En iyi karakter dizisini (dinamik programlama) bulur."""
    g = glifler("yazi")
    ham = parlak(serit)
    if ham.max() < 70:
        return "", 0., 0.
    a = yumusat(ham)
    n = a.shape[1]
    har = [c for c in g if c in izinli]
    tepe = max(float(t.max()) for c in har for t in g[c])
    S = np.full((len(har), n), -1., np.float32)
    for i, c in enumerate(har):
        for t in g[c]:
            m = cv2.matchTemplate(a, t, cv2.TM_CCOEFF_NORMED)
            m[~np.isfinite(m)] = -1
            cizgi = (t > .6 * t.max()).astype(np.float32)       # karakterin kendi çizgisindeki ortalama ışık
            isik = cv2.matchTemplate(a.astype(np.float32), cizgi, cv2.TM_CCORR) / cizgi.sum()
            m[isik < ESIK_YAZI_ISIK * a.max() * t[cizgi > 0].mean() / tepe] = -1
            S[i, :m.shape[1]] = np.maximum(S[i, :m.shape[1]], m.max(axis=0))
    f = np.zeros(n + 12 * K)
    iz = [None] * len(f)
    for x in range(n):
        for i, c in enumerate(har):
            if S[i, x] < ESIK_BITIS:
                continue
            ad = ILERI.get(c, 7.)
            p = f[x] + (S[i, x] - ESIK_BITIS) * ad
            for j in ((-2, -1, 0, 1, 2) if c.isdigit() else (-4, -3, -2, -1, 0, 1, 2, 3)):
                h = round(x + ad * K) + j
                q = p - .01 * abs(j)
                if q > f[h]:
                    f[h], iz[h] = q, (x, i)
    h = int(f.argmax())
    metin, guven, fark = "", 1., 1.
    while iz[h] is not None:
        x, i = iz[h]
        c = har[i]
        metin = c + metin
        guven = min(guven, float(S[i, x]))
        if c.isdigit():
            yakin = S[:, max(0, x - 2):x + 3].max(axis=1)
            fark = min([fark] + [float(S[i, x] - yakin[j]) for j, d in enumerate(har) if d != c and d.isdigit()])
        h = x
    return (metin, guven, fark) if metin else ("", 0., 0.)


def emin(sonuc):
    return bool(sonuc[0]) and sonuc[1] >= ESIK_RAKAM and sonuc[2] >= ESIK_FARK


# ---------------------------------------------------------------- simge
def _maske():
    m = np.zeros((SLOT, SLOT), bool)
    m[6:37, 6:37] = True
    m[29:, :32] = False     # adet yazısının olduğu köşe
    return m


MASKE = _maske()


def simge_benzer(a, b):
    """İki slot resmi (43x43, renkli) arasındaki benzerlik, ±1 piksel kaymayla."""
    a = cv2.GaussianBlur(a, (0, 0), .8).astype(np.float32)
    b = cv2.GaussianBlur(b, (0, 0), .8).astype(np.float32)
    v = b[MASKE].ravel()
    v = v - v.mean()
    en = -1.
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            u = np.roll(a, (dy, dx), (0, 1))[MASKE].ravel()
            u = u - u.mean()
            en = max(en, float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-6)))
    return en


def _golge_benzer(u, b):
    en = -1.
    satir, sutun = np.nonzero(MASKE)
    bb = (b * b).sum(1)
    ub = (u * b).sum(1)
    for yon in (satir, sutun):
        for c in range(9, 35):
            ilk = yon < c
            g1, g2 = (ub[k].sum() / (bb[k].sum() + 1e-6) for k in (ilk, ~ilk))
            if not (.2 < g1 < 1.3 and .2 < g2 < 1.3):
                continue
            v = u / np.where(ilk, g1, g2)[:, None]
            v, w = v - v.mean(), b - b.mean()
            en = max(en, float((v * w).sum() / (np.linalg.norm(v) * np.linalg.norm(w) + 1e-6)))
    return en


def golgeli_benzer(slot, simge):
    """Slotun bir bölümü yarı saydam pencereyle karartılmışsa: iki parçanın ışığı eşitlenerek benzerlik."""
    a = cv2.GaussianBlur(slot, (0, 0), .8).astype(np.float32)
    b = cv2.GaussianBlur(simge, (0, 0), .8).astype(np.float32)[MASKE]
    return max(_golge_benzer(np.roll(a, (dy, dx), (0, 1))[MASKE], b) for dy in (-1, 0, 1) for dx in (-1, 0, 1))


def golgeli_bul(slot, simgeler):
    """simgeler: [(id, resim)]. Karartılmış slottaki eşyanın numarası; emin değilse None."""
    on = sorted(((simge_benzer(slot, r), i, r) for i, r in simgeler), key=lambda q: -q[0])[:6]
    simgeler = [(i, r) for _, i, r in on]
    p = sorted(((golgeli_benzer(slot, r), i) for i, r in simgeler), key=lambda q: -q[0])
    if p and p[0][0] >= ESIK_SIMGE_ACIK and (len(p) < 2 or p[0][0] - p[1][0] >= ESIK_SIMGE_ACIK_FARK):
        return p[0][1]
    return None


def esit_isik(slot):
    """Çerçevenin karşılıklı iki kenarı aynı yerde birden sönüyorsa slotun o bölümü karartılmıştır."""
    p = parlak(slot).astype(float)
    for a in (np.maximum(p[5:38, :6].max(1), p[5:38, -6:].max(1)), np.maximum(p[:6, 5:38].max(0), p[-6:, 5:38].max(0))):
        if min(np.median(a[i:i + 6]) for i in range(len(a) - 5)) < ESIK_KENAR * np.median(np.sort(a)[-12:]):
            return False
    return True


def cerceve_tam(slot):
    """Slotun dört kenarında da parlak eşya çerçevesi var mı?"""
    p = parlak(slot).astype(int)
    kenar = [p[:6, 8:35].max(0), p[-6:, 26:35].max(0), p[8:28, :6].max(1), p[8:35, -6:].max(1)]
    return all((k > 75).mean() > .9 for k in kenar)


def cerceve_var(slot):
    """Sönük de olsa dört kenarda çerçeve var mı? (Üstü tümüyle kapalı slotta yoktur.)"""
    p = parlak(slot).astype(int)
    kenar = [p[:6, 8:35].max(0), p[-6:, 26:35].max(0), p[8:28, :6].max(1), p[8:35, -6:].max(1)]
    return all((k > 45).mean() > .9 for k in kenar)


def ustu_acik(slot):
    """Çerçeve tam ve parlaksa doğru. Yarı saydam sohbet penceresi çerçeveyi soldurur; öyle bir
    slottan yeni eşya öğrenilmez, yoksa üstündeki yazıyla birlikte bozuk simge kaydedilir."""
    p = parlak(slot).astype(int)
    kenar = [np.median(k) for k in (p[:6, 8:35].max(0), p[-6:, 26:35].max(0), p[8:28, :6].max(1), p[8:35, -6:].max(1))]
    return cerceve_tam(slot) and esit_isik(slot) and kenar[0] >= 140 and np.mean(kenar) >= 135


def dolu_mu(slot):
    return float(parlak(slot)[6:37, 6:37].std()) > 9 or float(parlak(slot)[6:37, 6:37].max()) > 90


# ---------------------------------------------------------------- sunucu
def sunucular(im, pencereler):
    """Her pencereye en yakın LUNA etiketini verir (numara ya da None)."""
    t = sablon("luna")
    bul = []
    for i, p in enumerate(pencereler):
        s = (p.sx + p.sy) / 2
        for ss in (s * .985, s, s * 1.015):
            tt = olcekle(t, ss)
            m = cv2.matchTemplate(im, tt, cv2.TM_CCOEFF_NORMED)
            for _ in range(3):
                _, v, _, (px, py) = cv2.minMaxLoc(m)
                if v < .7:
                    break
                cv2.circle(m, (px, py), 15, -1, -1)
                # etiket konumunu göreli koordinata çevir, ardından gelen rakamı oku
                q = Pencere(im, px, py, p.sx, p.sy, v)
                r = satir_oku(q.bolge(t.shape[1] - 2, -2, 12, t.shape[0] + 4, K))
                if len(r[0]) == 1 and emin(r):
                    uz = np.hypot(px - p.ox, py - p.oy) / s
                    if uz < 900:
                        bul.append((uz - 100 * v, i, (px, py), int(r[0])))
    sonuc, kul = [None] * len(pencereler), []
    for _, i, yer, no in sorted(bul):
        if sonuc[i] is None and all(np.hypot(yer[0] - y[0], yer[1] - y[1]) > 25 for y in kul):
            sonuc[i] = no
            kul.append(yer)
    return sonuc


# ---------------------------------------------------------------- karakter adı
KI = 3                     # ad resmi bu büyütmeyle saklanır
ISIM_SOL, ISIM_SAG = (24., 75.), 236.       # can çubuğunun iki yan süsünün referans yeri
ISIM_YER = (38., 45., 178, 14)              # "Lv70 Ad" yazısı


def isim_oku(im, p):
    """Oyunun sol üstündeki "Lv70 Ad" yazısından adın başladığı yerden sonrası (gri resim) ya da None.
    Aynı ölçekte iki panel görünüyorsa hangisinin bu envantere ait olduğu bilinmez: None."""
    s = (p.sx + p.sy) / 2
    t = olcekle(sablon("isim_sol"), s)
    h, w = t.shape[:2]
    if im.shape[0] < h or im.shape[1] < w:
        return None
    m = cv2.matchTemplate(im, t, cv2.TM_CCOEFF_NORMED)
    bul, ara = [], (ISIM_SAG - ISIM_SOL[0]) * s
    for _ in range(8):
        _, v, _, (x, y) = cv2.minMaxLoc(m)
        if v < .55:
            break
        cv2.circle(m, (x, y), int(10 * s), -1, -1)
        cx, cy = x + w / 2, y + h / 2
        r = _yerel_ara(im, sablon("isim_sag"), cx + ara, cy, s, 5 * s)
        if r[0] >= .8 and v + r[0] >= 1.5 and abs(r[1] - cx - ara) < 3 * s and cx < p.ox and cy < p.oy:
            bul.append((cx, cy))
    if len(bul) != 1:
        return None
    x, y, gen, yuk = ISIM_YER
    b = Pencere(im, *bul[0], s, s, 1.).bolge(x - ISIM_SOL[0], y - ISIM_SOL[1], gen, yuk, KI)[:, :, 2]
    dolu = b.max(0) > 120
    bos = 0
    for i in range(1, len(dolu)):               # "Lv70" ile ad arasındaki boşluk
        bos = 0 if dolu[i] else bos + 1
        if not bos and i > 14 * KI and not dolu[i - 3 * KI:i].any():
            return b[:, i - 1:] if i < 45 * KI else None
    return None


def isim_kirp(serit):
    """Saklanacak ad: arkasında boşluk görünen yazı; sonu belli değilse None."""
    if serit is None:
        return None
    dolu = serit.max(0) > 120
    for i in range(6 * KI, serit.shape[1] - 7 * KI):
        if dolu[i - 1] and not dolu[i:i + 7 * KI].any():
            return serit[:, :i + KI].copy()
    return None


def isim_benzer(serit, ad):
    """(benzerlik, bitti mi): şeridin başı bu ada ne kadar benziyor ve arkasında başka harf var mı?"""
    n = ad.shape[1]
    if n + 3 * KI > serit.shape[1]:
        return 0., False
    a = cv2.copyMakeBorder(cv2.GaussianBlur(serit[:, :n], (0, 0), 1.2), 3, 3, 3, 3, cv2.BORDER_REPLICATE)
    v = float(cv2.matchTemplate(a, cv2.GaussianBlur(ad, (0, 0), 1.2), cv2.TM_CCOEFF_NORMED).max())
    return v, not (serit[:, n + 1:n + 4 * KI].max(0) > 120).any()


# ---------------------------------------------------------------- hepsi
def slot_resmi(p, n):
    s, r = n % SUTUN, n // SUTUN
    return p.bolge(SLOT0[0] + ADIM * s, SLOT0[1] + ADIM * r, SLOT, SLOT, 1)


def adet_oku(p, n):
    s, r = n % SUTUN, n // SUTUN
    return adet_satiri(p.bolge(SLOT0[0] + ADIM * s - 1, SLOT0[1] + ADIM * r + 31, 40, 14, K))


def pencere_oku(p, esyalar):
    """esyalar: [(id, 43x43 resim, adetli_mi)]. Sözlük döner."""
    x, y = R0
    coin = satir_oku(p.bolge(1037 - x, 380 - y, 92, 18, K), "0123456789,")
    agir = satir_oku(p.bolge(1037 - x, 360 - y, 92, 17, K), "0123456789./")
    cik = {"coin": None, "agirlik": None, "esya": {}, "yeni": [], "sorun": [], "kapali": [], "kapali_no": [], "yerler": {},
           "ham": {"coin": coin, "agirlik": agir, "slot": {}}}
    c = coin[0]
    if emin(coin) and c.replace(",", "").isdigit():
        gr = c.split(",")
        if 1 <= len(gr[0]) <= 3 and all(len(q) == 3 for q in gr[1:]):
            cik["coin"] = int("".join(gr))
    if cik["coin"] is None:
        cik["sorun"].append("Coin okunamadı")
    a = agir[0].split("/")
    if emin(agir) and len(a) == 2 and all(q.count(".") == 1 and q[-2] == "." for q in a if len(q) > 2):
        cik["agirlik"] = agir[0]
    for n in range(SUTUN * SATIR):
        sl = slot_resmi(p, n)
        if not dolu_mu(sl):
            continue
        yer = f"{n // SUTUN + 1}. satır {n % SUTUN + 1}. slot"
        sk = sorted(((simge_benzer(sl, r), i, adetli) for i, r, adetli in esyalar), key=lambda q: -q[0])
        ad = adet_oku(p, n)
        if ad[1] < ESIK_ADET_VAR:
            ad = ("", 0., 0.)
        ok = ad[1] >= ESIK_ADET and ad[2] >= ESIK_ADET_FARK and ad[0].isdigit() and ad[0][0] != "0"
        cik["ham"]["slot"][n] = (sk[:2], ad)
        acik = ustu_acik(sl)
        ayri = sk[0][0] - sk[1][0] if len(sk) > 1 else 1.
        golge = None
        if sk and .6 < sk[0][0] < ESIK_SIMGE_ACIK and cerceve_var(sl):
            golge = golgeli_bul(sl, [(i, r) for i, r, _ in esyalar])
        if golge is not None:
            adetli = next(q[2] for q in sk if q[1] == golge)
            if ok or not adetli and not ad[0]:
                m = int(ad[0]) if ok else 1
                cik["esya"][golge] = cik["esya"].get(golge, 0) + m
                cik["yerler"].setdefault(golge, {})[n] = m
            else:
                cik["kapali"].append(yer)
                cik["kapali_no"].append(n)
        elif sk and (sk[0][0] >= ESIK_SIMGE_ACIK and ayri >= ESIK_SIMGE_ACIK_FARK or
                   not acik and sk[0][0] >= ESIK_SIMGE and ayri >= ESIK_SIMGE_FARK):
            _, i, adetli = sk[0]
            if ok:
                cik["esya"][i] = cik["esya"].get(i, 0) + int(ad[0])
                cik["yerler"].setdefault(i, {})[n] = int(ad[0])
            elif adetli or ad[0]:
                cik["sorun"].append((i, yer, n))        # adet okunamadı
            else:
                cik["esya"][i] = cik["esya"].get(i, 0) + 1
                cik["yerler"].setdefault(i, {})[n] = 1
        elif acik and (not sk or sk[0][0] < ESIK_SIMGE_ACIK):
            # (resim, adet, adetli mi); adet None = sayı var ama okunamadı
            cik["yeni"].append((sl, int(ad[0]) if ok else None if ad[0] else 1, bool(ad[0]), n))
        else:
            cik["kapali"].append(yer)
            cik["kapali_no"].append(n)
    return cik


def ekran_oku(im, esyalar):
    ps = pencereleri_bul(im)
    sv = sunucular(im, ps) if ps else []
    out = []
    for p, no in zip(ps, sv):
        r = pencere_oku(p, esyalar)
        r["sunucu"] = no
        r["isim"] = isim_oku(im, p)
        r["olcek"] = round(p.sx, 3)
        r["resim"] = p.bolge(-162, -24, 356, 250, 1)      # "bu kimin?" sorusunda gösterilir
        out.append(r)
    return out

"""Oyun ve Parsec pencerelerini bulma, simge durumundan ya da arkadan kısa süre öne alıp eski haline döndürme.

Oyuna tıklama, tuş gönderme ya da bellek erişimi yoktur; yalnızca pencerenin yeri değişir.
Oyun yönetici yetkisiyle çalıştığında Windows bunu normal programlara yasaklar. O durumda aynı exe,
kullanıcının onayıyla (UAC) "--yardimci" olarak ikinci kez başlar ve yalnızca bu işi yapar.
"""
import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.request
from ctypes import wintypes as W

WIN = sys.platform == "win32"
OYUN = {"knightonline.exe": "Knight Online", "parsecd.exe": "Parsec"}
if os.environ.get("KO_TEST_PENCERE"):           # yalnızca deneme: başka bir exe'yi oyun say
    OYUN = {os.environ["KO_TEST_PENCERE"].lower(): "Deneme"}

if WIN:
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k.OpenProcess.restype = W.HANDLE
    k.CloseHandle.argtypes = [W.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
    a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
    a.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
    u.SetWindowPos.argtypes = [W.HWND, W.HWND] + [ctypes.c_int] * 4 + [W.UINT]
    u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
    u.GetWindow.argtypes = [W.HWND, W.UINT]
    u.GetWindow.restype = W.HWND
    for _f in ("IsIconic", "IsWindowVisible", "IsZoomed", "SetForegroundWindow"):
        getattr(u, _f).argtypes = [W.HWND]
    SAR = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    class Yerlesim(ctypes.Structure):
        _fields_ = [("boy", W.UINT), ("bayrak", W.UINT), ("durum", W.UINT), ("kucuk", W.POINT),
                    ("buyuk", W.POINT), ("normal", W.RECT)]


def yonetici_miyim():
    return bool(WIN and ctypes.windll.shell32.IsUserAnAdmin())


def _surec(pid):
    """(exe adı, yönetici mi)"""
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return "", False
    try:
        b, n = ctypes.create_unicode_buffer(600), W.DWORD(600)
        ad = os.path.basename(b.value).lower() if k.QueryFullProcessImageNameW(h, 0, b, ctypes.byref(n)) else ""
        t, y, n = W.HANDLE(), W.DWORD(0), W.DWORD()
        if a.OpenProcessToken(h, 8, ctypes.byref(t)):
            a.GetTokenInformation(t, 20, ctypes.byref(y), 4, ctypes.byref(n))
            k.CloseHandle(t)
        return ad, bool(y.value)
    finally:
        k.CloseHandle(h)


def _pencereler():
    out = []

    def bak(h, _):
        if u.IsWindowVisible(h):
            out.append(h)
        return True
    u.EnumWindows(SAR(bak), 0)
    return out


def oyunlar():
    """[{h, ad, kucuk, yonetici}] Görünür (küçültülmüş olabilir) oyun ve Parsec pencereleri."""
    if not WIN:
        return []
    out, bilinen = [], {}
    for h in _pencereler():
        p = W.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value not in bilinen:
            bilinen[p.value] = _surec(p.value)
        exe, yon = bilinen[p.value]
        if exe in OYUN and u.GetWindowTextLengthW(h):
            out.append({"h": h, "ad": OYUN[exe], "kucuk": bool(u.IsIconic(h)), "yonetici": yon})
    return out


def _yerlesim(h):
    y = Yerlesim(boy=ctypes.sizeof(Yerlesim))
    u.GetWindowPlacement(W.HWND(h), ctypes.byref(y))
    return y


_ONCEKI = {}               # öne alınan pencere: hemen üstünde duran pencere


def ortulu(h, haric=""):
    """Pencerenin önünde başka bir pencere duruyor mu? Başlığı haric ile başlayanlar sayılmaz."""
    x0, y0, x1, y1 = alan(h)
    for o in _pencereler():                     # önden arkaya sıralı
        if o == h:
            return False
        if u.IsIconic(o) or u.GetWindowLongW(W.HWND(o), -20) & 0x20:        # fareyi geçiren kaplama
            continue
        gizli, b = W.DWORD(), ctypes.create_unicode_buffer(200)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(W.HWND(o), 14, ctypes.byref(gizli), 4)
        u.GetWindowTextW(W.HWND(o), b, 200)
        if gizli.value or haric and b.value.startswith(haric):
            continue
        a0, b0, a1, b1 = alan(o)
        if min(x1, a1) - max(x0, a0) > 20 and min(y1, b1) - max(y0, b0) > 20:
            return True
    return False


def ac(h):
    """Küçültülmüş ya da arkada kalmış pencereyi öne koyar. Başaramazsa False (yetki yok)."""
    if not u.IsIconic(h):
        on = u.GetWindow(h, 3)
        while on and not u.IsWindowVisible(on):
            on = u.GetWindow(on, 3)
        if not u.SetWindowPos(h, W.HWND(-1), 0, 0, 0, 0, 0x13):
            return False
        _ONCEKI[h] = on
        return True
    tam = bool(_yerlesim(h).bayrak & 2)         # küçültülmeden önce ekranı kaplıyordu
    u.ShowWindow(h, 3 if tam else 4)
    for _ in range(20):
        if not u.IsIconic(h):
            u.SetWindowPos(h, W.HWND(-1), 0, 0, 0, 0, 0x13)
            return True
        time.sleep(.05)
    return False


def kapat(h):
    """ac() ile açılanı eski haline (simge durumu ya da arkadaki yeri) döndürür."""
    u.SetWindowPos(h, W.HWND(-2), 0, 0, 0, 0, 0x13)
    if h in _ONCEKI:
        on = _ONCEKI.pop(h)
        return bool(not on or u.SetWindowPos(h, on, 0, 0, 0, 0, 0x13))
    u.ShowWindow(h, 7)
    return bool(u.IsIconic(h))


def alan(h):
    """Pencerenin ekrandaki dikdörtgeni: (sol, üst, sağ, alt)"""
    r = W.RECT()
    u.GetWindowRect(W.HWND(h), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


# ---------------------------------------------------------------- klasör açma
def _one_getir(h):
    if u.IsIconic(h):
        u.ShowWindow(h, 9)
    u.SetWindowPos(h, W.HWND(-1), 0, 0, 0, 0, 0x43)
    u.SetWindowPos(h, W.HWND(-2), 0, 0, 0, 0, 0x43)
    u.SetForegroundWindow(h)


def klasor_ac(yol):
    """Klasörü Dosya Gezgini'nde açar ve programın arkasında kalmasın diye öne getirir."""
    if not WIN:
        return False
    ad = os.path.basename(yol)

    def bul():
        for h in _pencereler():
            s, b = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(300)
            u.GetClassNameW(W.HWND(h), s, 64)
            u.GetWindowTextW(W.HWND(h), b, 300)
            if s.value == "CabinetWClass" and (b.value == ad or b.value == yol or b.value.startswith((ad + " - ", yol + " - "))):
                return h
        return None
    h = bul()
    if not h:
        os.startfile(yol)
        for _ in range(30):
            time.sleep(.1)
            h = bul()
            if h:
                break
    if h:
        _one_getir(h)
    return bool(h)


# ---------------------------------------------------------------- yönetici yardımcısı
def yardimci_baslat(port, anahtar):
    """UAC onayı ister. Kullanıcı reddederse False."""
    if getattr(sys, "frozen", False):
        exe, arg = sys.executable, []
    else:
        exe, arg = sys.executable, [os.path.join(os.path.dirname(os.path.abspath(__file__)), "program.py")]
    arg = subprocess.list2cmdline(arg + ["--yardimci", str(port), anahtar])
    f = ctypes.windll.shell32.ShellExecuteW
    f.restype = ctypes.c_ssize_t
    return f(None, "runas", exe, arg, None, 0) > 32


def yardimci(port, anahtar, surum):
    """Ana programdan yalnızca 'ac' ve 'kapat' işi alır; yalnızca oyun pencerelerine uygular."""
    def cagir(ad, sure=40, **d):
        r = urllib.request.Request(f"http://127.0.0.1:{port}/api/{ad}", json.dumps({**d, "token": anahtar}).encode())
        with urllib.request.urlopen(r, timeout=sure) as c:
            return json.load(c)
    hata = 0
    while hata < 5:
        try:
            i = cagir("yardim_is")
            hata = 0
            if i["surum"] != surum:             # program güncellendi; eski exe'yi kilitli tutma
                return
            if i.get("is"):
                uygun = any(p["h"] == i["h"] for p in oyunlar())
                cagir("yardim_sonuc", no=i["no"], sonuc=bool(uygun and {"ac": ac, "kapat": kapat}[i["is"]](i["h"])))
        except Exception:
            hata += 1
            time.sleep(1)

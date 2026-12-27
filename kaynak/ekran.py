"""Ekran görüntüsü alma. Oyuna tıklama, tuş ya da bellek erişimi yoktur."""
import ctypes
import os
import sys
import time

import numpy as np

BASLIK = "KO Envanter Defteri"
WIN = sys.platform == "win32"


def dpi_ayarla():
    if WIN:
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _dxgi():
    import dxcam
    out = []
    for i in range(6):
        try:
            cam = dxcam.create(output_idx=i, output_color="BGR")
        except Exception:
            break
        if cam is None:
            break
        try:
            for _ in range(10):         # ekran değişmediyse ilk kare boş gelebilir
                k = cam.grab()
                if k is not None:
                    out.append(np.ascontiguousarray(k))
                    break
                time.sleep(.05)
        finally:
            try:
                cam.release()
            except Exception:
                pass
            del cam
    return out


def _gdi():
    import mss
    with mss.mss() as s:
        return [np.ascontiguousarray(np.array(s.grab(m))[:, :, :3]) for m in s.monitors[1:]]


def pencere_resmi(kutu):
    """Ekranın (sol, üst, sağ, alt) parçası."""
    import mss
    with mss.mss() as s:
        t = s.monitors[0]
        x0, y0 = max(kutu[0], t["left"]), max(kutu[1], t["top"])
        x1, y1 = min(kutu[2], t["left"] + t["width"]), min(kutu[3], t["top"] + t["height"])
        if x1 - x0 < 100 or y1 - y0 < 100:
            return None
        return np.ascontiguousarray(np.array(s.grab({"left": x0, "top": y0, "width": x1 - x0, "height": y1 - y0}))[:, :, :3])


def arkadan(h, kutu):
    """Önü kapalı pencerenin resmi, yerinden oynatmadan. Windows vermezse (yönetici yetkili oyun) None."""
    from ctypes import wintypes as W
    u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    u.GetDC.restype = g.CreateCompatibleDC.restype = W.HDC
    u.GetDC.argtypes, u.ReleaseDC.argtypes = [W.HWND], [W.HWND, W.HDC]
    g.CreateCompatibleDC.argtypes = g.DeleteDC.argtypes = [W.HDC]
    g.CreateCompatibleBitmap.restype, g.CreateCompatibleBitmap.argtypes = W.HBITMAP, [W.HDC, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype, g.SelectObject.argtypes = W.HGDIOBJ, [W.HDC, W.HGDIOBJ]
    g.DeleteObject.argtypes = [W.HGDIOBJ]
    g.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT]
    u.PrintWindow.argtypes = [W.HWND, W.HDC, W.UINT]
    en, boy = kutu[2] - kutu[0], kutu[3] - kutu[1]
    if en < 100 or boy < 100:
        return None
    dc = u.GetDC(None)
    m, b = g.CreateCompatibleDC(dc), g.CreateCompatibleBitmap(dc, en, boy)
    eski = g.SelectObject(m, b)
    try:
        tamam = u.PrintWindow(h, m, 2)          # 2: ekran kartıyla çizilen içerik de gelsin
        g.SelectObject(m, eski)
        a = np.zeros((boy, en, 4), np.uint8)
        bas = np.array([40, en, -boy & 0xFFFFFFFF, 1 | 32 << 16, 0, 0, 0, 0, 0, 0], np.uint32)
        if not tamam or not g.GetDIBits(dc, b, 0, boy, a.ctypes.data, bas.ctypes.data, 0) or a[:, :, :3].max() < 12:
            return None
        return np.ascontiguousarray(a[:, :, :3])
    finally:
        g.DeleteObject(b)
        g.DeleteDC(m)
        u.ReleaseDC(None, dc)


def yontemler():
    """(ad, işlev) sırası: önce DXGI, olmazsa GDI."""
    d = os.environ.get("KO_TEST_GORUNTU")
    if d:
        import okuma
        return [("Test", lambda: [okuma.png_oku(d)])]
    return [("DXGI", _dxgi), ("GDI", _gdi)]


class kendini_gizle:
    """Okuma sırasında yalnızca BU programın penceresini küçültür, sonra geri getirir."""

    def __enter__(self):
        self.p = []
        if not WIN:
            return self
        u = ctypes.windll.user32
        TIP = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def bak(h, _):
            h = ctypes.c_void_p(h)
            b = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, b, 256)
            if b.value.startswith(BASLIK) and u.IsWindowVisible(h) and not u.IsIconic(h):
                self.p.append((h, bool(u.IsZoomed(h))))
            return True

        u.EnumWindows(TIP(bak), None)
        for h, _ in self.p:
            u.ShowWindow(h, 7)          # etkinleştirmeden küçült
        if self.p:
            time.sleep(.6)
        return self

    def __exit__(self, *_):
        for h, tam in self.p:
            ctypes.windll.user32.ShowWindow(h, 3 if tam else 4)

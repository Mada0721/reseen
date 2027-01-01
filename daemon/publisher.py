"""
Reseen — Who signed a program
Windows checks the signature and that the file was not altered since. Nothing goes on the network:
a certificate that Windows would have to download first counts as unknown.
"""
import ctypes
from ctypes import wintypes

GENERIC_VERIFY_V2 = (ctypes.c_byte * 16)(*bytes.fromhex("6bc5aa0044cdd0118cc200c04fc295ee"))
NO_WINDOW, NO_REVOCATION, A_FILE, VERIFY, CLOSE, FROM_CACHE = 2, 0, 1, 1, 2, 0x1000
ATTRIBUTE, ORGANIZATION = 3, b"2.5.4.10"


class _File(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("path", wintypes.LPCWSTR), ("handle", wintypes.HANDLE),
                ("subject", ctypes.c_void_p)]


class _Trust(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("policy", ctypes.c_void_p), ("sip", ctypes.c_void_p),
                ("window", wintypes.DWORD), ("revocation", wintypes.DWORD), ("kind", wintypes.DWORD),
                ("file", ctypes.POINTER(_File)), ("action", wintypes.DWORD), ("state", wintypes.HANDLE),
                ("url", wintypes.LPCWSTR), ("flags", wintypes.DWORD), ("context", wintypes.DWORD),
                ("settings", ctypes.c_void_p)]


class _Certificate(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("context", ctypes.c_void_p)]


def signed_by(path) -> str:
    """The organization whose valid signature the file carries, or nothing."""
    trust, crypt = ctypes.WinDLL("wintrust"), ctypes.WinDLL("crypt32")
    trust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.POINTER(_Trust)]
    trust.WinVerifyTrust.restype = wintypes.LONG
    trust.WTHelperProvDataFromStateData.argtypes = [wintypes.HANDLE]
    trust.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
    trust.WTHelperGetProvSignerFromChain.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    trust.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
    trust.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    trust.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_Certificate)
    crypt.CertGetNameStringW.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_char_p,
                                         wintypes.LPWSTR, wintypes.DWORD]
    file = _File(ctypes.sizeof(_File), str(path), None, None)
    asked = _Trust(size=ctypes.sizeof(_Trust), window=NO_WINDOW, revocation=NO_REVOCATION, kind=A_FILE,
                   file=ctypes.pointer(file), action=VERIFY, flags=FROM_CACHE)
    try:
        if trust.WinVerifyTrust(None, GENERIC_VERIFY_V2, asked) != 0:
            return ""
        signer = trust.WTHelperGetProvSignerFromChain(trust.WTHelperProvDataFromStateData(asked.state), 0, False, 0)
        certificate = signer and trust.WTHelperGetProvCertFromChain(signer, 0)
        if not certificate:
            return ""
        name = ctypes.create_unicode_buffer(256)
        crypt.CertGetNameStringW(certificate.contents.context, ATTRIBUTE, 0, ORGANIZATION, name, len(name))
        return name.value
    finally:
        asked.action = CLOSE
        trust.WinVerifyTrust(None, GENERIC_VERIFY_V2, asked)

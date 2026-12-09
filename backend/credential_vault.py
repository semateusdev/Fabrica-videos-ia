"""Windows user-scoped DPAPI encryption for local integration credentials."""
import ctypes
import os
from ctypes import wintypes


class VaultError(RuntimeError):
    pass


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(value, decrypt):
    if os.name != 'nt':
        raise VaultError('Secure credential storage requires Windows DPAPI')
    if not isinstance(value, bytes) or not value:
        raise VaultError('Invalid credential data')
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    source_buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    source = Blob(len(value), source_buffer)
    output = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN; no machine-wide flag, so only this Windows user can decrypt.
    if decrypt:
        function = crypt32.CryptUnprotectData
        function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        arguments = (ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    else:
        function = crypt32.CryptProtectData
        function.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        arguments = (ctypes.byref(source), 'AI Video Factory', None, None, None, 1, ctypes.byref(output))
    function.restype = wintypes.BOOL
    if not function(*arguments):
        raise VaultError('Unable to access secure credential storage')
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel32.LocalFree(ctypes.cast(output.data, ctypes.c_void_p))


def protect(value):
    return _crypt(value.encode('utf-8'), False)


def unprotect(value):
    try: return _crypt(bytes(value), True).decode('utf-8')
    except UnicodeError: raise VaultError('Invalid stored credential') from None

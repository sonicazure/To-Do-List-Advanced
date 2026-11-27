"""Restore redirected pipes when the CLI runs under Windows pythonw.exe."""
import os
import sys


def restore_streams():
    if os.name!='nt':return
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetStdHandle.argtypes=[wintypes.DWORD];kernel.GetStdHandle.restype=wintypes.HANDLE
    for name,handle_id in (('stdout',-11),('stderr',-12)):
        if getattr(sys,name) is not None:continue
        handle=kernel.GetStdHandle(handle_id & 0xffffffff)
        if handle and handle!=ctypes.c_void_p(-1).value:
            fd=msvcrt.open_osfhandle(handle,os.O_WRONLY|os.O_BINARY)
            setattr(sys,name,os.fdopen(fd,'w',encoding='utf-8',errors='replace',buffering=1))

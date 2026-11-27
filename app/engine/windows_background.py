"""Keep all child helpers of a background task console-free on Windows."""
import os
import subprocess


def install():
    if os.name!='nt' or getattr(subprocess.Popen,'_translation_hidden',False):return
    original=subprocess.Popen
    class HiddenPopen(original):
        _translation_hidden=True
        def __init__(self,*args,**kwargs):
            flags=kwargs.get('creationflags',0)
            kwargs['creationflags']=(flags & ~subprocess.DETACHED_PROCESS)|subprocess.CREATE_NO_WINDOW
            startup=kwargs.get('startupinfo') or subprocess.STARTUPINFO()
            startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow=subprocess.SW_HIDE
            kwargs['startupinfo']=startup
            super().__init__(*args,**kwargs)
    subprocess.Popen=HiddenPopen

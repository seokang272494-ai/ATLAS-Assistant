"""Separate update process. No elevation; keep last good program files."""
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def replace_files(root, files):
    backup=root/'backup-last-update'
    backup.mkdir(exist_ok=True)
    originals={name:(root/name).read_bytes() if (root/name).exists() else None for name in files}
    for name,old in originals.items():
        if old is not None: (backup/name).write_bytes(old)
        else: (backup/name).unlink(missing_ok=True)
    try:
        for name,data in files.items():
            tmp=root/(name+'.new');tmp.write_bytes(data);tmp.replace(root/name)
    except Exception:
        for name,old in originals.items():
            if old is None: (root/name).unlink(missing_ok=True)
            else: (root/name).write_bytes(old)
        raise


def lock():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p]
    kernel.CreateMutexW.restype=ctypes.c_void_p
    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
    for _ in range(60):
        handle=kernel.CreateMutexW(None,False,'Local\\JARVIS_VOICE_ASSISTANT_01')
        err=ctypes.get_last_error()
        if not handle: raise OSError('Mutex failed')
        if err!=183: return kernel,handle
        kernel.CloseHandle(handle);time.sleep(.5)
    raise RuntimeError('JARVIS did not exit')


def main():
    from jarvis_updater import unpack
    root=Path(__file__).resolve().parent
    archive=root/'pending-release.zip'
    tag,digest=sys.argv[1:3]
    data=archive.read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest: raise ValueError('Integrity check failed')
    files=unpack(data,tag)
    kernel,handle=lock()
    try: replace_files(root,files)
    finally: kernel.CloseHandle(handle)
    archive.unlink(missing_ok=True)
    subprocess.Popen([str(root/'.venv/Scripts/pythonw.exe'),str(root/'jarvis.py')],cwd=root)


if __name__=='__main__':
    try: main()
    except Exception as e:
        root=Path(__file__).resolve().parent
        (root/'update-error.log').write_text(str(e),encoding='utf-8')
        ctypes.windll.user32.MessageBoxW(None,'업데이트를 완료하지 못했습니다. 기존 프로그램을 다시 실행해 주세요. update-error.log를 확인할 수 있습니다.','ATLAS',0x10)

"""Apply Windows Job Object limits inside fixed CPU and public PDF subprocesses."""

import ctypes
import os
from ctypes import wintypes


def limit_worker(mebibytes):
    if os.name != "nt":
        return
    size = ctypes.c_size_t

    class Basic(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64),
            ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD),
            ("minimum", size),
            ("maximum", size),
            ("active", wintypes.DWORD),
            ("affinity", size),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", ctypes.c_uint64 * 6),
            ("process_memory", size),
            ("job_memory", size),
            ("peak_process", size),
            ("peak_job", size),
        ]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    api.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    api.GetCurrentProcess.restype = wintypes.HANDLE
    handle = api.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = Extended()
    limits.basic.flags = 0x100 | 0x8
    limits.basic.active = 1
    limits.process_memory = mebibytes * 1024**2
    if not api.SetInformationJobObject(
        handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
    ) or not api.AssignProcessToJobObject(handle, api.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    # Keep the job handle alive for this single request. Windows closes it on process exit.

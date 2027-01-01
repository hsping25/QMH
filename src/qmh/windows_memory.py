"""Windows job allocation limit and peak working-set guard for the daemon."""

import ctypes as ct
from ctypes import wintypes as win


class _BasicLimits(ct.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ct.c_int64), ("PerJobUserTimeLimit", ct.c_int64),
        ("LimitFlags", win.DWORD), ("MinimumWorkingSetSize", ct.c_size_t),
        ("MaximumWorkingSetSize", ct.c_size_t), ("ActiveProcessLimit", win.DWORD),
        ("Affinity", ct.c_size_t), ("PriorityClass", win.DWORD), ("SchedulingClass", win.DWORD),
    ]


class _ExtendedLimits(ct.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits), ("IoCounters", ct.c_uint64 * 6),
        ("ProcessMemoryLimit", ct.c_size_t), ("JobMemoryLimit", ct.c_size_t),
        ("PeakProcessMemoryUsed", ct.c_size_t), ("PeakJobMemoryUsed", ct.c_size_t),
    ]


class _MemoryCounters(ct.Structure):
    _fields_ = [("cb", win.DWORD), ("PageFaultCount", win.DWORD), ("PeakWorkingSetSize", ct.c_size_t),
                ("WorkingSetSize", ct.c_size_t), ("PoolAndPageFile", ct.c_size_t * 6)]


def limit_process(budget):
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = win.HANDLE
    kernel.CreateJobObjectW.argtypes = (win.LPVOID, win.LPCWSTR)
    kernel.CreateJobObjectW.restype = win.HANDLE
    kernel.SetInformationJobObject.argtypes = (win.HANDLE, ct.c_int, win.LPVOID, win.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (win.HANDLE, win.HANDLE)
    kernel.CloseHandle.argtypes = (win.HANDLE,)
    process = kernel.GetCurrentProcess()
    job = kernel.CreateJobObjectW(None, None)
    if job:
        try:
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
            limits.ProcessMemoryLimit = budget
            if kernel.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits)):
                kernel.AssignProcessToJobObject(job, process)
        finally:
            kernel.CloseHandle(job)

    counters = _MemoryCounters()
    counters.cb = ct.sizeof(counters)
    get_memory = kernel.K32GetProcessMemoryInfo
    get_memory.argtypes = (win.HANDLE, ct.POINTER(_MemoryCounters), win.DWORD)

    def pressure():
        return bool(get_memory(process, ct.byref(counters), counters.cb)
                    and counters.PeakWorkingSetSize >= budget - 4_000_000)

    return pressure

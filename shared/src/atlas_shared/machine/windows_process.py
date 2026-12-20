"""Windows kernel32 process and job bindings, and exact process identity: pid plus creation FILETIME.

Standard library only (ctypes); nothing is bound until first use, so importing it off Windows is harmless.
A caller passes its own refusal type, so each keeps the exception its contract names.
SPDX-License-Identifier: AGPL-3.0-only
"""
import ctypes
import functools

QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
_NO_PROCESS = (87, 1168)          # ERROR_INVALID_PARAMETER, ERROR_NOT_FOUND: no such pid, not access denied
_WAIT_OBJECT_0, _WAIT_TIMEOUT = 0, 0x102


@functools.lru_cache(maxsize=1)
def kernel():
    """kernel32 with typed process, job and durable-file functions; one binding per process."""
    from ctypes import wintypes as W
    dll = ctypes.WinDLL('kernel32', use_last_error=True)
    filetime = ctypes.POINTER(W.FILETIME)
    definitions = {
        'GetModuleHandleW': ([W.LPCWSTR], W.HMODULE),
        'GetModuleFileNameW': ([W.HMODULE, W.LPWSTR, W.DWORD], W.DWORD),
        'CreateJobObjectW': ([ctypes.c_void_p, W.LPCWSTR], W.HANDLE),
        'OpenJobObjectW': ([W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE),
        'SetInformationJobObject': ([W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD], W.BOOL),
        'QueryInformationJobObject': ([W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p], W.BOOL),
        'AssignProcessToJobObject': ([W.HANDLE, W.HANDLE], W.BOOL),
        'IsProcessInJob': ([W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)], W.BOOL),
        'TerminateJobObject': ([W.HANDLE, W.UINT], W.BOOL),
        'OpenProcess': ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
        'CloseHandle': ([W.HANDLE], W.BOOL),
        'ResumeThread': ([W.HANDLE], W.DWORD),
        'WaitForSingleObject': ([W.HANDLE, W.DWORD], W.DWORD),
        'GetExitCodeProcess': ([W.HANDLE, ctypes.POINTER(W.DWORD)], W.BOOL),
        'GetProcessTimes': ([W.HANDLE, filetime, filetime, filetime, filetime], W.BOOL),
        'K32GetProcessMemoryInfo': ([W.HANDLE, ctypes.c_void_p, W.DWORD], W.BOOL),
        'TerminateProcess': ([W.HANDLE, W.UINT], W.BOOL),
        'FlushFileBuffers': ([W.HANDLE], W.BOOL),
        'MoveFileExW': ([W.LPCWSTR, W.LPCWSTR, W.DWORD], W.BOOL),
    }
    for name, (args, result) in definitions.items():
        function = getattr(dll, name)
        function.argtypes, function.restype = args, result
    return dll


def checked(result):
    """A zero/NULL kernel32 result raises the thread's last Win32 error."""
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def process_snapshot(pid, refuse):
    """(creation FILETIME ticks, still running) read from one handle, or None when no process has that pid.

    Any other failure raises ``refuse(message)``, chained to the Win32 error where there is one. A pid that is
    not a positive DWORD int is refused before any call, so ctypes never truncates it onto another process."""
    from ctypes import wintypes as W
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        raise refuse(f'process pid {pid!r} is not a positive native DWORD')
    api = kernel()
    handle = api.OpenProcess(QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error in _NO_PROCESS:
            return None
        raise refuse(f'cannot open process {pid} for exact liveness (Win32 {error})') from ctypes.WinError(error)
    try:
        created, exited, kernel_time, user_time = (W.FILETIME() for _ in range(4))
        if not api.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                   ctypes.byref(kernel_time), ctypes.byref(user_time)):
            error = ctypes.get_last_error()
            raise refuse(f'cannot read exact process creation time (Win32 {error})') from ctypes.WinError(error)
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        if ticks <= 0:
            raise refuse('native process creation FILETIME is not positive')
        state = api.WaitForSingleObject(handle, 0)
        if state not in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
            error = ctypes.get_last_error()
            raise refuse(f'cannot determine process exit state (Win32 {error})') from ctypes.WinError(error)
        return ticks, state == _WAIT_TIMEOUT
    finally:
        api.CloseHandle(handle)


def process_identity(pid, refuse):
    """{pid, created_ticks} of a process that exists now (it may already have exited)."""
    snapshot = process_snapshot(pid, refuse)
    if snapshot is None:
        raise refuse(f'process {pid} is gone before its identity was read')
    return {'pid': pid, 'created_ticks': snapshot[0]}


def process_alive(identity, refuse):
    """That very process, pid and creation ticks, still runs."""
    snapshot = process_snapshot(identity['pid'], refuse)
    return snapshot is not None and snapshot[1] and snapshot[0] == identity['created_ticks']

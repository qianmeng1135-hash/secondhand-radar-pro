"""Identify the execution layer before making any Windows acceptance claim."""
import os
import platform
import struct
import sys


def runtime_info():
    wine = None
    windows_11 = False
    if os.name == 'nt':
        import ctypes
        try:
            get_version = ctypes.windll.ntdll.wine_get_version
            get_version.restype = ctypes.c_char_p
            wine = get_version().decode('ascii', 'replace')
        except (AttributeError, OSError):
            # A Wine environment may hide the function. Treat its explicit
            # variables as evidence against claiming a native build.
            if os.getenv('WINEPREFIX') or os.getenv('WINELOADERNOEXEC'):
                wine = 'unknown'
        info = sys.getwindowsversion()
        windows_11 = not wine and info.product_type == 1 and info.major == 10 and info.build >= 22000
    return {'system': platform.platform(), 'os_name': os.name, 'wine': wine,
            'execution_layer': 'Wine '+wine if wine else 'native Windows' if os.name=='nt' else platform.system(),
            'native_windows': os.name=='nt' and not wine, 'windows_11': windows_11,
            'python': sys.version, 'bits': struct.calcsize('P') * 8, 'executable':sys.executable,
            'frozen': bool(getattr(sys,'frozen',False))}

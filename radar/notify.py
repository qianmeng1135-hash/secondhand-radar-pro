"""Best-effort Windows balloon; persistent notification center is authoritative."""
import os
_icon_data=None


def desktop_notify(title,message,hwnd=None):
    global _icon_data
    if os.name!='nt':
        return False,'当前系统非Windows：已保留通知中心记录'
    import ctypes
    from ctypes import wintypes
    class GUID(ctypes.Structure):
        _fields_=[('Data1',wintypes.DWORD),('Data2',wintypes.WORD),('Data3',wintypes.WORD),('Data4',ctypes.c_ubyte*8)]
    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_=[('cbSize',wintypes.DWORD),('hWnd',wintypes.HWND),('uID',wintypes.UINT),
          ('uFlags',wintypes.UINT),('uCallbackMessage',wintypes.UINT),('hIcon',wintypes.HICON),
          ('szTip',wintypes.WCHAR*128),('dwState',wintypes.DWORD),('dwStateMask',wintypes.DWORD),
          ('szInfo',wintypes.WCHAR*256),('uTimeout',wintypes.UINT),('szInfoTitle',wintypes.WCHAR*64),
          ('dwInfoFlags',wintypes.DWORD),('guidItem',GUID),('hBalloonIcon',wintypes.HICON)]
    try:
        user32=ctypes.windll.user32;shell32=ctypes.windll.shell32
        user32.GetDesktopWindow.restype=wintypes.HWND
        user32.LoadIconW.argtypes=[wintypes.HINSTANCE,ctypes.c_void_p]
        user32.LoadIconW.restype=wintypes.HICON
        shell32.Shell_NotifyIconW.argtypes=[wintypes.DWORD,ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype=wintypes.BOOL
        data=NOTIFYICONDATAW()
        data.cbSize=ctypes.sizeof(data);data.hWnd=hwnd or user32.GetDesktopWindow();data.uID=os.getpid()
        data.uFlags=2|4|16;data.hIcon=user32.LoadIconW(None,32512)
        data.szTip='Secondhand Radar Pro';data.szInfo=message[:255];data.szInfoTitle=title[:63]
        data.dwInfoFlags=1;data.uTimeout=10000
        ok=bool(shell32.Shell_NotifyIconW(1 if _icon_data is not None else 0,ctypes.byref(data)))
        if ok:_icon_data=data
        return ok,'已提交系统提醒（系统通知设置可能抑制显示）' if ok else '系统未接受提醒；请查看通知中心'
    except (OSError,AttributeError) as e:
        return False,'系统提醒不可用：'+str(e)


def desktop_cleanup():
    global _icon_data
    if os.name=='nt' and _icon_data is not None:
        import ctypes
        ctypes.windll.shell32.Shell_NotifyIconW(2,ctypes.byref(_icon_data));_icon_data=None

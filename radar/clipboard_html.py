"""Read HTML clipboard only on an explicit user click; nothing is uploaded."""
import os


def read_windows_html():
    if os.name!='nt':raise ValueError('此按钮使用Windows网页剪贴板；其他系统请保存HTML导入')
    import ctypes
    from ctypes import wintypes
    user=ctypes.windll.user32;kernel=ctypes.windll.kernel32
    user.RegisterClipboardFormatW.argtypes=[wintypes.LPCWSTR];user.RegisterClipboardFormatW.restype=wintypes.UINT
    user.GetClipboardData.argtypes=[wintypes.UINT];user.GetClipboardData.restype=wintypes.HANDLE
    kernel.GlobalLock.argtypes=[wintypes.HGLOBAL];kernel.GlobalLock.restype=ctypes.c_void_p
    kernel.GlobalUnlock.argtypes=[wintypes.HGLOBAL];kernel.GlobalSize.argtypes=[wintypes.HGLOBAL];kernel.GlobalSize.restype=ctypes.c_size_t
    format_id=user.RegisterClipboardFormatW('HTML Format')
    if not user.OpenClipboard(None):raise ValueError('剪贴板暂被占用，请稍后再点')
    try:
        handle=user.GetClipboardData(format_id)
        if not handle:raise ValueError('剪贴板没有HTML。请在浏览器选择商品区域后Ctrl+C；只复制地址或纯文本不够。也可保存HTML导入。')
        size=kernel.GlobalSize(handle)
        if size>50*1024*1024:raise ValueError('剪贴板网页超过50MB，请缩小选择区域')
        pointer=kernel.GlobalLock(handle)
        if not pointer:raise ValueError('无法读取网页剪贴板')
        # GlobalSize may include padding beyond the terminating zero byte.
        try:return ctypes.string_at(pointer,size).split(b'\0',1)[0].decode('utf-8-sig')
        finally:kernel.GlobalUnlock(handle)
    finally:user.CloseClipboard()

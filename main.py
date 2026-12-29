import sys
from pathlib import Path
import traceback

if __name__=='__main__':
    try:
        from radar.app import main
        main()
    except Exception:
        log=Path.home()/'SecondhandRadarPro-startup-error.txt'
        log.write_text(traceback.format_exc(),encoding='utf-8')
        try:
            import tkinter as tk
            from tkinter import messagebox
            r=tk.Tk();r.withdraw()
            messagebox.showerror('启动失败',f'启动未完成。错误记录：{log}\n\n'+traceback.format_exc()[-1500:])
            r.destroy()
        except Exception:
            print(traceback.format_exc(),file=sys.stderr)
        sys.exit(1)

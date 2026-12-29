"""Offline target-machine check. No account state, URLs, item text or local paths in the report."""
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import __version__
from .browser_import import read_saved_page
from .build_smoke import exercise_app, require
from .db import Store
from .engine import analyse, prepare_asking_index
from .imports import import_items
from .image_quality import image_counts
from .model import now
from .runtime import runtime_info

PASS_X64='WINDOWS11_X64_SMOKE_PASSED'
PASS_ARM='WINDOWS11_ARM_X64_EMULATION_SMOKE_PASSED'


def _architecture():
    """Ask Windows about the physical architecture, independent of process emulation."""
    if os.name!='nt':return 'other','other'
    import ctypes as c
    machines={0x8664:'x64',0x014c:'x86',0xaa64:'arm64'}
    try:
        kernel=c.WinDLL('kernel32',use_last_error=True)
        process=c.c_ushort()
        host=c.c_ushort()
        kernel.GetCurrentProcess.restype=c.c_void_p
        detect=kernel.IsWow64Process2
        detect.argtypes=[c.c_void_p,c.POINTER(c.c_ushort),c.POINTER(c.c_ushort)]
        if detect(kernel.GetCurrentProcess(),c.byref(process),c.byref(host)):
            return machines.get(host.value,'unknown'),machines.get(process.value or host.value,'unknown')
    except (AttributeError,OSError):
        pass
    return 'unknown','unknown'


def _browser_association():
    if os.name!='nt':return 'not_windows'
    import winreg
    # An association is not evidence of a successful external browser launch.
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice') as key:
            value=winreg.QueryValueEx(key,'ProgId')[0]
        for prefix,name in [('chromehtml','Chrome'),('msedgehtm','Edge'),('firefoxurl','Firefox')]:
            if isinstance(value,str) and value.lower().startswith(prefix):return name
        return 'other'
    except OSError:
        return 'unknown'


def _dpi(app):
    if os.name!='nt':return None
    try:
        import ctypes as c
        get_dpi=c.windll.user32.GetDpiForWindow
        get_dpi.argtypes=[c.c_void_p]
        return get_dpi(app.winfo_id()) or None
    except (AttributeError,OSError):
        return None


def classify(report):
    if report.get('smoke')!='PASSED' or report.get('saved_page',{}).get('status')=='FAILED':
        return 'FAILED',1
    if (not report.get('native_windows') or not report.get('windows_11') or report.get('wine')
            or report.get('execution_layer')!='native Windows'):
        return 'INCOMPLETE_NOT_WINDOWS11',3
    if (not report.get('frozen') or report.get('bits')!=64 or report.get('process')!='x64'
            or not report.get('python_311') or not report.get('exe_sha256')):
        return 'INCOMPLETE_NOT_X64_PY311_EXE',3
    if report.get('host')=='x64':return PASS_X64,0
    if report.get('host')=='arm64':return PASS_ARM,0
    return 'INCOMPLETE_UNKNOWN_MACHINE',3


def check_saved_page(page,folder):
    """No timestamp inferred or user confirmation invented in a diagnostic run."""
    page=Path(page)
    if page.suffix.lower() not in ('.html','.htm') or not page.is_file():
        raise ValueError('检查需要本地 HTML 文件')
    batch=read_saved_page(page,observation_confirmed=False)
    require(batch.items and not batch.observed_at and all(i.file_saved_at and
            not i.page_observed_at and i.sold_price is None for i in batch.items),'保存页时间或成交证据错误')
    path=Path(folder)/'浏览器文件.sqlite3'
    if path.exists():raise ValueError('只允许新建检查库')
    db=Store(path)
    try:
        first=import_items(db,batch.items)
        second=import_items(db,batch.items)
        require(first['new']==second['unchanged']==len(batch.items),'重复导入不一致')
    finally:
        db.close()
    db=Store(path)
    try:
        items=db.listings()
        index=prepare_asking_index(items)
        require(len(items)==len(batch.items) and not db.active_sample_count() and
                all(analyse(item,db,asking_rows=index)['profit'] is None for item in items),
                '持久化或估价检查失败')
        return {'status':'PASSED','records':len(items),'repeat_unchanged':second['unchanged'],
                'unconfirmed_observations':sum(not i.page_observed_at for i in items),
                'file_timestamps':sum(bool(i.file_saved_at) for i in items),
                'publication_times':sum(bool(i.published_at) for i in items),
                'project_results':sum(i.project_price is not None for i in items),
                'image_counts':image_counts(items),'profit_outputs':0,'verified_unit_sales':0}
    finally:
        db.close()


def run_target_check(output,page=None):
    """Exit 0 for the Windows 11 EXE either native x64 or ARM emulation, distinguished by status.
    Exit 3 means successful checks on another layer, 1 failure, 2 unsafe report path.
    """
    from .app import App
    output=Path(output)
    if output.suffix.lower()!='.json':return 2
    try:
        output.parent.mkdir(exist_ok=True,parents=True)
        handle=output.open('x',encoding='utf-8')
    except OSError:
        return 2
    with handle:
        report={'version':__version__,'at_utc':now(),'smoke':'NOT_RUN','status':'FAILED',
                'network_required':False,'browser_launched':False,'notification_checked':False,
                'saved_page':{'status':'NOT_REQUESTED' if not page else 'NOT_RUN'}}
        stage='runtime'
        try:
            runtime=runtime_info()
            report.update({k:runtime[k] for k in ('execution_layer','native_windows','windows_11',
                                                  'wine','bits','frozen')})
            report.update(python_version='.'.join(map(str,sys.version_info[:3])),
                          python_311=sys.version_info[:2]==(3,11),
                          windows_build=sys.getwindowsversion().build if os.name=='nt' else None,
                          https_association=_browser_association())
            report['host'],report['process']=_architecture()
            if report['frozen']:
                with open(sys.executable,'rb') as exe:
                    report['exe_sha256']=hashlib.file_digest(exe,'sha256').hexdigest()
            with TemporaryDirectory(prefix='雷达 独立验收_') as folder:
                stage='startup'
                app=App(Path(folder)/'中文检查库')
                try:
                    app.update()
                    report['window_dpi']=_dpi(app)
                    stage='bundled_samples'
                    check=exercise_app(app,bundled=True)
                    require(check['status']=='PASSED' and check['imported_records']==73 and
                            check['published_projects']['records']==15 and check['image_decoder']
                            and check['url_dispatch'] and not app.ui_errors,'启动验证未通过')
                    report['bundled_fixtures_synthetic']=check['synthetic_only']
                    for key in ('imported_records','original_goofish','public_v2ex','published_projects',
                                'sqlite_persistence','image_counts','no_market_profit','page_count'):
                        report[key]=check[key]
                    report.update(smoke='PASSED',url_dispatch_checked=True,chinese_path_checked=True)
                finally:
                    app.shutdown()
                if page:
                    stage='saved_page'
                    report['saved_page']={'status':'FAILED'}
                    report['saved_page']=check_saved_page(page,folder)
                stage='cleanup'
            report['status'],code=classify(report)
        except Exception:
            # A parser or OS error may contain pasted text, a filename or an account name.
            report.update(failed_stage=stage,status='FAILED')
            code=1
        report['finished_utc']=now()
        json.dump(report,handle,ensure_ascii=False,indent=2)
    return code

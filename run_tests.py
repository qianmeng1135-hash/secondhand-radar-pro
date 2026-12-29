"""Reproducible stdlib test runner with JSON/JUnit/Markdown reports."""
import io
import json
import os
from pathlib import Path
import platform
import shutil
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime,timezone
from radar.runtime import runtime_info


class Result(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);self.records=[];self.started={}
    def startTest(self,test):self.started[test.id()]=time.perf_counter();super().startTest(test)
    def record(self,test,status,message=''):
        self.records.append({'test':test.id(),'status':status,'seconds':round(time.perf_counter()-self.started.get(test.id(),time.perf_counter()),5),'message':message})
    def addSubTest(self,test,subtest,err):
        if err is not None:
            status = 'failed' if issubclass(err[0],test.failureException) else 'error'
            self.record(subtest,status,self._exc_info_to_string(err,test))
        super().addSubTest(test,subtest,err)
    def addSuccess(self,test):self.record(test,'passed');super().addSuccess(test)
    def addFailure(self,test,err):self.record(test,'failed',self._exc_info_to_string(err,test));super().addFailure(test,err)
    def addError(self,test,err):self.record(test,'error',self._exc_info_to_string(err,test));super().addError(test,err)
    def addSkip(self,test,reason):self.record(test,'skipped',reason);super().addSkip(test,reason)


def display_server():
    if os.name=='nt' or os.getenv('DISPLAY') or not shutil.which('Xorg'):return None,None
    temp=tempfile.TemporaryDirectory();path=Path(temp.name)
    conf='''Section "Device"
 Identifier "Dummy"
 Driver "dummy"
 VideoRam 256000
EndSection
Section "Monitor"
 Identifier "Monitor"
 HorizSync 28-100
 VertRefresh 48-100
 Modeline "1440x1000" 121.75 1440 1528 1672 1904 1000 1003 1013 1041 -hsync +vsync
EndSection
Section "Screen"
 Identifier "Screen"
 Device "Dummy"
 Monitor "Monitor"
 DefaultDepth 24
 SubSection "Display"
  Depth 24
  Modes "1440x1000"
 EndSubSection
EndSection
Section "ServerFlags"
 Option "AutoAddDevices" "false"
 Option "DontVTSwitch" "true"
EndSection
'''
    (path/'dummy.conf').write_text(conf)
    if not shutil.which('xauth'):
        temp.cleanup()
        return None,None
    # Isolated local X socket with per-run authorization, no unauthenticated TCP display.
    display = next(':'+str(i) for i in range(97,151) if not Path(f'/tmp/.X{i}-lock').exists())
    auth=path/'Xauthority'
    auth.touch(mode=0o600)
    subprocess.run(['xauth','-f',str(auth),'add',display,'.',secrets.token_hex(16)],check=True)
    process=subprocess.Popen(['Xorg',display,'-noreset','-nolisten','tcp','-auth',str(auth),
                  '-config',str(path/'dummy.conf'),'-logfile',str(path/'xorg.log')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for _ in range(50):
        if process.poll() is not None:
            break
        if (path/'xorg.log').exists() and 'Initializing extension GLX' in (path/'xorg.log').read_text(errors='ignore'):
            os.environ.update(DISPLAY=display,XAUTHORITY=str(auth))
            import tkinter
            try:
                app=tkinter.Tk()
                app.withdraw()
                app.update()
                app.destroy()
                return process,temp
            except tkinter.TclError:
                pass
        time.sleep(.1)
    process.terminate();process.wait();temp.cleanup();return None,None


def main():
    os.chdir(Path(__file__).resolve().parent)
    # A Wine host can export a Linux DISPLAY to Windows. Pillow for Windows
    # must use the Win32 screenshot path instead of looking for XCB.
    if os.name=='nt':
        os.environ.pop('DISPLAY',None)
    proc,temp=display_server()
    try:
        suite=unittest.defaultTestLoader.discover('tests',top_level_dir='.')
        start=time.perf_counter();result=unittest.TextTestRunner(verbosity=2,resultclass=Result).run(suite);elapsed=time.perf_counter()-start
        out=Path('reports');out.mkdir(exist_ok=True)
        counts={s:sum(x['status']==s for x in result.records) for s in ('passed','failed','error','skipped')}
        report={'fixture_scope':'synthetic_only','at_utc':datetime.now(timezone.utc).isoformat(),**runtime_info(),'os':platform.platform(),
          'duration_seconds':round(elapsed,3),'tests':result.testsRun,'counts':counts,'records':result.records,
          'untested':['本套件不验收原生 Windows 11，构建和独立启动结果见对应运行日志',
                      '真机浏览器 Ctrl+S、系统通知及默认浏览器关联',
                      '平台授权搜索、卖家当前在售状态、真实逐笔成交和可实现利润']}
        (out/'test_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        xml=ET.Element('testsuite',name='SecondhandRadarPro',tests=str(result.testsRun),failures=str(counts['failed']),errors=str(counts['error']),skipped=str(counts['skipped']),time=str(round(elapsed,3)))
        for r in result.records:
            t=ET.SubElement(xml,'testcase',name=r['test'],time=str(r['seconds']))
            if r['status']!='passed':ET.SubElement(t,{'failed':'failure','error':'error','skipped':'skipped'}[r['status']]).text=r['message']
        ET.ElementTree(xml).write(out/'junit.xml',encoding='utf-8',xml_declaration=True)
        md=('# 自动化测试报告\n\n'
            f"运行环境 {report['execution_layer']} / {platform.platform()}，Python {platform.python_version()}。"
            f"运行 {result.testsRun} 项，通过 {counts['passed']}，失败 {counts['failed']}，"
            f"错误 {counts['error']}，跳过 {counts['skipped']}，耗时 {elapsed:.3f} 秒。\n\n"
            '测试采用隔离库和合成页面。历史用例名中 real 等字样仅作标识，不能证明平台可用性。'
            '模拟成交、成本及故障扰动只验证规则，未计作真实成交。网络故障注入不代表线上平台可用性。'
            'Wine 兼容层下 Windows Python 的系统版本由兼容层报告，不能证明在原生 Windows 上运行。\n\n'
            '| 用例 | 结果 | 秒 | 说明 |\n|---|---|---:|---|\n')
        for x in result.records:
            msg=x['message'].replace('|','/').replace('\n',' ')[:220]
            md+=f"|{x['test']}|{x['status']}|{x['seconds']}|{msg}|\n"
        md+='\n## 边界\n\n'+'\n'.join('- '+x for x in report['untested'])+'\n'
        (out/'自动化测试报告.md').write_text(md,encoding='utf-8')
        return 0 if result.wasSuccessful() else 1
    finally:
        if proc:proc.terminate();proc.wait(timeout=5)
        if temp:temp.cleanup()


if __name__=='__main__':
    from radar.console import configure_output
    configure_output()
    sys.exit(main())

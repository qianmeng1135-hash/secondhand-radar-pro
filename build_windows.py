"""Offline Windows build and source/frozen smoke checks, with explicit Wine detection.

--verify-only reports input checks alone. It never claims a built EXE.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone

from radar import __version__
from radar.runtime import runtime_info

ROOT = Path(__file__).resolve().parent
WHEELS = {
    'windows-py311': ('pyinstaller-', 'altgraph-', 'packaging-', 'pefile-', 'pyinstaller_hooks_contrib-',
                      'pywin32_ctypes-', 'setuptools-'),
    'windows-imaging': ('pillow-13.0.0-cp311-cp311-win_amd64.whl',)
}
# Only the reviewed runtime resources below may enter the distributable.
# Never use a whole local directory as --add-data. It may contain user files.
RESOURCES = (
    'LICENSE',
    'data/risk_rules.json', 'data/sources.json', 'data/task_templates.json',
    'examples/import_template.csv',
    'docs/使用手册.md', 'docs/浏览器辅助导入.md', 'docs/数据源调查.md',
    'docs/third_party_notices/README.txt',
    'docs/third_party_notices/Python-3.11.9-LICENSE.txt',
    'docs/third_party_notices/Tcl-8.6.12-license.terms',
    'docs/third_party_notices/Tk-8.6.12-license.terms',
    'docs/third_party_notices/pillow-LICENSE.txt',
    'docs/third_party_notices/pyinstaller-LICENSE.txt',
)
ALLOWED_SKIPS = {
    'tests.test_core.MonitorTests.test_nonwindows_notify_fallback',
    'tests.test_build_plan.BuildPlanTests.test_nonwindows_build_is_not_reported_success',
    'tests.test_images.ImageTests.test_real_local_tesseract_if_available'
}


def build_arguments(python):
    resources = []
    for source in RESOURCES:
        resources.extend(['--add-data', source + ';' + Path(source).parent.as_posix()])
    return [str(python), '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
            '--name', 'SecondhandRadarPro', '--hidden-import', 'radar.browser_import',
            '--hidden-import', 'radar.clipboard_html', '--hidden-import', 'radar.build_smoke',
            '--hidden-import', 'radar.public_feed', '--hidden-import', 'radar.image_quality',
            '--hidden-import', 'radar.smoke_fixtures',
            '--hidden-import', 'radar.acceptance', '--hidden-import', 'radar.project_results',
            '--hidden-import', 'radar.zhuanzhuan', '--hidden-import', 'radar.structured_html',
            '--hidden-import', 'PIL.WebPImagePlugin', '--hidden-import', 'PIL.JpegImagePlugin',
            *resources, 'main.py']


def inspect_pe(raw):
    if raw[:2] != b'MZ' or len(raw) < 64:
        raise ValueError('缺少 MZ 文件头')
    pe = int.from_bytes(raw[60:64], 'little')
    if raw[pe:pe+4] != b'PE\0\0' or len(raw) < pe+94:
        raise ValueError('PE 签名错误')
    machine, magic, subsystem = (struct.unpack_from('<H', raw, offset)[0] for offset in (pe+4, pe+24, pe+92))
    if (machine, magic, subsystem) != (0x8664, 0x20b, 2):
        raise ValueError('构建目标应为 PE32+ Windows x64 GUI')
    return {'machine': hex(machine), 'format': 'PE32+', 'subsystem': 'Windows GUI', 'size': len(raw)}


def verified_wheels():
    paths = []
    for directory, expected in WHEELS.items():
        folder = ROOT/'wheelhouse'/directory
        manifest = json.loads((folder/'SHA256SUMS.json').read_text(encoding='utf-8'))
        actual = {file.name for file in folder.glob('*.whl')}
        if set(manifest) != actual or len(actual) != len(expected):
            raise ValueError('wheel 文件与清单不一致 '+directory+'。请先运行 python tools/prepare_windows.py --download 或复制已校验的依赖目录。')
        for prefix in expected:
            if sum(name.startswith(prefix) for name in manifest) != 1:
                raise ValueError('Windows 条件依赖缺少或重复 '+prefix)
        for name, digest in sorted(manifest.items()):
            path = folder/name
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('构建依赖校验失败 '+name)
            paths.append(path)
    return paths


def validate_inputs():
    for path in list(ROOT.glob('*.py'))+[p for sub in ('radar', 'tests', 'tools') for p in (ROOT/sub).rglob('*.py')]:
        ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 11))
    for name in [*RESOURCES, 'main.py', 'run_tests.py', 'radar/smoke_fixtures.py',
                 'tests/retained_ids.json', 'tests/test_v204_identity.py', 'Check-Windows11.cmd',
                 'tools/prepare_windows.py','radar/acceptance.py',
                 'tests/test_v205_sources.py','tests/test_v205_acceptance.py']:
        candidate = ROOT / name
        if not candidate.is_file() or candidate.resolve() != candidate:
            raise ValueError('缺少构建输入或输入指向其他位置 '+name)
    paths = verified_wheels()
    windows = [p for p in paths if p.parent.name == 'windows-py311']
    wheels = [p for p in windows if p.match('pyinstaller-*-win_amd64.whl')]
    if len(wheels) != 1:
        raise ValueError('必须有唯一的 Windows x64 PyInstaller wheel')
    with zipfile.ZipFile(wheels[0]) as wheel:
        boot = next(n for n in wheel.namelist() if n.endswith('/Windows-64bit-intel/runw.exe'))
        info = inspect_pe(wheel.read(boot))
    return {'source_syntax': True, 'wheel_hashes': len(windows), 'imaging_wheel_hashes': len(paths)-len(windows),
            'windows_bootloader_PE': True, 'bootloader': info, 'windows_conditional_dependencies_present': True,
            'compile_arguments': build_arguments('.venv-build/Scripts/python.exe')}


def check_smoke(path, frozen, layer):
    result = json.loads(path.read_text(encoding='utf-8'))
    expected = {'status':'PASSED', 'os_name':'nt', 'frozen':frozen, 'execution_layer':layer,
                'bits':64, 'imported_records':73, 'synthetic_only':True, 'no_market_profit':True, 'sqlite_persistence':True,
                'no_false_sold_prices':True, 'image_decoder':True, 'known_risks':True,
                'placeholder_urls_filtered':True, 'versions':True, 'asking_outlier':True,
                'topic_csv_deduplicated':True,
                'published_projects':{'records':15,'different_prices':7,'verified_unit_sales':0,
                                      'profit_outputs':0,'unconfirmed_times':15},
                'model_boundary':{'synthetic_only':True,'base_samples':0,'plus_samples':5,
                                  'base_profit_blocked':True}}
    wrong = [key for key,value in expected.items() if result.get(key)!=value]
    if frozen and result.get('bundled_samples') is not True:
        wrong.append('bundled_samples')
    if wrong:
        raise RuntimeError('启动验收未通过 '+', '.join(wrong)+' '+str(result.get('error','')))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    os.chdir(ROOT)
    reports = ROOT/'reports'
    reports.mkdir(exist_ok=True)
    report = {'at_utc':datetime.now(timezone.utc).isoformat(), 'version':__version__, **runtime_info(),
              'steps':[], 'windows11_acceptance':'NOT_TESTED'}
    prefix = 'windows_build_preflight' if args.verify_only else 'windows_build'
    log = reports/(prefix+'.log')
    destination = reports/(prefix+('.json' if args.verify_only else '_status.json'))

    def snapshot():
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')

    def run(command, timeout=900):
        command = [str(arg) for arg in command]
        start = time.perf_counter()
        step = {'command':command, 'exit_code':None}
        report['steps'].append(step)
        snapshot()
        with log.open('a', encoding='utf-8') as stream:
            stream.write('\nCOMMAND '+subprocess.list2cmdline(command)+'\n')
            stream.flush()
            r = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout,
                               env={**os.environ, 'PYTHONUTF8':'1', 'PIP_NO_INDEX':'1',
                                    'PIP_DISABLE_PIP_VERSION_CHECK':'1'})
            step.update(exit_code=r.returncode, seconds=round(time.perf_counter()-start, 3))
            stream.write('\nEXIT '+str(r.returncode)+'\n')
        if r.returncode:
            raise RuntimeError('构建步骤失败，详见 '+str(log))

    def smoke(program, frozen):
        output = reports/('windows_frozen_smoke.json' if frozen else 'windows_source_smoke.json')
        output.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix='雷达中文验证_') as temp:
            inputs = ['--verify-bundled-samples']
            run([*program, '--data-dir', Path(temp)/'中文数据', '--smoke-test-output', output,
                 *inputs], timeout=120)
            check_smoke(output, frozen, report['execution_layer'])
        report['frozen_startup' if frozen else 'source_startup'] = 'PASSED'

    report['status'] = 'RUNNING'
    snapshot()
    log.write_text('Secondhand Radar Pro '+__version__+' build\n'+json.dumps(report,ensure_ascii=False)+'\n', encoding='utf-8')
    try:
        report['preflight'] = validate_inputs()
        if args.verify_only:
            report['status'] = 'PREFLIGHT_PASSED_NOT_BUILT'
            report['message'] = '本次只校验源码、构建依赖、引导程序和参数，未构建程序'
        elif os.name != 'nt':
            report['status'] = 'NOT_RUN_NO_WINDOWS'
            report['message'] = '需要 Windows 版 Python，本次未生成 EXE'
            raise RuntimeError(report['message'])
        else:
            if sys.version_info[:2] != (3, 11) or struct.calcsize('P') != 8:
                raise RuntimeError('请使用含 Tcl/Tk 的 64 位 Python 3.11')
            run([sys.executable, '-m', 'venv', '.venv-build'])
            python = ROOT/'.venv-build/Scripts/python.exe'
            run([python, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-index', '--no-deps',
                 '--upgrade', *verified_wheels()])
            run([python, '-m', 'pip', 'check'])
            run([python, 'run_tests.py'])
            tests = json.loads((reports/'test_results.json').read_text(encoding='utf-8'))
            skipped = {t['test'] for t in tests['records'] if t['status']=='skipped'}
            baseline = json.loads((ROOT/'tests/retained_ids.json').read_text(encoding='utf-8'))
            discovered = {t['test'] for t in tests['records']}
            retained = set(baseline['v201']+baseline['v202_additions'])
            v203 = retained.union(baseline['v203_additions'])
            v204 = v203.union(baseline['v204_additions'])
            v205 = v204.union(baseline['v205_additions'])
            report['tests'] = {'count':tests['tests'], **tests['counts'], 'skips':sorted(skipped),
                               'retained_v201':len(set(baseline['v201']) & discovered),
                               'retained_v202':len(retained & discovered),
                               'retained_v203':len(v203 & discovered),
                               'new_v204':len((v204-v203) & discovered),
                               'retained_v204':len(v204 & discovered),
                               'new_v205':len((v205-v204) & discovered)}
            if (tests['counts']['error'] or tests['counts']['failed'] or skipped-ALLOWED_SKIPS
                    or report['tests']['retained_v201']!=152 or len(retained)!=209 or retained-discovered
                    or len(v203)!=313 or len(v204)!=336 or v204-discovered
                    or len(v205)<=336 or v205-discovered
                    or len(discovered)!=tests['tests'] or tests['counts']['passed']+len(skipped)!=tests['tests']):
                raise RuntimeError('回归未通过或存在非预期跳过')
            smoke([python, 'main.py'], False)
            run(build_arguments(python))
            exe = ROOT/'dist/SecondhandRadarPro.exe'
            raw = exe.read_bytes()
            report['exe_pe'] = inspect_pe(raw)
            report['exe_sha256'] = hashlib.sha256(raw).hexdigest()
            smoke([exe], True)
            report['status'] = ('WINDOWS_EXE_BUILT_AND_SMOKE_PASSED' if report['native_windows']
                                else 'WINDOWS_PE_BUILT_WINE_SMOKE_PASSED')
            if report['windows_11']:
                report['windows11_acceptance'] = 'SOURCE_AND_EXE_SMOKE_PASSED'
    except Exception as error:
        if report['status'] == 'RUNNING':
            report['status'] = 'FAILED'
        report['error'] = str(error)
    report['finished_utc'] = datetime.now(timezone.utc).isoformat()
    snapshot()
    with log.open('a', encoding='utf-8') as stream:
        stream.write('\nRESULT\n'+json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(report['status'])
    print(log)
    return 0 if report['status'] in ('PREFLIGHT_PASSED_NOT_BUILT', 'WINDOWS_EXE_BUILT_AND_SMOKE_PASSED',
                                     'WINDOWS_PE_BUILT_WINE_SMOKE_PASSED') else 1


if __name__=='__main__':
    from radar.console import configure_output
    configure_output()
    sys.exit(main())

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from build_windows import validate_inputs,build_arguments,ROOT


class BuildPlanTests(unittest.TestCase):
    def test_windows_wheel_integrity_dependencies_and_pe_bootloader(self):
        r=validate_inputs();self.assertTrue(r['windows_bootloader_PE']);self.assertTrue(r['windows_conditional_dependencies_present']);self.assertEqual(r['wheel_hashes'],7)
    def test_packaging_arguments_include_browser_modules_and_resources(self):
        args=build_arguments('python.exe')
        for value in ['radar.browser_import','radar.clipboard_html','radar.build_smoke','examples/import_template.csv;examples','docs/使用手册.md;docs','data/risk_rules.json;data','--windowed','--onefile']:
            self.assertIn(value,args)
    @unittest.skipIf(os.name=='nt','原生Windows需执行真正构建，此用例只验证Linux拒绝冒充')
    def test_nonwindows_build_is_not_reported_success(self):
        p=subprocess.run([sys.executable,'build_windows.py'],cwd=ROOT,capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0)
        r=json.loads((ROOT/'reports/windows_build_status.json').read_text(encoding='utf-8'))
        self.assertEqual(r['status'],'NOT_RUN_NO_WINDOWS');self.assertFalse(r['native_windows'])

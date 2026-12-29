"""Offline checks for target machine reports, imports, privacy and GUI actions."""
from contextlib import redirect_stdout,redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from tkinter import ttk

from build_windows import check_smoke
from radar.acceptance import (check_saved_page,run_target_check,classify,PASS_X64,PASS_ARM)
from radar.app import App,main
from radar.cli import main as cli
from radar.zhuanzhuan import SearchError
from .test_v205_sources import HTML,FAKE_SECRET,parsed,fixture,EXAMPLES,OBSERVED
from .test_v203_ui import children

GUI=os.name=='nt' or bool(os.getenv('DISPLAY'))


def native_fixture(**changes):
    # Unit coverage of decision logic only. This is never a real runtime report.
    return dict(dict(native_windows=True,windows_11=True,execution_layer='native Windows',
                     wine=None,process='x64',host='x64',bits=64,frozen=True,
                     python_311=True,exe_sha256='1'*64,smoke='PASSED'),**changes)


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='验收 目录_')
        self.addCleanup(self.temp.cleanup)
        self.dir=Path(self.temp.name)

    def test_wine_and_other_os_cannot_claim_windows11(self):
        for values in [dict(native_windows=False),dict(wine='11.0'),dict(windows_11=False),
                       dict(execution_layer='Wine 11.0'),dict(execution_layer='Linux')]:
            self.assertEqual(classify(native_fixture(**values)),('INCOMPLETE_NOT_WINDOWS11',3))

    def test_unproven_architecture_wrong_python_or_source_unqualified(self):
        for changes in [dict(exe_sha256=''),dict(bits=32),dict(process='x86'),dict(host='unknown'),
                        dict(frozen=False),dict(python_311=False),dict(process='arm64')]:
            self.assertEqual(classify(native_fixture(**changes))[1],3)

    def test_arm_and_x64_must_have_different_outcomes(self):
        self.assertEqual(classify(native_fixture(host='arm64')),(PASS_ARM,0))
        self.assertEqual(classify(native_fixture(host='x64')),(PASS_X64,0))
        self.assertNotEqual(PASS_X64,PASS_ARM)

    def test_failure_beats_platform_identification(self):
        for values in [dict(smoke='FAILED'),dict(saved_page={'status':'FAILED'}),dict(smoke='NOT_RUN')]:
            self.assertEqual(classify(native_fixture(**values)),('FAILED',1))

    def test_untrusted_report_never_overwrites_an_existing_file(self):
        report=self.dir/'检查.json'
        report.write_text('private',encoding='utf-8')
        self.assertEqual(run_target_check(report),2)
        self.assertEqual(report.read_text(encoding='utf-8'),'private')
        self.assertEqual(run_target_check(self.dir/'生产.sqlite3'),2)
        self.assertFalse((self.dir/'生产.sqlite3').exists())

    def test_argument_scope_prevents_accidental_data_dir(self):
        for options in [['--check-saved-html',str(HTML)],['--target-check-output','err.json','--demo'],
                        ['--target-check-output','err.json','--data-dir',str(self.dir)]]:
            with patch.object(sys,'argv',['main.py']+options),redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:main()
                self.assertEqual(err.exception.code,2)
        self.assertFalse(list(self.dir.iterdir()))

    def test_optional_saved_page_strips_filename_title_and_url_from_report(self):
        with patch('urllib.request.urlopen',side_effect=AssertionError('网络请求')):
            result=check_saved_page(HTML,self.dir)
        self.assertEqual(result['unconfirmed_observations'],15)
        self.assertEqual(result['project_results'],15)
        self.assertEqual((result['file_timestamps'],result['publication_times']),(15,0))
        text=json.dumps(result,ensure_ascii=False)
        self.assertFalse(any(x in text for x in ('http','LED',str(self.dir),HTML.name,'ejy970000000002')))
        with self.assertRaises(ValueError):check_saved_page(HTML,self.dir)

    def test_copying_ordinary_html_does_not_invent_observation_times(self):
        one=EXAMPLES/'topics/topic_01.html'
        copied=self.dir/'普通 Chrome 保存的网页.htm'
        copied.write_bytes(one.read_bytes())
        result=check_saved_page(copied,self.dir)
        self.assertEqual((result['records'],result['repeat_unchanged'],result['publication_times']),(1,1,1))
        self.assertEqual((result['unconfirmed_observations'],result['verified_unit_sales']),(1,0))

    def test_saved_page_rejects_empty_shell_and_non_html_without_store(self):
        page=self.dir/'网页.html'
        page.write_text('<title>登录</title><script>password</script>',encoding='utf-8')
        for path in [page,self.dir/'abc.json',self.dir/'missing.html']:
            with self.assertRaises(ValueError):check_saved_page(path,self.dir)
        self.assertFalse(list(self.dir.glob('*.sqlite3')))

    def test_cli_distinguishes_both_prices_and_no_unit_valuation(self):
        args=['cli','--data-dir',str(self.dir),'--import-browser',str(HTML),'--analyse']
        with patch.object(sys,'argv',args),redirect_stdout(io.StringIO()) as out:cli()
        entries=[json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(entries[0]['browser_import']['new'],15)
        target=next(row for row in entries[1:] if row['url'].endswith('ejy970000000002'))
        self.assertEqual((target['asking_price_cents'],target['project_price_cents']),(1390000,9210000))
        self.assertEqual(target['project_unit'],'元')
        self.assertTrue(all(x['profit'] is None and x['sold_price_cents'] is None for x in entries[1:]))

    def test_missing_project_acceptance_invalidates_a_previously_complete_report(self):
        f=self.dir/'fixture.json'
        # A prior release's value for all existing gates must no longer suffice.
        body=dict(status='PASSED',os_name='nt',frozen=True,bundled_samples=True,execution_layer='Wine',
                  bits=64,imported_records=73,no_market_profit=True,sqlite_persistence=True,synthetic_only=True,
                  no_false_sold_prices=True,image_decoder=True,known_risks=True,placeholder_urls_filtered=True,
                  versions=True,asking_outlier=True,topic_csv_deduplicated=True,
                  model_boundary=dict(synthetic_only=True,base_samples=0,plus_samples=5,base_profit_blocked=True))
        f.write_text(json.dumps(body),encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError,'published_projects'):check_smoke(f,True,'Wine')
        body['published_projects']=dict(records=15,different_prices=7,verified_unit_sales=0,
                                        profit_outputs=0,unconfirmed_times=15)
        f.write_text(json.dumps(body),encoding='utf-8')
        check_smoke(f,True,'Wine')
        body['published_projects']['profit_outputs']=1
        f.write_text(json.dumps(body),encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError,'published_projects'):check_smoke(f,True,'Wine')

    @unittest.skipUnless(GUI,'图形显示不可用')
    def test_complete_target_check_under_source_is_never_a_frozen_pass(self):
        report=self.dir/'检查.json'
        with patch('radar.app.webbrowser.open',side_effect=AssertionError('不打开浏览器')):
            self.assertEqual(run_target_check(report,HTML),3)
        text=report.read_text(encoding='utf-8')
        result=json.loads(text)
        self.assertEqual((result['smoke'],result['imported_records'],result['page_count']),('PASSED',73,9))
        self.assertEqual(result['saved_page']['records'],15)
        self.assertFalse(result['browser_launched'] or result['notification_checked'] or result['frozen'])
        self.assertFalse(any(x in text for x in ('https://','http://','ejy970000000002',HTML.name,self.dir.name,sys.executable)))
        self.assertEqual(list(self.dir.iterdir()),[report])


@unittest.skipUnless(GUI,'图形显示不可用')
class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='授权测试_')
        self.app=App(Path(self.temp.name))
        self.app.update()

    def tearDown(self):
        errors=list(self.app.ui_errors)
        with patch('radar.app.messagebox.askyesno',return_value=True):
            self.app.shutdown()
        self.temp.cleanup()
        self.assertFalse(errors)

    def drain(self):
        end=time.monotonic()+10
        while self.app.busy and time.monotonic()<end:
            self.app.update()
            time.sleep(.025)
        self.app.update()
        self.assertFalse(self.app.busy)

    def test_authorization_declined_no_key_prompt_no_search(self):
        with patch('radar.app.simpledialog.askstring',return_value='模拟') as ask,\
             patch('radar.app.messagebox.askyesno',return_value=False),\
             patch('radar.zhuanzhuan.search_once') as search:
            self.app.read_authorized_zz()
        self.assertEqual(ask.call_count,1)
        search.assert_not_called()
        self.assertFalse(self.app.busy or self.app.store.listings())

    def test_cancel_password_no_query_or_balance_changes(self):
        with patch('radar.app.simpledialog.askstring',side_effect=['模拟',None]) as ask,\
             patch('radar.app.messagebox.askyesno',return_value=True),\
             patch('radar.zhuanzhuan.search_once') as search:
            self.app.read_authorized_zz()
        self.assertEqual(ask.call_args.kwargs['show'],'*')
        search.assert_not_called()
        self.assertFalse(self.app.store.listings() or self.app.store.notifications())

    def test_preview_cancel_does_not_write_or_store_auth(self):
        with patch('radar.app.simpledialog.askstring',side_effect=['模拟',FAKE_SECRET]),\
             patch('radar.app.messagebox.askyesno',return_value=True),\
             patch('radar.zhuanzhuan.search_once',return_value=parsed(fixture())),\
             patch('radar.app.preview_import',return_value=False) as preview:
            self.app.read_authorized_zz()
            self.drain()
        self.assertNotIn(FAKE_SECRET,preview.call_args.args[1])
        self.assertFalse(self.app.store.listings() or self.app.store.notifications())

    def test_protocol_error_then_reconfirmation_and_db_contains_no_secret(self):
        with patch('radar.app.simpledialog.askstring',side_effect=['模拟',FAKE_SECRET]*2),\
             patch('radar.app.messagebox.askyesno',return_value=True),\
             patch('radar.zhuanzhuan.search_once',side_effect=[SearchError('401'),parsed(fixture())]),\
             patch('radar.app.messagebox.showerror') as errors,\
             patch('radar.app.preview_import',return_value=True) as preview,\
             patch('radar.app.messagebox.showinfo'):
            self.app.read_authorized_zz()
            self.drain()
            self.assertEqual((errors.call_count,preview.call_count),(1,0))
            self.assertFalse(self.app.store.listings())
            self.app.read_authorized_zz()
            self.drain()
        self.assertEqual(len(self.app.store.listings()),1)
        self.assertEqual(self.app.store.active_sample_count(),0)
        self.assertTrue(all(not a['profit'] for a in self.app.analyses.values()))
        self.assertNotIn(FAKE_SECRET,'\n'.join(self.app.store.conn.iterdump()))
        self.assertNotIn(FAKE_SECRET,self.app.status.get())

    def test_real_saved_projects_preview_and_history_only_with_matching_link(self):
        with patch('radar.app.filedialog.askopenfilenames',return_value=[HTML]),\
             patch('radar.app.confirm_browser_observation',return_value={'confirmed':False,'observed_at':OBSERVED}),\
             patch('radar.app.messagebox.showinfo'),patch('radar.app.preview_import',return_value=True) as preview:
            self.app.browser_html_dialog()
            self.drain()
        self.assertIn('公示项目成交价 92100.00 元',preview.call_args.args[1])
        self.assertEqual(len(self.app.items),15)
        self.assertFalse(self.app.rank.get_children())
        self.app.scope_filter.set('已售或下架')
        self.app.refresh()
        self.assertEqual(len(self.app.rank.get_children()),15)
        item=next(i for i in self.app.items.values() if i.external_id=='ejy970000000003')
        self.assertFalse(item.page_observed_at or item.published_at or item.sold_price)
        self.app.rank.selection_set(item.key)
        self.app.show_detail()
        self.assertIn('499606.00 元/34个',self.app.detail.get('1.0','end'))
        with patch('radar.app.webbrowser.open',return_value=True) as browser:
            self.app.open_selected()
        browser.assert_called_once_with(item.url)

    def test_no_new_pages_and_entry_control_visible_at_minimum_window_width(self):
        self.app.book.select(self.app.pages['sources'])
        self.app.geometry('1120x760')
        self.app.update()
        self.assertEqual(len(self.app.book.tabs()),9)
        button=next(w for w in children(self.app) if isinstance(w,ttk.Button) and
                    w.cget('text')=='转转授权查询')
        self.assertTrue(button.winfo_ismapped())
        self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),
                             self.app.winfo_rootx()+self.app.winfo_width())

    def test_scaled_import_actions_fit_and_source_table_remains_scrollable(self):
        self.app.shutdown()
        class ScaledApp(App):
            def _style(self):
                self.tk.call('tk','scaling',192/72)
                super()._style()
        self.app=ScaledApp(Path(self.temp.name)/'大字体')
        self.app.book.select(self.app.pages['sources'])
        for geometry in ('1120x760','1440x930','1120x760'):
            self.app.geometry(geometry)
            self.app.update()
            buttons=[w for w in children(self.app.pages['sources']) if isinstance(w,ttk.Button)]
            self.assertEqual(len(buttons),13)
            for btn in buttons:
                self.assertTrue(btn.winfo_ismapped(),btn.cget('text'))
                self.assertGreaterEqual(btn.winfo_width(),btn.winfo_reqwidth(),btn.cget('text'))
                self.assertGreaterEqual(btn.winfo_height(),btn.winfo_reqheight(),btn.cget('text'))
            self.assertGreaterEqual(self.app.source_tree.winfo_height(),120)
            self.app.source_canvas.yview_moveto(1)
            self.app.update()
            self.assertAlmostEqual(self.app.source_canvas.yview()[1],1,places=2)
            self.app.source_canvas.yview_moveto(0)


class RedirectedOutputTests(unittest.TestCase):
    """Reproduce an English Windows pipe even on the Linux runner."""
    root=Path(__file__).resolve().parents[1]

    def launch(self,*args):
        import subprocess
        env={**os.environ,'PYTHONIOENCODING':'cp1252:strict','PYTHONDONTWRITEBYTECODE':'1'}
        p=subprocess.run([sys.executable,'-B','-X','utf8=0',*map(str,args)],env=env,cwd=self.root,
                         stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
        self.assertEqual(p.returncode,0,p.stderr.decode('utf-8','replace')[-1000:])
        return p.stdout.decode('utf-8')

    def test_redirected_stdout_and_stderr_are_utf8_without_console_mode(self):
        from radar.console import configure_output
        for enc in ('cp1252','ascii','gbk'):
            raw=io.BytesIO()
            with io.TextIOWrapper(raw,encoding=enc,errors='strict') as redirected:
                with patch.object(sys,'stdout',redirected),patch.object(sys,'stderr',redirected):
                    configure_output()
                    print('中文商品 💾',end='')
                    sys.stderr.write('，日志')
                    redirected.flush()
                self.assertEqual(raw.getvalue(),'中文商品 💾，日志'.encode())

    def test_output_configuration_leaves_embedded_captures_and_gui_streams_alone(self):
        from radar.console import configure_output
        stream=io.StringIO()
        with patch.object(sys,'stdout',stream),patch.object(sys,'stderr',None):
            configure_output()
            print('测试')
            self.assertIs(sys.stdout,stream)
            self.assertIsNone(sys.stderr)
        self.assertEqual(stream.getvalue(),'测试\n')

    def test_cli_redirected_cp1252_chinese_title_and_decision(self):
        with tempfile.TemporaryDirectory(prefix='命令行导入 资料') as tmp:
            stdout=self.launch('-m','radar.cli','--data-dir',tmp,'--import-browser',
                               EXAMPLES/'topics/topic_01.html','--analyse')
            data=[json.loads(line) for line in stdout.splitlines()]
            self.assertEqual(data[0]['browser_import']['new'],1)
            self.assertIn('笔记本',data[1]['title'])
            self.assertEqual(data[1]['decision_status'],'尚未确认在售')
            self.assertIsNone(data[1]['profit'])

    def test_project_tool_redirected_cp1252_exits_successfully(self):
        with tempfile.TemporaryDirectory(prefix='核验 资料') as tmp:
            path=Path(tmp)/'项目结果.json'
            stdout=self.launch('tools/verify_project_results.py','--output',path)
            self.assertIn('e交易二手设备',stdout)
            self.assertIn('PASSED',stdout)
            payload=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(payload['combined_database']['distinct_urls'],88)
            self.assertEqual(payload['combined_database']['profit_outputs'],0)

    def test_quote_replay_redirected_cp1252_keeps_market_reports_readable(self):
        with tempfile.TemporaryDirectory(prefix='回放 资料') as tmp:
            stdout=self.launch('tools/replay_samples.py','--output',tmp)
            self.assertIn('明确风险排除',stdout)
            self.assertIn('PASSED 73',stdout)
            payload=json.loads((Path(tmp)/'模拟回放结果.json').read_text(encoding='utf-8'))
            self.assertEqual(payload['verified_sales'],0)
            self.assertEqual(payload['nonempty_profit_outputs'],0)

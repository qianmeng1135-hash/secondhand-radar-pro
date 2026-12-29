"""Real Tk widget tests on available display, no screenshot mockups."""
import json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
from .web_fixtures import OFFERS
import tempfile
import time
import unittest
from unittest.mock import patch
from radar.app import App
from radar.engine import DEFAULT_COSTS
from radar.ledger import totals,save_trade
from .fixtures import seed,fixture


@unittest.skipUnless(os.name=='nt' or os.getenv('DISPLAY'),'无图形显示，跳过真实Tk界面测试')
class UiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.network=patch('urllib.request.urlopen',side_effect=OSError('TEST: network disabled'));self.network.start()
        self.app=App(Path(self.temp.name),True);self.app.update()
    def tearDown(self):
        errors=list(self.app.ui_errors)
        if not self.app.closed:self.app.shutdown()
        self.network.stop();self.temp.cleanup()
        self.assertEqual(errors,[], 'Tk回调不得静默失败')
    def test_offline_startup_all_nine_pages(self):
        self.assertEqual(len(self.app.book.tabs()),9)
        for tab in self.app.book.tabs():self.app.book.select(tab);self.app.update()
        self.assertEqual(totals(self.app.store)['cash'],0)
    def test_rank_selection_profit_and_evidence(self):
        seed(self.app.store);self.app.refresh();self.app.update()
        key=fixture(50).key;self.app.rank.selection_set(key);self.app.show_detail()
        text=self.app.detail.get('1.0','end')
        self.assertIn('不是成功率',text);self.assertIn('保守',text);self.assertIn('模拟凭证',text)
    def test_sort_filter_and_task_management(self):
        seed(self.app.store);self.app.refresh();self.app.sort('buy');self.app.search.set('DEMO-02');self.app.update()
        self.assertEqual(len(self.app.rank.get_children()),1)
        self.app.load_tasks();self.assertEqual(len(self.app.store.tasks()),6)
        key=self.app.store.tasks()[0]['id'];self.app.task_tree.selection_set(key);self.app.copy_task()
        self.assertEqual(len(self.app.store.tasks()),7)
    def test_dark_light_themes(self):
        self.app.toggle_theme();self.app.update();self.assertEqual(self.app.theme,'深色')
        self.app.toggle_theme();self.app.update();self.assertEqual(self.app.theme,'浅色')
    def test_manual_profit_calculator(self):
        for k,v in {'buy':'40','ideal':'120','base':'110','conservative':'100'}.items():self.app.calc_vars[k].set(v)
        self.app.calculate();self.assertIn('盈亏平衡',self.app.calc_text.get('1.0','end'))
    def test_market_price_evidence_view(self):
        seed(self.app.store);self.app.refresh();key=self.app.market_tree.get_children()[0]
        self.app.market_tree.selection_set(key);self.app.market_detail();self.assertIn('挂牌价只作列表',self.app.market_text.get('1.0','end'))
    def test_simulation_never_adds_cash_on_dashboard(self):
        save_trade(self.app.store,{'title':'模拟交易','mode':'模拟','buy_price':1000,'sale_price':10000,'closed':True})
        self.app.refresh();self.assertIn('0.00',self.app.kpis[3].get());self.assertEqual(totals(self.app.store)['cash'],0)
    def test_background_import_and_main_thread_refresh(self):
        self.app.run_job(lambda store:store.upsert(fixture(80)))
        deadline=time.monotonic()+5
        while self.app.busy and time.monotonic()<deadline:self.app.update();time.sleep(.02)
        self.assertFalse(self.app.busy);self.assertEqual(len(self.app.items),1)
    def test_real_mode_empty_no_demo_autoload(self):
        self.app.shutdown()
        self.app=App(Path(self.temp.name)/'real',False);self.app.update()
        self.assertEqual(len(self.app.items),0);self.assertFalse(self.app.demo)
    def check_window(self, grabber):
        # Check the mapped Tk window in memory only. Never write the desktop to disk.
        x, y = self.app.winfo_rootx(), self.app.winfo_rooty()
        width, height = self.app.winfo_width(), self.app.winfo_height()
        self.assertGreater(min(width, height), 0)
        with grabber.grab(bbox=(x, y, x+width, y+height), xdisplay=os.getenv('DISPLAY')) as window:
            self.assertEqual(window.size, (width, height))

    def test_screenshots_of_actual_demo_widgets(self):
        try:from PIL import ImageGrab
        except ImportError:self.skipTest('Pillow未安装，跳过实际窗口截图')
        seed(self.app.store);self.app.refresh();self.app.update()
        self.app.rank.selection_set(fixture(50).key);self.app.show_detail();self.app.update()
        self.check_window(ImageGrab)
        self.app.toggle_theme();self.app.update()
        self.check_window(ImageGrab)

    def test_real_html_import_through_existing_gui(self):
        self.app.shutdown();self.app=App(Path(self.temp.name)/'合成页面中文目录',False);self.app.update()
        pages=tuple(str(p) for p in sorted(OFFERS.glob('*.html')))
        with patch('radar.app.filedialog.askopenfilenames',return_value=pages), \
             patch('radar.app.confirm_browser_observation',side_effect=lambda parent,name,saved,suggested:{'confirmed':True,'observed_at':suggested}), \
             patch('radar.app.preview_import',return_value=True),patch('radar.app.messagebox.showinfo'):
            self.app.browser_html_dialog()
            deadline=time.monotonic()+10
            while self.app.busy and time.monotonic()<deadline:self.app.update();time.sleep(.02)
        self.assertFalse(self.app.busy);self.assertEqual(len(self.app.items),61)
        self.assertGreaterEqual(len(self.app.rank.get_children()),10)
        self.assertTrue(all(r['profit'] is None for r in self.app.analyses.values()))
        self.assertEqual(len(self.app.book.tabs()),9,'本轮不增加页面')
        key=next(k for k,v in self.app.items.items() if v.external_id=='990000000000000002')
        self.app.rank.selection_set(key);self.app.show_detail()
        with patch('radar.app.webbrowser.open',return_value=True) as opened:self.app.open_selected()
        self.assertIn('990000000000000002',opened.call_args.args[0]);self.assertIn('挂牌快照',self.app.detail.get('1.0','end'))
        try:
            from PIL import ImageGrab
            self.app.update();self.check_window(ImageGrab)
        except ImportError:pass

    def test_cancelled_browser_preview_does_not_write_records(self):
        from radar.browser_import import read_saved_page
        self.app.shutdown();self.app=App(Path(self.temp.name)/'real',False);self.app.update()
        page=next(OFFERS.glob('*.html'))
        with patch('radar.app.preview_import',return_value=False):self.app.browser_preview(read_saved_page(page))
        self.assertEqual(len(self.app.store.listings()),0)

    def test_observation_time_confirmation_defaults_unchecked(self):
        from radar.dialogs import Form,confirm_browser_observation
        captured=[]
        def cancel():
            dialog=next(w for w in self.app.winfo_children() if isinstance(w,Form))
            captured.append(dialog.values['confirmed'].get());dialog.destroy()
        self.app.after(80,cancel)
        result=confirm_browser_observation(self.app,'普通Ctrl+S保存.html','2000-01-01T00:00:00+00:00')
        self.assertIsNone(result);self.assertEqual(captured,[False])

    def test_normal_saved_html_actual_time_dialog_and_gui_import(self):
        from radar.dialogs import Form
        self.app.shutdown();self.app=App(Path(self.temp.name)/'中文时间验证',False);self.app.update()
        original=next(OFFERS.glob('*.html'))
        page=Path(self.temp.name)/'普通保存_没有自定义时间.html'
        page.write_text(original.read_text(encoding='utf-8').replace('name="radar-observed-at"','name="no-observed-time"'),encoding='utf-8')
        os.utime(page,(946684800,946684800))
        observed=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(timespec='seconds')
        def confirm():
            dialog=next(w for w in self.app.winfo_children() if isinstance(w,Form))
            dialog.values['confirmed'].set(True);dialog.values['observed_at'].set(observed);dialog.accept()
        self.app.after(80,confirm)
        with patch('radar.app.filedialog.askopenfilenames',return_value=[str(page)]), \
             patch('radar.app.preview_import',return_value=True),patch('radar.app.messagebox.showinfo'):
            self.app.browser_html_dialog()
            deadline=time.monotonic()+10
            while self.app.busy and time.monotonic()<deadline:self.app.update();time.sleep(.02)
        self.assertFalse(self.app.busy);self.assertGreaterEqual(len(self.app.items),10)
        for item in self.app.items.values():
            self.assertEqual(item.page_observed_at,observed);self.assertEqual(item.observation_time_basis,'用户确认')
            self.assertEqual(item.file_saved_at,'2000-01-01T00:00:00+00:00');self.assertEqual(item.published_at,'')
        key=self.app.rank.get_children()[0];self.app.rank.selection_set(key);self.app.show_detail()
        detail=self.app.detail.get('1.0','end')
        for label in ('网页观察时间','文件保存时间','导入时间','商品发布时间','非占位候选','未下载/解码验证'):
            self.assertIn(label,detail)
        self.assertTrue(all(r['profit'] is None for r in self.app.analyses.values()))

    def test_unconfirmed_time_import_remains_unknown_through_gui(self):
        self.app.shutdown();self.app=App(Path(self.temp.name)/'real',False);self.app.update()
        page=next(OFFERS.glob('*.html'))
        with patch('radar.app.filedialog.askopenfilenames',return_value=[str(page)]), \
             patch('radar.app.confirm_browser_observation',return_value={'confirmed':False,'observed_at':'ignored'}), \
             patch('radar.app.preview_import',return_value=True),patch('radar.app.messagebox.showinfo'):
            self.app.browser_html_dialog()
            deadline=time.monotonic()+10
            while self.app.busy and time.monotonic()<deadline:self.app.update();time.sleep(.02)
        self.assertTrue(self.app.items)
        self.assertTrue(all(not i.page_observed_at for i in self.app.items.values()))
        self.assertTrue(all(r['profit'] is None for r in self.app.analyses.values()))

    def test_cancel_observation_dialog_writes_nothing(self):
        self.app.shutdown();self.app=App(Path(self.temp.name)/'real',False);self.app.update()
        page=next(OFFERS.glob('*.html'))
        with patch('radar.app.filedialog.askopenfilenames',return_value=[str(page)]), \
             patch('radar.app.confirm_browser_observation',return_value=None),patch('radar.app.preview_import') as preview:
            self.app.browser_html_dialog()
        preview.assert_not_called();self.assertEqual(self.app.store.listings(),[])

    def test_revoked_sample_excluded_from_dashboard_kpi(self):
        from .fixtures import sold
        seed(self.app.store);self.app.refresh();self.assertEqual(self.app.kpis[2].get(),'6')
        self.app.store.revoke_verification(sold(0).key,actor='模拟',reason='撤销测试',confirmed=True)
        self.app.refresh();self.assertEqual(self.app.kpis[2].get(),'5')
        self.assertEqual(self.app.store.conn.execute('SELECT count(*) FROM samples').fetchone()[0],6)

    def test_separate_revoke_button_keeps_audit_visible(self):
        seed(self.app.store);self.app.refresh();key=fixture(50).key;self.app.rank.selection_set(key)
        with patch('radar.app.Form.show',return_value={'actor':'模拟核验人','reason':'人工撤销模拟核验','sale':False,'item_check':True}), \
             patch('radar.app.messagebox.askyesno',return_value=True):self.app.revoke_selected()
        self.assertFalse(self.app.store.get_listing(key).item_checked)
        self.app.rank.selection_set(key);self.app.show_detail()
        self.assertIn('人工撤销模拟核验',self.app.detail.get('1.0','end'))

    def test_listing_form_edit_preserves_unexposed_provenance_fields(self):
        from radar.dialogs import listing_dialog,LISTING_FIELDS
        old=fixture(88,source_method='浏览器辅助导入：公开详情',page_observed_at='2026-01-01T00:00:00+00:00',
                    file_saved_at='2026-01-02T00:00:00+00:00',capture_hash='a'*64,
                    image_urls='https://img.example.invalid/product.jpg')
        raw={key:old.export()[key] for key,_,_ in LISTING_FIELDS};raw['notes']='【模拟】人工补充备注'
        with patch('radar.dialogs.Form.show',return_value=raw):updated=listing_dialog(self.app,old,True)
        for name in ('source_method','page_observed_at','file_saved_at','capture_hash','image_urls'):
            self.assertEqual(getattr(updated,name),getattr(old,name))

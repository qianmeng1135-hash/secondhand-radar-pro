"""Real Tk controls and background queue, isolated stores, no external requests."""
import json
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from radar.app import App
from radar.dialogs import Form, confirm_browser_observation
from radar.public_feed import parse_feed
from radar.build_smoke import load_corpus
from .fixtures import sold

from .web_fixtures import PUBLIC
META=json.loads((PUBLIC/'sources.json').read_text(encoding='utf-8'))
FIRST=PUBLIC/META['details'][0]['excerpt']
TIME=META['details'][0]['observed_at']


def children(w):
    yield w
    for child in w.winfo_children():
        yield from children(child)


def feed():
    return parse_feed((PUBLIC/'feed_excerpt.json').read_bytes(),META['feed']['observed_at'])


@unittest.skipUnless(os.name=='nt' or os.getenv('DISPLAY'),'图形显示不可用')
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory(prefix='观察界面_')
        self.app=App(Path(self.d.name),False)
        self.app.update()

    def tearDown(self):
        errors=list(self.app.ui_errors)
        if not self.app.closed:
            with patch('radar.app.messagebox.askyesno',return_value=True):
                self.app.shutdown()
        self.d.cleanup()
        self.assertEqual(errors,[])

    def wait(self):
        end=time.monotonic()+12
        while self.app.busy and time.monotonic()<end:
            self.app.update()
            time.sleep(.02)
        self.assertFalse(self.app.busy)
        self.app.update()

    def test_denied_subscription_never_opens_network(self):
        with patch('radar.app.messagebox.askyesno',return_value=False),\
             patch('radar.public_feed.fetch_once') as fetch:
            self.app.read_public_feed()
            fetch.assert_not_called()
            self.assertFalse(self.app.busy)
            self.assertFalse(self.app.store.listings())

    def test_preview_cancel_no_write_or_desktop_notification(self):
        self.app.store.set_setting('desktop_notifications',True)
        with patch('radar.app.messagebox.askyesno',return_value=True),\
             patch('radar.public_feed.fetch_once',return_value=feed()),\
             patch('radar.app.preview_import',return_value=False) as preview,\
             patch('radar.app.desktop_notify') as notify:
            self.app.read_public_feed()
            self.wait()
            preview.assert_called_once()
            notify.assert_not_called()
            self.assertFalse(self.app.store.listings())
            self.assertFalse(self.app.store.notifications())

    def test_fail_then_reopen_feed_works_in_actual_worker(self):
        with patch('radar.app.messagebox.askyesno',return_value=True),\
             patch('radar.public_feed.fetch_once',side_effect=[ValueError('模拟断网'),feed()]) as fetch,\
             patch('radar.app.preview_import',return_value=True) as preview,\
             patch('radar.app.messagebox.showinfo') as done,patch('radar.app.messagebox.showerror') as error:
            self.app.read_public_feed()
            self.wait()
            self.assertEqual((fetch.call_count,error.call_count,preview.call_count),(1,1,0))
            self.assertFalse(self.app.items)
            self.app.read_public_feed()
            self.wait()
            self.assertEqual((fetch.call_count,preview.call_count,done.call_count),(2,1,1))
            self.assertEqual(len(self.app.items),4)
            self.assertTrue(all(r['profit'] is None for r in self.app.analyses.values()))
            for row in self.app.items.values():
                self.assertIn(row.url,preview.call_args.args[1])
                self.assertIn(row.asking_evidence,preview.call_args.args[1])

    def test_batch_cancel_on_second_html_leaves_first_uncommitted(self):
        with patch('radar.app.filedialog.askopenfilenames',return_value=[FIRST,PUBLIC/META['details'][1]['excerpt']]),\
             patch('radar.app.confirm_browser_observation',side_effect=[{'confirmed':True,'observed_at':TIME},None]),\
             patch('radar.app.preview_import') as preview:
            self.app.browser_html_dialog()
            preview.assert_not_called()
            self.assertFalse(self.app.busy)
            self.assertFalse(self.app.store.listings())

    def test_invalid_time_reprompts_without_silently_using_file_time(self):
        with patch('radar.dialogs.Form') as form,patch('radar.dialogs.messagebox.showerror') as showerror:
            form.return_value.show.side_effect=[{'confirmed':True,'observed_at':'2025-01-01'},
                                                {'confirmed':True,'observed_at':TIME}]
            result=confirm_browser_observation(self.app,'无时间.html','2020-10-01T00:00:00Z')
            self.assertEqual(result['observed_at'],TIME)
            self.assertEqual(form.call_count,2)
            showerror.assert_called_once()

    def test_changed_input_without_checkmark_discards_unconfirmed_time(self):
        with patch('radar.app.filedialog.askopenfilenames',return_value=[FIRST]),\
             patch('radar.app.confirm_browser_observation',return_value={'confirmed':False,'observed_at':TIME}),\
             patch('radar.app.preview_import',return_value=True),patch('radar.app.messagebox.showinfo'):
            self.app.browser_html_dialog()
            self.wait()
        item=next(iter(self.app.items.values()))
        self.assertEqual((item.page_observed_at,item.observation_time_basis,item.price_kind),('','未知','观察时间未知'))
        self.assertEqual(item.published_at,META['details'][0]['published_at'])
        self.assertTrue(item.file_saved_at)

    def test_real_form_and_preview_buttons_without_site_specific_time_tag(self):
        observed=[]
        def handle():
            win=next((w for w in self.app.winfo_children() if isinstance(w,tk.Toplevel)),None)
            if not win:
                return
            if isinstance(win,Form):
                observed.append((win.values['confirmed'].get(),win.values['observed_at'].get()))
                win.values['confirmed'].set(True)
                win.values['observed_at'].set(TIME)
                win.accept()
                self.app.after(120,handle)
            else:
                widgets=list(children(win))
                boxes=[w for w in widgets if isinstance(w,tk.Text)]
                observed.append(boxes[0].get('1.0','end') if boxes else '')
                button=next((w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='确认批量导入'),None)
                button.invoke() if button else win.destroy()
        def cancel_dialog():
            for w in self.app.winfo_children():
                if isinstance(w,tk.Toplevel):w.destroy()
        with patch('radar.app.filedialog.askopenfilenames',return_value=[FIRST]),\
             patch('radar.app.messagebox.showinfo'):
            guard=self.app.after(7000,cancel_dialog)
            self.app.after(120,handle)
            self.app.browser_html_dialog()
            self.app.after_cancel(guard)
            self.wait()
        self.assertEqual(observed[0],(False,''))
        self.assertIn(META['details'][0]['literal'],observed[1])
        self.assertIn(META['details'][0]['url'],observed[1])
        self.assertIn(META['details'][0]['published_at'],observed[1])
        item=next(iter(self.app.items.values()))
        self.assertEqual((item.page_observed_at,item.observation_time_basis),(TIME,'用户确认'))
        self.assertIsNone(self.app.analyses[item.key]['profit'])

    def test_sold_scope_shows_revocation_and_audit_after_restart(self):
        self.app.shutdown()
        path=Path(self.d.name)/'独立模拟'
        self.app=App(path,True)
        row=sold(16,item_checked=True)
        self.app.store.upsert(row)
        self.app.refresh()
        self.assertNotIn(row.key,self.app.rank.get_children())
        self.app.scope_filter.set('已售或下架')
        self.app.apply_filter()
        self.app.rank.selection_set(row.key)
        with patch('radar.app.Form') as form,patch('radar.app.messagebox.askyesno',side_effect=[False,True]):
            form.return_value.show.return_value={'actor':'模拟核验员','reason':'模拟单据无效',
                                                'sale':True,'item_check':False}
            self.app.revoke_selected()
            self.assertEqual(self.app.store.active_sample_count(),1)
            self.app.revoke_selected()
        self.app.shutdown()
        self.app=App(path,True)
        self.app.scope_filter.set('全部记录')
        self.app.apply_filter()
        self.app.rank.selection_set(row.key)
        self.app.show_detail()
        self.assertIn('模拟单据无效',self.app.detail.get('1.0','end'))
        self.assertIn(row.evidence,self.app.detail.get('1.0','end'))
        self.assertTrue(self.app.items[row.key].item_checked)
        self.assertEqual(self.app.kpis[2].get(),'0')

    def test_browser_dispatch_failure_preserves_original_url(self):
        row=feed().items[0]
        self.app.store.upsert(row)
        self.app.refresh()
        self.app.rank.selection_set(row.key)
        with patch('radar.app.webbrowser.open',return_value=False) as launch:
            with self.assertRaisesRegex(ValueError,'复制原链接'):
                self.app.open_selected()
            launch.assert_called_once_with(row.url)
        self.assertEqual(self.app.store.get_listing(row.key).url,row.url)

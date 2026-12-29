"""Compatibility with old URL keys, multiple SQLite connections and the Windows build path."""
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from build_windows import check_smoke, inspect_pe, validate_inputs
from radar.cli import main as cli
from radar.db import Store
from radar.imports import import_items, parse_text
from radar.model import now
from .fixtures import sold

LINK='https://www.goofish.com/item?id=123456789001'


class LegacyKeyTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='旧数据兼容_')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=Store(self.root/'核验.db',True)
        self.addCleanup(self.db.close)
        past=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        # This intentionally models an old manual row with no external_id.
        self.previous=replace(sold(51,item_checked=True), platform='闲鱼',url=LINK+'&categoryId=10',
                              collected_at=past,external_id='')
        self.record=parse_text('title,platform,url,asking_price,collected_at,is_demo\n'
            '【模拟】报价刷新,闲鱼,'+LINK+'&categoryId=23,43,'+now()+',true\n','csv')[0]
        self.assertNotEqual(self.previous.key,self.record.key)

    def test_incoming_id_recovers_original_proof_with_url_based_key(self):
        self.db.upsert(self.previous)
        self.db.review(self.previous.key,'已观察')
        self.assertEqual(self.db.upsert(self.record),'changed')
        updated=self.db.get_listing(self.record.key)
        self.assertEqual(len(self.db.listings()),1)
        self.assertEqual((updated.key,updated.url),(self.previous.key,self.previous.url))
        self.assertEqual((updated.sold_price,updated.evidence,updated.item_checked,updated.review_state),
                         (10000,self.previous.evidence,True,'已观察'))
        self.assertEqual([x['amount'] for x in self.db.history(self.previous.key)],[4000,4300])
        self.assertEqual(self.db.active_sample_count(),1)

    def test_legacy_alias_persists_after_reopen_and_revoke_is_final_for_csv(self):
        self.db.upsert(self.previous)
        other=Store(self.db.path,True)
        try:
            self.assertEqual(other.get_listing(self.record.key).key,self.previous.key)
            other.revoke_verification(self.record.key,reason='模拟撤销',actor='模拟核验人',confirmed=True,item_check=True)
            other.upsert(self.record)
            other.upsert(replace(self.previous,external_id='123456789001',collected_at=now()))
            self.assertEqual(len(other.listings()),1)
            row=other.get_listing(self.previous.key)
            self.assertFalse(row.item_checked)
            self.assertIsNone(row.sold_price)
            self.assertEqual(other.active_sample_count(),0)
            self.assertEqual(len(other.samples(self.previous.group)),0)
            self.assertIn('显式撤销核验',[r['action'] for r in other.evidence_history(self.record.key)])
        finally:
            other.close()

    def test_ambiguous_legacy_duplicates_stop_merge_without_changing_anything(self):
        self.db.upsert(self.previous)
        second=replace(self.previous,url=LINK+'&categoryId=11',transaction_id='SIM-SECOND')
        self.db.upsert(second)
        with self.assertRaisesRegex(ValueError,'多条旧记录'):
            self.db.upsert(self.record)
        self.assertEqual(self.db.active_sample_count(),2)
        self.assertEqual(len(self.db.listings()),2)
        self.assertTrue(all(i.item_checked and i.evidence==self.previous.evidence for i in self.db.listings()))

    def test_key_mapping_refreshed_after_clear_restore_and_existing_worker(self):
        worker=Store(self.db.path,True)
        self.addCleanup(worker.close)
        self.db.upsert(self.previous)
        self.assertEqual(worker.get_listing(self.record.key).key,self.previous.key)
        backup=self.db.clear()
        self.assertIsNone(worker.get_listing(self.record.key))
        self.db.restore(backup)
        self.assertEqual(self.db.get_listing(self.record.key).key,self.previous.key)
        worker.upsert(self.record)
        self.assertEqual(len(self.db.listings()),1)
        self.assertEqual(self.db.get_listing(self.previous.key).asking_price,4300)

    def test_failed_batch_does_not_leave_an_alias_or_price_event(self):
        with self.assertRaises(ValueError):
            import_items(self.db,[self.previous,replace(self.record,is_demo=False)])
        self.assertFalse(self.db.listings())
        self.assertFalse(self.db.evidence_history(self.previous.key))
        self.assertFalse(self.db.history(self.previous.key))
        self.db.upsert(replace(self.previous,url=LINK+'&categoryId=22'))
        self.assertEqual(self.db.upsert(self.record),'changed')
        self.assertEqual(len(self.db.listings()),1)

    def test_form_preserves_url_based_identity(self):
        from radar.dialogs import listing_dialog
        with patch('radar.dialogs.Form') as form:
            form.return_value.show.return_value=self.previous.export()
            self.assertEqual(listing_dialog(None,self.previous,True).key,self.previous.key)


class CLIAndBuildTests(unittest.TestCase):
    def test_cli_requires_intentional_confirmation_and_lists_unknown(self):
        from .web_fixtures import PUBLIC
        path=str(PUBLIC/'topic_01.html')
        with tempfile.TemporaryDirectory() as tmp:
            common=['cli','--data-dir',tmp,'--import-browser',path,'--analyse']
            with patch.object(sys,'argv',common),redirect_stdout(io.StringIO()) as stdout:
                cli()
            lines=[json.loads(line) for line in stdout.getvalue().splitlines()]
            self.assertEqual(lines[0]['page_observed_at'],'')
            self.assertEqual(lines[1]['decision_status'],'尚未确认在售')
            self.assertIsNone(lines[1]['profit'])
            observed=json.loads((Path(path).parent/'sources.json').read_text(encoding='utf-8'))['details'][0]['observed_at']
            with patch.object(sys,'argv',common+['--observed-at',observed]),redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    cli()
            with patch.object(sys,'argv',common+['--observed-at',observed,'--confirm-observation']), \
                    redirect_stdout(io.StringIO()) as stdout:
                cli()
            lines=[json.loads(line) for line in stdout.getvalue().splitlines()]
            self.assertEqual(lines[0]['page_observed_at'],observed)
            self.assertEqual(lines[0]['browser_import']['new'],0)
            self.assertEqual(lines[1]['price_kind'],'挂牌快照')

    def test_pe_bootloader_and_eight_offline_wheels(self):
        actual=validate_inputs()
        self.assertEqual((actual['wheel_hashes'],actual['imaging_wheel_hashes']),(7,1))
        self.assertEqual(actual['bootloader']['machine'],'0x8664')
        self.assertTrue({'radar.public_feed','PIL.WebPImagePlugin'}<=set(actual['compile_arguments']))

    def test_bad_arch_or_non_gui_pe_cannot_pass(self):
        for machine,magic,subsystem in [(0x14c,0x10b,2),(0x8664,0x20b,3),(0xaa64,0x20b,2)]:
            raw=bytearray(256)
            raw[:2]=b'MZ'
            struct.pack_into('<I',raw,60,64)
            raw[64:68]=b'PE\0\0'
            for pos,value in ((68,machine),(88,magic),(156,subsystem)):
                struct.pack_into('<H',raw,pos,value)
            with self.assertRaises(ValueError):
                inspect_pe(raw)

    def test_wine_smoke_or_partial_corpus_cannot_qualify_as_native(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'模拟启动.json'
            payload={'status':'PASSED','os_name':'nt','frozen':True,'execution_layer':'Wine 11.0',
                     'bits':64,'imported_records':73,'no_market_profit':True,'sqlite_persistence':True,
                     'no_false_sold_prices':True,'known_risks':True,'image_decoder':True,
                     'placeholder_urls_filtered':True,'versions':True,'asking_outlier':True,'bundled_samples':True}
            path.write_text(json.dumps(payload),encoding='utf-8')
            with self.assertRaises(RuntimeError):
                check_smoke(path,True,'native Windows')
            path.write_text(json.dumps(dict(payload,imported_records=31)),encoding='utf-8')
            with self.assertRaises(RuntimeError):
                check_smoke(path,True,'Wine 11.0')

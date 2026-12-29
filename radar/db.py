"""Local SQLite repository. Corrupt files are quarantined, never silently overwritten."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import json
import shutil
import sqlite3
import uuid
from .model import (Listing, V2EX_PLATFORM, now, observation_time, prefer_observation,
                    source_listing_id, group_index)

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS listings(
 key TEXT PRIMARY KEY, group_key TEXT NOT NULL, platform TEXT NOT NULL,
 price INTEGER NOT NULL CHECK(price>0), collected_at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS listing_group ON listings(group_key);
CREATE INDEX IF NOT EXISTS listing_time ON listings(collected_at);
CREATE TABLE IF NOT EXISTS price_history(
 id INTEGER PRIMARY KEY, listing_key TEXT NOT NULL REFERENCES listings(key) ON DELETE CASCADE,
 amount INTEGER NOT NULL, observed_at TEXT NOT NULL, kind TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history_key ON price_history(listing_key);
CREATE TABLE IF NOT EXISTS samples(
 transaction_key TEXT PRIMARY KEY, listing_key TEXT NOT NULL REFERENCES listings(key) ON DELETE CASCADE,
 group_key TEXT NOT NULL, amount INTEGER NOT NULL, sold_at TEXT NOT NULL,
 evidence TEXT NOT NULL, verifier TEXT NOT NULL, holding_days INTEGER, source_trust INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sample_group ON samples(group_key,sold_at);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,
 message TEXT NOT NULL,listing_key TEXT,read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS trades(id TEXT PRIMARY KEY,mode TEXT NOT NULL,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cash_events(id TEXT PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,
 amount INTEGER NOT NULL CHECK(amount>=0),note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS image_checks(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence_events(id INTEGER PRIMARY KEY,at TEXT NOT NULL,listing_key TEXT NOT NULL,
 action TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,before_payload TEXT NOT NULL,after_payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS evidence_by_listing ON evidence_events(listing_key,id);
CREATE TABLE IF NOT EXISTS sample_revocations(transaction_key TEXT PRIMARY KEY,at TEXT NOT NULL,
 actor TEXT NOT NULL,reason TEXT NOT NULL,event_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS item_check_revocations(listing_key TEXT PRIMARY KEY,at TEXT NOT NULL,
 actor TEXT NOT NULL,reason TEXT NOT NULL,event_id INTEGER NOT NULL);
PRAGMA user_version=3;
'''

SALE_FIELDS=('sold_price','sold_at','evidence','evidence_verified','evidence_kind','transaction_id','verifier','holding_days')
IDENTITY_FIELDS=('brand','model','variant','condition','completeness')

# v2.0.2 could leave a superseded transaction behind when its ID was corrected.
# Match the *current* declaration as well as the revocation ledger, without
# deleting historical rows, including when reading older schema-3 backups.
ACTIVE_SAMPLE_SQL = """
 FROM samples s JOIN listings l ON l.key=s.listing_key
 LEFT JOIN sample_revocations r ON r.transaction_key=s.transaction_key
 WHERE r.transaction_key IS NULL
   AND s.transaction_key=l.platform || '|' || json_extract(l.payload,'$.transaction_id')
   AND json_extract(l.payload,'$.state')='已售'
   AND json_extract(l.payload,'$.evidence_verified')=1
   AND json_extract(l.payload,'$.sold_price')=s.amount AND s.amount>0
   AND json_extract(l.payload,'$.evidence')=s.evidence
   AND json_extract(l.payload,'$.sold_at')=s.sold_at
   AND json_extract(l.payload,'$.verifier')=s.verifier
   AND s.group_key=l.group_key
"""


def listing_payload(payload):
    """Screen legacy URLs on read without rewriting old provenance or dates."""
    from .image_quality import screen_listing
    item = Listing(**json.loads(payload))
    screen_listing(item)
    return item


class Store:
    def __init__(self, path, demo=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.demo = bool(demo)
        self.recovery_message = ''
        self.migration_message = ''
        self._open()
        previous=self.conn.execute('PRAGMA user_version').fetchone()[0]
        if previous in (1,2):
            old_kind=self.get_setting('dataset_kind',None)
            if old_kind not in (None,'demo' if demo else 'real'):
                self.conn.close();raise ValueError('演示和真实数据库不能混用')
            backup=self.path.with_name(self.path.name+'.pre-v3-'+uuid.uuid4().hex[:8]+'.sqlite3')
            self.backup(backup)
            self.migration_message='旧数据库已备份后升级到schema3：'+str(backup)
        self.conn.executescript(SCHEMA)
        kind = self.get_setting('dataset_kind', None)
        expected = 'demo' if demo else 'real'
        if kind is not None and kind != expected:
            self.conn.close()
            raise ValueError('演示数据和真实数据不得共用数据库')
        self.set_setting('dataset_kind', expected)
        self._reload_aliases()

    def _reload_aliases(self):
        # Older manual/CSV listings used the URL hash if no external_id was
        # entered. Keep their keys and all FK/audit history. Use an alias
        # only when one and only one existing row owns the product ID.
        self._aliases = {}
        self._alias_version = self.conn.execute('PRAGMA data_version').fetchone()[0]
        for row in self.conn.execute("""SELECT key,payload FROM listings WHERE platform IN (?,?,?)
                  AND COALESCE(json_extract(payload,'$.external_id'),'')=''""",('闲鱼',V2EX_PLATFORM,'转转')):
            self._alias_legacy(Listing(**json.loads(row['payload'])))

    def _alias_legacy(self, item):
        if item.external_id:
            return
        pid = source_listing_id(item.platform,item.url)
        if pid:
            alias = replace(item, external_id=pid).key
            if alias in self._aliases and self._aliases[alias] != item.key:
                self._aliases[alias] = None
            else:
                self._aliases[alias] = item.key

    def _refresh_aliases(self):
        # Another connection (e.g. the GUI worker after restore) may now
        # see a different set of old URL-based identities.
        if self.conn.execute('PRAGMA data_version').fetchone()[0] != self._alias_version:
            self._reload_aliases()

    def identity_conflict(self, item):
        """Do not price duplicated legacy identities or silently merge their audit trails."""
        if item.platform not in ('闲鱼', V2EX_PLATFORM,'转转'):
            return False
        self._refresh_aliases()
        key = item.identity_key
        return key in self._aliases and (self._aliases[key] is None or bool(
            self.conn.execute('SELECT 1 FROM listings WHERE key=?',(key,)).fetchone()))

    def _stored_key(self, key):
        self._refresh_aliases()
        if key not in self._aliases or self.conn.execute('SELECT 1 FROM listings WHERE key=?',(key,)).fetchone():
            return key
        mapped = self._aliases[key]
        if mapped is None:
            raise ValueError('同一平台商品或主题 ID 对应多条旧记录，请先人工核对，未自动合并')
        return mapped

    def _open(self):
        try:
            self.conn = sqlite3.connect(self.path, timeout=10)
            self.conn.row_factory = sqlite3.Row
            if self.conn.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('integrity check failed')
            version = self.conn.execute('PRAGMA user_version').fetchone()[0]
            if version > 3:
                self.conn.close()
                raise ValueError('数据库来自较新版本，请升级软件；原文件未改动')
        except sqlite3.DatabaseError as error:
            if hasattr(self,'conn'):
                self.conn.close()
            if getattr(error,'sqlite_errorcode',None) not in (sqlite3.SQLITE_CORRUPT,sqlite3.SQLITE_NOTADB) \
                    and str(error)!='integrity check failed':
                # Lock, permissions, I/O and out-of-space errors are not proof of corruption.
                raise
            quarantine = self.path.with_name(self.path.name+'.corrupt-'+uuid.uuid4().hex[:8])
            self.path.rename(quarantine)
            for suffix in ('-wal','-shm','-journal'):
                side = Path(str(self.path)+suffix)
                if side.exists():
                    side.rename(Path(str(quarantine)+suffix))
            self.conn = sqlite3.connect(self.path, timeout=10)
            self.conn.row_factory = sqlite3.Row
            self.recovery_message = f'检测到损坏数据库，原文件已保留于 {quarantine}；已创建空库，可在设置中恢复备份。'

    def close(self):
        self.conn.close()

    def get_setting(self, key, default=None):
        row = self.conn.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key, value):
        with self.conn:
            self.conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))

    @contextmanager
    def transaction(self):
        """Serialize read/merge/write with the GUI worker and support nesting."""
        if not self.conn.in_transaction:
            try:
                with self.conn:
                    self.conn.execute('BEGIN IMMEDIATE')
                    yield
            except BaseException:
                self._alias_version = None
                raise
            return
        token = 'nested_' + uuid.uuid4().hex
        self.conn.execute('SAVEPOINT ' + token)
        try:
            yield
        except BaseException:
            self.conn.execute('ROLLBACK TO ' + token)
            self._alias_version = None
            raise
        finally:
            self.conn.execute('RELEASE ' + token)

    def add_notification(self, kind, message, key=None, commit=True):
        self.conn.execute('INSERT INTO notifications(at,kind,message,listing_key) VALUES(?,?,?,?)',
                          (now(),kind,message,key))
        if commit:
            self.conn.commit()

    def _event(self,key,action,actor,reason,before,after):
        def payload(value):return json.dumps(value.payload(),ensure_ascii=False) if value else '{}'
        cursor=self.conn.execute('INSERT INTO evidence_events(at,listing_key,action,actor,reason,before_payload,after_payload) VALUES(?,?,?,?,?,?,?)',
             (now(),key,action,actor,reason,payload(before),payload(after)))
        return cursor.lastrowid

    def evidence_history(self,key):
        key = self._stored_key(key)
        return [dict(r) for r in self.conn.execute('SELECT * FROM evidence_events WHERE listing_key=? ORDER BY id',(key,))]

    def _merge_observation(self, item, old):
        """Refresh observations only. Verification is a separate operation."""
        item.review_state = old.review_state
        item.item_checked = old.item_checked
        incoming_sale = item.sold_price is not None
        for name in SALE_FIELDS:
            setattr(item, name, getattr(old, name))
        if old.sold_price is not None or incoming_sale:
            item.observation_state = item.state
            item.state = old.state
        if old.item_checked or old.sold_price is not None:
            for name in IDENTITY_FIELDS + ('source_trust',):
                setattr(item, name, getattr(old, name))
            # Preserve the evidence context that identified the verified product.
            for name in ('seller_id', 'category', 'url'):
                if getattr(old, name):
                    setattr(item, name, getattr(old, name))
        if old.notes:
            if item.notes and item.notes != old.notes:
                item.observation_notes = item.notes
            else:
                item.observation_notes = old.observation_notes
            item.notes = old.notes
        item.image_paths = old.image_paths or item.image_paths
        item.published_at = old.published_at or item.published_at
        if old.capture_hash and old.capture_hash == item.capture_hash:
            item.local_image_proofs = item.local_image_proofs or old.local_image_proofs
        if old.negotiated_price is not None:
            item.negotiated_price = old.negotiated_price
        if old.new_price is not None:
            item.new_price = old.new_price
        return item

    def _save_sample(self, item, manual):
        tx = item.platform + '|' + item.transaction_id
        previous = self.conn.execute('SELECT * FROM samples WHERE transaction_key=?', (tx,)).fetchone()
        if previous and (previous['listing_key'] != item.key or
                         (not manual and previous['group_key'] != group_index(item.group))):
            raise ValueError('重复交易标识对应不同商品，请人工核验')
        if manual:
            self.conn.execute('DELETE FROM sample_revocations WHERE transaction_key=?', (tx,))
        elif self.conn.execute('SELECT 1 FROM sample_revocations WHERE transaction_key=?', (tx,)).fetchone():
            raise ValueError('此交易核验已撤销，必须人工重新核验')
        self.conn.execute('''INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(transaction_key) DO UPDATE SET
            group_key=excluded.group_key, amount=excluded.amount, sold_at=excluded.sold_at,
            evidence=excluded.evidence, verifier=excluded.verifier, holding_days=excluded.holding_days,
            source_trust=excluded.source_trust''',
            (tx, item.key, group_index(item.group), item.sold_price, item.sold_at, item.evidence,
             item.verifier, item.holding_days, item.source_trust))

    def upsert(self, item, commit=True, *, mode='observation', actor='', reason=''):
        if commit:
            with self.transaction():
                return self.upsert(item, commit=False, mode=mode, actor=actor, reason=reason)
        if mode not in ('observation', 'manual'):
            raise ValueError('写入模式必须为观察刷新或人工编辑')
        manual = mode == 'manual'
        if manual and (not actor.strip() or not reason.strip()):
            raise ValueError('人工编辑需记录操作者和原因')
        item = replace(item)
        item.validate()
        if item.is_demo != self.demo:
            raise ValueError('数据集隔离：真实库拒绝模拟数据，演示库只接受 is_demo=true')
        if not self.conn.in_transaction:
            self.conn.execute('BEGIN IMMEDIATE')
        old = self.get_listing(item.key)
        if not manual and item.external_id and self.identity_conflict(item):
            raise ValueError('同一平台商品或主题 ID 对应多条旧记录，请先人工核对，未自动合并')
        if old and old.key != item.key:
            # Matched a URL-keyed v2.0.2 record. Never re-key the original.
            item.external_id, item.url = old.external_id, old.url
        if old and old.project_price is not None and (
                old.project_price,old.project_unit,old.asking_price) != (
                item.project_price,item.project_unit,item.asking_price):
            raise ValueError('同一项目的挂牌、公示金额或单位发生冲突，已保留原证据，请核对来源')
        if old and not manual:
            if not prefer_observation(item, old):
                return 'unchanged'
            item = self._merge_observation(item, old)
        elif old:
            item.review_state = old.review_state
            if ((old.sold_price is not None and item.sold_price is None)
                    or (old.evidence_verified and not item.evidence_verified)
                    or (old.evidence.strip() and not item.evidence.strip())):
                raise ValueError('撤销成交核验请使用独立的“撤销核验”操作，普通编辑不会删除证据')
            if old.item_checked and not item.item_checked:
                raise ValueError('撤销实物核验请使用独立的“撤销核验”操作')
            if item.item_checked:
                self.conn.execute('DELETE FROM item_check_revocations WHERE listing_key=?', (item.key,))
            item.local_image_proofs = old.local_image_proofs
        item.imported_at = old.imported_at if manual and old and old.imported_at else now()
        item.validate()
        self.conn.execute('''INSERT INTO listings VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
             group_key=excluded.group_key,platform=excluded.platform,price=excluded.price,
             collected_at=excluded.collected_at,payload=excluded.payload''',
            (item.key, group_index(item.group), item.platform, item.asking_price, item.collected_at,
             json.dumps(item.payload(), ensure_ascii=False)))
        if not old:
            self._alias_legacy(item)
        changed = not old or old.asking_price != item.asking_price
        if changed or (not observation_time(old) and observation_time(item)) or old.price_kind != item.price_kind:
            self.conn.execute('INSERT INTO price_history(listing_key,amount,observed_at,kind) VALUES(?,?,?,?)',
                              (item.key, item.asking_price, observation_time(item), item.price_kind))
        if changed:
            text = item.title + ' · ' + ('新导入' if not old else
                f'挂牌变动 {old.asking_price/100:.2f} → {item.asking_price/100:.2f}')
            self.add_notification('新商品' if not old else '价格变化', text, item.key, False)

        # An ordinary reimport cannot even issue UPDATE against verified samples.
        if item.sold_price is not None and (not old or manual):
            self._save_sample(item, manual)
        if manual or (not old and (item.sold_price is not None or item.item_checked or item.evidence)):
            event = self._event(item.key, '人工保存' if manual else '接纳明确核验声明',
                                actor or item.verifier or '本地导入',
                                reason or '用户明确提供的核验声明，程序未认证凭证真伪', old, item)
            if old and old.sold_price is not None and old.transaction_id != item.transaction_id:
                self.conn.execute('INSERT OR REPLACE INTO sample_revocations VALUES(?,?,?,?,?)',
                                  (old.platform+'|'+old.transaction_id, now(), actor,
                                   '人工更正交易标识，旧凭证退出统计。'+reason, event))
        elif old and replace(old, imported_at='') != replace(item, imported_at=''):
            self._event(item.key, '普通观察刷新', actor or '本地导入',
                        '仅更新观察资料，旧观察及核验凭证保留于变更前快照', old, item)
        return 'new' if not old else ('changed' if changed else 'unchanged')

    def revoke_verification(self, key, *, actor, reason, confirmed=False, sale=True, item_check=False):
        if confirmed is not True or not actor.strip() or not reason.strip() or not (sale or item_check):
            raise ValueError('撤销需单独确认、操作者、原因及撤销范围')
        with self.transaction():
            key = self._stored_key(key)
            old = self.get_listing(key)
            if not old:
                raise ValueError('商品不存在')
            if sale and not (old.sold_price is not None or old.evidence or old.evidence_verified):
                raise ValueError('当前商品没有可撤销的成交凭证，请检查撤销范围')
            if item_check and not old.item_checked:
                raise ValueError('当前商品尚未核验实物，请检查撤销范围')
            updated = replace(old)
            if sale:
                blank = Listing('', '', '', 1)
                for name in SALE_FIELDS:
                    setattr(updated, name, getattr(blank, name))
            if item_check:
                updated.item_checked = False
            event = self._event(key, '显式撤销核验', actor, reason, old, updated)
            if sale and old.transaction_id and old.sold_price is not None:
                self.conn.execute('INSERT OR REPLACE INTO sample_revocations VALUES(?,?,?,?,?)',
                                  (old.platform+'|'+old.transaction_id, now(), actor, reason, event))
            if item_check:
                self.conn.execute('INSERT OR REPLACE INTO item_check_revocations VALUES(?,?,?,?,?)',
                                  (key, now(), actor, reason, event))
            self.conn.execute('UPDATE listings SET payload=? WHERE key=?',
                              (json.dumps(updated.payload(), ensure_ascii=False), key))
        return event


    def listings(self):
        return [listing_payload(r[0]) for r in self.conn.execute('SELECT payload FROM listings ORDER BY collected_at DESC')]

    def get_listing(self, key):
        key = self._stored_key(key)
        r = self.conn.execute('SELECT payload FROM listings WHERE key=?',(key,)).fetchone()
        return listing_payload(r[0]) if r else None

    def review(self, key, status):
        with self.transaction():
            key = self._stored_key(key)
            item = self.get_listing(key)
            if not item or item.review_state == status:
                return
            updated = replace(item, review_state=status)
            self._event(key, '人工处理状态', '本机用户', status, item, updated)
            self.conn.execute('UPDATE listings SET payload=? WHERE key=?',
                              (json.dumps(updated.payload(), ensure_ascii=False), key))

    def active_sample_count(self):
        return self.conn.execute('SELECT count(*)' + ACTIVE_SAMPLE_SQL).fetchone()[0]

    def samples(self, group):
        if not group:
            return []
        from .engine import reference_eligible
        records = []
        sql = 'SELECT s.*,l.payload' + ACTIVE_SAMPLE_SQL + ' AND s.group_key=? ORDER BY s.sold_at DESC'
        # The schema-3 index strips punctuation. Recheck the full listing
        # before disclosing any reference, even for a pre-upgrade database.
        for row in self.conn.execute(sql, (group_index(group),)):
            sample = dict(row)
            listing = Listing(**json.loads(sample.pop('payload')))
            if listing.group != group or self.identity_conflict(listing):
                continue
            sample['group_key'] = group
            sample['reference_eligible'] = reference_eligible(listing)
            records.append(sample)
        return records

    def history(self, key):
        key = self._stored_key(key)
        return [dict(r) for r in self.conn.execute('SELECT * FROM price_history WHERE listing_key=? ORDER BY id',(key,))]

    def tasks(self):
        return [json.loads(r[0]) for r in self.conn.execute('SELECT payload FROM tasks')]

    def save_task(self, data):
        data = dict(data)
        data['id'] = data.get('id') or uuid.uuid4().hex
        with self.conn:
            self.conn.execute('INSERT OR REPLACE INTO tasks VALUES(?,?)',(data['id'],json.dumps(data,ensure_ascii=False)))
        return data['id']

    def delete_task(self, key):
        with self.conn:
            self.conn.execute('DELETE FROM tasks WHERE id=?',(key,))

    def notifications(self, limit=500):
        return [dict(r) for r in self.conn.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT ?',(limit,))]

    def acknowledge(self):
        with self.conn:
            self.conn.execute('UPDATE notifications SET read=1')

    def backup(self, destination):
        destination = Path(destination)
        if destination.resolve() == self.path.resolve():
            raise ValueError('备份位置不能是当前数据库')
        dest = sqlite3.connect(destination)
        try:
            self.conn.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('备份完整性检查失败')
        finally:
            dest.close()
        return destination

    def restore(self, source):
        source = Path(source)
        if not source.is_file() or source.resolve() == self.path.resolve():
            raise ValueError('请选择另一个有效数据库文件')
        candidate = sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
        try:
            if candidate.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('备份文件损坏')
            kind = candidate.execute("SELECT value FROM meta WHERE key='dataset_kind'").fetchone()
            if not kind or json.loads(kind[0]) != ('demo' if self.demo else 'real'):
                raise ValueError('备份数据集类型不匹配')
            if candidate.execute('PRAGMA user_version').fetchone()[0] not in (1,2,3):
                raise ValueError('备份版本不支持')
            before = self.path.with_name(self.path.stem+'.before-restore-'+uuid.uuid4().hex[:6]+'.sqlite3')
            self.backup(before)
            candidate.backup(self.conn)
            self.conn.executescript(SCHEMA)
            self._reload_aliases()
        finally:
            candidate.close()

    def clear(self):
        backup = self.path.with_name(self.path.stem+'.before-delete-'+uuid.uuid4().hex[:6]+'.sqlite3')
        self.backup(backup)
        with self.conn:
            for table in ('item_check_revocations','sample_revocations','samples','price_history','evidence_events','listings','tasks','notifications','trades','cash_events','image_checks'):
                self.conn.execute('DELETE FROM '+table)
            self.conn.execute("DELETE FROM meta WHERE key!='dataset_kind'")
        self._reload_aliases()
        return backup

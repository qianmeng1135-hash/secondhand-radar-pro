"""Distribution-specific checks in addition to the v2.0.5 test inventory."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from radar.build_smoke import load_corpus, verify_public_projects
from radar.smoke_fixtures import corpus, LABEL
from tools.check_tests import check
from tools.prepare_windows import fetch, prepare


class OfflineCorpus(unittest.TestCase):
    def test_quotations_labelled_no_sale_evidence_and_no_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network disabled")), corpus() as root:
            old, feed, details = load_corpus(root)
            rows = old + feed + details
            self.assertEqual(len({r.url for r in rows}), 73)
            self.assertTrue(all(r.title.startswith(LABEL) for r in rows))
            self.assertTrue(all(not r.evidence_verified and r.sold_price is None for r in rows))
            lots = json.loads((root / "lots/projects.json").read_text(encoding="utf-8"))
            self.assertTrue(lots["synthetic_only"])
            self.assertTrue(all(r["title"].startswith(LABEL) for r in lots["listings"]))
            self.assertEqual(verify_public_projects(root)["profit_outputs"], 0)
        self.assertFalse(root.exists())

    def test_corrupted_capture_stops_before_replay(self):
        with corpus() as root:
            page = root / "offers/A_G304.html"
            page.write_bytes(page.read_bytes() + b" ")
            with self.assertRaisesRegex(RuntimeError, "摘要"):
                load_corpus(root)

    def test_independent_inputs_cleaned_after_failure(self):
        with self.assertRaisesRegex(ValueError, "abort"):
            with corpus() as left, corpus() as right:
                self.assertNotEqual(left, right)
                self.assertEqual((left / "topics/sources.json").read_bytes(),
                                 (right / "topics/sources.json").read_bytes())
                raise ValueError("abort")
        self.assertFalse(left.exists() or right.exists())


class DependencyVerification(unittest.TestCase):
    name = "sample-1.0-py3-none-any.whl"
    data = b"synthetic wheel bytes"
    digest = sha256(data).hexdigest()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.target = self.folder / self.name
        self.lock = self.folder / "SHA256SUMS.json"
        self.lock.write_text(json.dumps({self.name: self.digest}), encoding="utf-8")

    def record(self, **changes):
        fields = dict(filename=self.name, digests={"sha256": self.digest}, size=len(self.data),
                      url="https://files.pythonhosted.org/packages/test/" + self.name)
        fields.update(changes)
        return json.dumps({"urls": [fields]}).encode()

    def test_no_network_by_default_and_second_run_uses_verified_cache(self):
        reader = Mock(return_value=self.data)
        with self.assertRaisesRegex(ValueError, "missing"):
            prepare(self.folder, False, reader)
        reader.assert_not_called()
        self.assertEqual(prepare(self.folder, True, reader), 1)
        self.assertEqual(prepare(self.folder, True, reader), 1)
        reader.assert_called_once_with(self.name, self.digest)
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_tampered_local_file_is_never_overwritten(self):
        self.target.write_bytes(b"unexpected")
        reader = Mock()
        with self.assertRaisesRegex(ValueError, "not overwritten"):
            prepare(self.folder, True, reader)
        reader.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"unexpected")

    def test_invalid_download_is_not_cached(self):
        with self.assertRaisesRegex(ValueError, "staged"):
            prepare(self.folder, True, Mock(return_value=b"bad bytes"))
        self.assertEqual(list(self.folder.iterdir()), [self.lock])

    def test_manifest_must_not_write_outside_wheel_directory(self):
        self.lock.write_text(json.dumps({"../" + self.name: self.digest}), encoding="utf-8")
        read = Mock()
        with self.assertRaisesRegex(ValueError, "name"):
            prepare(self.folder, True, read)
        read.assert_not_called()

    def test_reject_other_host_untrusted_hash_yanked_or_excessive_size(self):
        for change in ({"url": "https://files.pythonhosted.org.example.invalid/packages/" + self.name},
                       {"digests": {"sha256": "0"*64}}, {"size": 2**32}, {"yanked": True}):
            read = Mock(return_value=self.record(**change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                fetch(self.name, self.digest, read)
            self.assertEqual(read.call_count, 1)

    def test_metadata_match_does_not_replace_verification_of_download(self):
        read = Mock(side_effect=[self.record(), b"!" * len(self.data)])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            fetch(self.name, self.digest, read)
        self.assertEqual(read.call_count, 2)


class RegressionGate(unittest.TestCase):
    def setUp(self):
        self.index = json.loads(Path(__file__).with_name("retained_ids.json").read_text(encoding="utf-8"))
        rows = [{"test": name, "status": "passed"} for group in self.index.values() for name in group]
        self.report = dict(fixture_scope="synthetic_only", tests=len(rows), records=rows,
                           counts=dict(passed=len(rows), failed=0, error=0, skipped=0))

    def test_gate_rejects_missing_baseline_id_even_with_same_count(self):
        self.assertEqual(check(self.report, self.index), (396, 396))
        self.report["records"][0]["test"] = "unrelated.case"
        with self.assertRaisesRegex(ValueError, "missing"):
            check(self.report, self.index)

    def test_gate_detects_skip_despite_incorrect_success_summary(self):
        self.report["records"][3]["status"] = "skipped"
        with self.assertRaisesRegex(ValueError, "every test"):
            check(self.report, self.index)


class ResourcePackaging(unittest.TestCase):
    def test_builder_includes_only_named_files_and_no_imported_data(self):
        from build_windows import ROOT, RESOURCES, build_arguments
        args = build_arguments("python.exe")
        inputs = [args[i+1].split(";")[0] for i, arg in enumerate(args) if arg == "--add-data"]
        self.assertCountEqual(inputs, RESOURCES)
        self.assertTrue(all((ROOT / filename).is_file() for filename in inputs))
        self.assertEqual([p for p in inputs if p.startswith("examples/")], ["examples/import_template.csv"])
        self.assertFalse(any(p.endswith((".html", ".htm", ".db", ".sqlite3", ".png")) for p in inputs))

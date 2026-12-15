"""Synthetic data only. Do not construct a production registry."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from ares_r import berth_versions as berth
from ares_r import d2_offsets as d2


class Versions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.values = {k: [i * .01, 0, 0, 0, 0, 0] for i, k in enumerate(berth.BERTH_IDS)}

    def test_require_complete_berths(self):
        partial = self.values.copy()
        partial.pop(berth.BERTH_IDS[0])
        with self.assertRaises(ValueError):
            berth.offsets(partial)

    def test_berth_tampering(self):
        reference = berth.reference(self.root, {"anchor_semantics": "fixture"})
        model = berth.geometry(reference, self.values)
        row = berth.save_file(self.root, model, "example", 1, None)
        self.assertEqual(berth.read_file(self.root, row['id'])['offsets'], self.values)
        file = self.root / (row['id'] + '.json')
        doc = json.loads(file.read_text())
        doc['offsets'][berth.BERTH_IDS[0]][0] += .005
        file.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            berth.read_file(self.root, row['id'])

    def test_d2_independent_references_and_stale_select(self):
        registry = SimpleNamespace(path=self.root / "example.json")
        f, p = [d2.D2Offsets(registry, op) for op in ('fetch', 'place')]
        self.assertEqual((f.ref['epic_id'], p.ref['epic_id']), (11, 2))
        body = dict(expected_revision=0, reference=f.ref, offset_frame='DETECTION',
                    name='example', offset_m_rad=[0] * 6)
        with self.assertRaises(ValueError):
            p.update('d2_save', body)
        key = f.update('d2_save', body)['version']
        self.assertIsNone(f.catalog()['selected'])
        change = dict(body, version=key, confirmation='SELECT ' + key)
        self.assertFalse(f.update('d2_select', change)['execution_bound'])
        self.assertEqual(f.catalog()['selected'], key)
        self.assertIsNone(p.catalog()['selected'])
        with self.assertRaises(ValueError):
            f.update('d2_select', change)

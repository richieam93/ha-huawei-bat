import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile
import gzip
import struct
import io
import json
import sqlite3
import time

p = Path(__file__).resolve().parents[1] / 'custom_components/huawei_bat/history.py'
spec = importlib.util.spec_from_file_location('history', p)
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

class TestHistory(unittest.TestCase):
    def sample_zip(self, ambiguous=False, invalid=False):
        data = io.BytesIO(); epoch = int(time.time()); row = bytearray(132)
        struct.pack_into('<III', row, 0, 0x12345678, 1, epoch)
        struct.pack_into('<16H', row, 40, *([3340]*15+[3333 if not invalid else 100]))
        with zipfile.ZipFile(data, 'w') as z:
            txt = 'Esn=DEMO123 Id=0x12345678'
            if ambiguous: txt += '\nEsn=DEMO456 Id=0x12345678'
            z.writestr('run_log.gz', gzip.compress(txt.encode()))
            z.writestr('bms_alarm_log.gz', gzip.compress(b'V200'+struct.pack('<II',1,0)+row))
        return data.getvalue()
    def test_decode(self):
        rows=h.decode_zip(self.sample_zip()); self.assertEqual(len(rows),1); self.assertEqual(rows[0][0],'DEMO123'); self.assertEqual(rows[0][2][-1],3333)
        self.assertEqual(h.decode_zip(self.sample_zip(ambiguous=True)),[])
        self.assertEqual(h.decode_zip(self.sample_zip(invalid=True)),[])
    def test_import(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'huawei_bat_import';p.mkdir();(p/'sample.zip').write_bytes(self.sample_zip())
            n,data=h.import_file(d,'sample.zip');self.assertEqual(n,1);self.assertEqual(data['DEMO123']['cells_mv'][-1],3333);self.assertEqual(data['DEMO123']['daily_30d'][0]['max_delta_mv'],7)
            self.assertEqual(h.import_file(d,'sample.zip')[0],0)
            with self.assertRaises(ValueError): h.import_file(d,'../sample.zip')
    def test_old_db(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'huawei_bat_import';p.mkdir();db=p/'test.sqlite3'
            with sqlite3.connect(db) as c:
                c.execute('CREATE TABLE samples (sn TEXT,epoch INT,values_json TEXT)');c.execute('INSERT INTO samples VALUES (?,?,?)',('DEMO123',int(time.time()),json.dumps([3340]*16)))
            self.assertEqual(h.import_file(d,'test.sqlite3')[0],1)
    def test_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'huawei_bat_history.sqlite3';epoch=int(time.time())
            with h.connect(p) as c:
                c.executemany('INSERT INTO samples VALUES (?,?,?)',[('DEMO123',epoch,json.dumps([3340]*16)),('DEMO123',epoch,json.dumps([3330]*16))])
            result=h.load_history(d)['DEMO123'];self.assertTrue(result['conflict']);self.assertIsNone(result['cells_mv'])

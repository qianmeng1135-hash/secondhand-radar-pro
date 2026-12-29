import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from radar.images import inspect_image,duplicates


@unittest.skipUnless(importlib.util.find_spec('PIL'),'可选Pillow未安装，跳过图像解码测试')
class ImageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'模拟图片.png'
        from PIL import Image,ImageDraw
        im=Image.new('RGB',(640,300),'white');d=ImageDraw.Draw(im);d.text((20,30),'MODEL G304',fill='black',stroke_width=1)
        d.rectangle((400,20,600,280),fill='grey');im.save(self.path)
    def tearDown(self):self.temp.cleanup()
    def test_hash_and_dimensions(self):
        r=inspect_image(self.path);self.assertEqual(len(r['sha256']),64);self.assertEqual(len(r['dhash']),16);self.assertEqual(r['dimensions'],(640,300));self.assertEqual(r['confidence'],'低')
    def test_duplicate_file(self):
        r=inspect_image(self.path);self.assertEqual(duplicates(r,[r])[0]['type'],'完全相同文件')
    def test_similar_image_not_authenticity(self):
        r=inspect_image(self.path);other=dict(r,sha256='different',path='other')
        self.assertIn('不证明',duplicates(r,[other])[0]['type'])
    def test_missing_ocr_reported(self):
        with patch('shutil.which',return_value=None):r=inspect_image(self.path,ocr=True)
        self.assertTrue(any('未安装Tesseract' in f for f in r['flags']))
    def test_mock_ocr_model_conflict(self):
        fake=subprocess.CompletedProcess([],0,stdout='G304',stderr='')
        with patch('shutil.which',return_value='/fake/tesseract'),patch('subprocess.run',return_value=fake):r=inspect_image(self.path,'VXE R1',True)
        self.assertEqual(r['models'],['G304']);self.assertTrue(any('可能不同' in f for f in r['flags']))
    def test_image_invalid_rejected(self):
        self.path.write_bytes(b'not an image')
        with self.assertRaises(Exception):inspect_image(self.path)
    def test_real_local_tesseract_if_available(self):
        import shutil
        if not shutil.which('tesseract'):self.skipTest('本机未安装Tesseract，未测试真实OCR')
        r=inspect_image(self.path,'G304',True)
        self.assertIsInstance(r['ocr'],str);self.assertIn('不具备真伪',r['limitation'])

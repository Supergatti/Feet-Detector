import unittest
import sqlite3
import sys
import types
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PIL import Image
import app


class GalleryTest(unittest.TestCase):
    def test_gallery_during_accelerator_import(self):
        partial_module=types.ModuleType('accelerator')
        with patch.dict(sys.modules,accelerator=partial_module):
            response=app.app.test_client().get('/api/list')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['engine']['providers'],{})
        self.assertEqual(response.json['engine']['fallback'],[])

    def test_files_and_ratings(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root/'cache'
            cache.mkdir()
            library = root/'library'
            library.mkdir()
            with app.db() as source:
                schema = source.execute("SELECT sql FROM sqlite_master WHERE name='images'").fetchone()[0]
            with patch.multiple(app,ROOT=library,DB=root/'test.db',CACHE=cache):
                with app.db() as conn:
                    conn.execute(schema)
                for file in ('a.JPG','a.NEF','b.png','c.jpeg','d.MOV','e.raw'):
                    Image.new('RGB',(64,96),'green').save(library/file,format='PNG' if file.endswith('.png') else 'JPEG')
                selected = sorted(app.files())
                self.assertEqual([p.name for p in selected],['a.JPG','b.png','c.jpeg'])
                for file in selected: app.index(file)
                client = app.app.test_client()
                def items(): return client.get('/api/list').json['items']
                self.assertEqual([i['dup'] for i in items()],[True,False,True])
                self.assertEqual(client.post('/api/rate/1',json={'rating':6}).status_code,400)
                self.assertEqual(client.post('/api/rate/1',json={'fav':1,'rating':4}).status_code,200)
                self.assertEqual(items()[0]['rating'],4)
                self.assertEqual(client.post('/api/rate/1',json={'fav':0},headers={'Origin':'http://invalid'}).status_code,403)
                self.assertEqual(items()[0]['fav'],1)
                with app.db() as c:
                    c.execute('UPDATE images SET version=?,analysis=?',(app.VERSION,'{"pixels":0}'))
                self.assertIsNone(app.index(selected[0]))
                Image.new('RGB',(64,128),'green').save(selected[0])
                self.assertTrue(app.index(selected[0]))
                self.assertEqual(items()[0]['rating'],4)
                self.assertEqual(items()[0]['h'],128)
                self.assertEqual(items()[0]['status'],'待分析')

    def test_switch_folder(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            first,second = root/'测试 1',root/'测试 2'
            for folder in (first,second):
                folder.mkdir()
                Image.new('RGB',(25,40),'red').save(folder/'example.png')
                (folder/'skip.NEF').touch()
            with app.db() as source:
                schemas = source.execute("SELECT sql FROM sqlite_master WHERE name IN ('images','settings')").fetchall()
            with patch.multiple(app,ROOT=first,DB=root/'library.db',CACHE=root/'cache',
                                state=app.state.copy(),importing=app.importing.copy(),worker=None,import_worker=None), patch.object(app,'choose_directory') as dialog:
                app.CACHE.mkdir()
                with app.db() as conn:
                    for schema in schemas: conn.execute(schema[0])
                for folder in (first,second): app.index(folder/'example.png')
                with app.db() as conn:
                    conn.execute('UPDATE images SET version=?,analysis=?',(app.VERSION,'{"feet":[],"pixels":0,"status":"ok"}'))
                client=app.app.test_client()
                def change(path):
                    dialog.return_value=str(path)
                    result=client.post('/api/choose-folder',json={})
                    if app.import_worker: app.import_worker.join(5)
                    return result
                self.assertEqual(change('').json,{'cancelled':True})
                self.assertEqual(change(root/'missing').status_code,400)
                self.assertEqual(app.ROOT,first)
                self.assertEqual(client.post('/api/rate/1',json={'fav':1,'rating':5}).status_code,200)
                for target in (second,first):
                    self.assertEqual(change(target).json['root'],str(target))
                    self.assertEqual(app.state['errors'],[])
                    items=client.get('/api/list').json['items']
                    self.assertEqual([i['path'] for i in items],[str(target/'example.png')])
                    with app.db() as conn:
                        self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='library'").fetchone()[0],str(target))
                self.assertEqual((items[0]['fav'],items[0]['rating'],items[0]['status']),(1,5,'ok'))

    def test_instant_catalog_and_lazy_thumb(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            library = root/'multi_lib'
            (library/'set_b').mkdir(parents=True)
            (library/'set_a').mkdir(parents=True)
            Image.new('RGB',(120,80),'blue').save(library/'set_b'/'001.jpg',format='JPEG')
            Image.new('RGB',(90,150),'orange').save(library/'set_a'/'002.png',format='PNG')
            with app.db() as source:
                schemas = source.execute("SELECT sql FROM sqlite_master WHERE name IN ('images','settings')").fetchall()
            with patch.multiple(app,ROOT=library,DB=root/'lazy.db',CACHE=root/'cache',
                                state=app.state.copy(),importing=app.importing.copy(),worker=None,import_worker=None), patch.object(app,'choose_directory',return_value=str(library)):
                app.CACHE.mkdir()
                with app.db() as conn:
                    for schema in schemas: conn.execute(schema[0])
                client = app.app.test_client()
                resp = client.post('/api/choose-folder',json={})
                self.assertEqual(resp.status_code,200)
                self.assertFalse(app.importing['running'])
                items = client.get('/api/list').json['items']
                self.assertEqual(len(items),2)
                # No thumbnails decoded during instant filename catalog
                self.assertEqual(list(app.CACHE.glob('*.jpg')),[])
                self.assertEqual([(i['w'],i['h']) for i in items],[(0,0),(0,0)])
                # Requesting /asset/<id>/thumb lazily decodes thumbnail and updates dimensions
                first_id = items[0]['id']
                with client.get(f'/asset/{first_id}/thumb') as thumb_resp:
                    self.assertEqual(thumb_resp.status_code,200)
                self.assertEqual(len(list(app.CACHE.glob('*.jpg'))),1)
                refreshed = [i for i in client.get('/api/list').json['items'] if i['id']==first_id][0]
                self.assertEqual((refreshed['w'],refreshed['h']),(90,150))

    def test_current_library(self):
        client = app.app.test_client()
        result = client.get('/api/list').json['items']
        self.assertEqual(len(result),len(list(app.files())))
        for item in result:
            for kind in ['thumb','original']+(['mask'] if item.get('pixels') else []):
                with client.get(f"/asset/{item['id']}/{kind}") as response:
                    self.assertEqual(response.status_code,200)
            if item.get('pixels'):
                with Image.open(app.CACHE/(item['token']+'.png')) as mask:
                    self.assertEqual(mask.size,(item['w'],item['h']))
                    self.assertEqual(sum(mask.histogram()[1:]),item['pixels'])
                    self.assertAlmostEqual(item['percent'],100*item['pixels']/(mask.width*mask.height),places=4)

if __name__=='__main__':
    unittest.main()


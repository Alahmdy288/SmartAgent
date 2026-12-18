import http.client
import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlencode
from web_ui import AgentSession, start_server
from workspace_files import (files_list, import_upload, download_path, extract_zip, zip_export, filename_safe)


def archive(entries):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for path, content in entries.items():z.writestr(path,content)
    return buf.getvalue()

class FileSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.root.mkdir(exist_ok=True)

    def test_upload_flat_file_and_download(self):
        result=import_upload(self.root,io.BytesIO('مرحبا'.encode()),len('مرحبا'.encode()),'ملف.txt')
        self.assertEqual(download_path(self.root,result['file_path']).read_text(),'مرحبا')
        self.assertEqual(len(files_list(self.root)['items']),2)

    def test_zip_projects_keep_existing(self):
        payload=archive({'src/main.py':'print(123)','README.md':'مرحباً'})
        one=import_upload(self.root,io.BytesIO(payload),len(payload),'برنامج.zip',True)
        two=import_upload(self.root,io.BytesIO(payload),len(payload),'برنامج.zip',True)
        self.assertNotEqual(one['project_path'],two['project_path'])
        self.assertTrue((self.root/one['project_path']/'src'/'main.py').is_file())
        self.assertTrue((self.root/two['project_path']/'README.md').is_file())

    def test_zip_slip_rejected(self):
        payload=archive({'../outside.txt':'bad'})
        with self.assertRaises(ValueError):import_upload(self.root,io.BytesIO(payload),len(payload),'bad.zip',True)
        self.assertFalse((self.root.parent/'outside.txt').exists())

    def test_zip_absolute_and_drive_rejected(self):
        for name in ['/tmp/evil.txt','C:/evil.txt']:
            path=self.root/'sample.zip';path.write_bytes(archive({name:'bad'}))
            with self.assertRaises(ValueError):extract_zip(self.root,path)

    def test_export_folder_skips_secrets_and_venv(self):
        (self.root/'main.py').write_text('print(42)')
        (self.root/'.env').write_text('secret')
        (self.root/'.venv').mkdir();(self.root/'.venv'/'private').write_text('a')
        blob,_,length=zip_export(self.root)
        with blob:
            self.assertGreater(length,0)
            with zipfile.ZipFile(blob) as z:
                self.assertEqual(z.namelist(),['main.py'])

    def test_export_path_escape_rejected(self):
        with self.assertRaises(ValueError): zip_export(self.root,'../')

    def test_symlink_outside_download_rejected(self):
        outside=self.root.parent/'external_sample.txt'
        outside.write_text('secret')
        try:
            (self.root/'linked.txt').symlink_to(outside)
        except (NotImplementedError,OSError):
            self.skipTest('symlinks unavailable on this platform')
        with self.assertRaises(ValueError):download_path(self.root,'linked.txt')
        outside.unlink()

class FilesHTTPTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.session=AgentSession(self.root/'config.json')
        self.server=start_server(self.session,0)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.port=self.server.server_address[1]
        self.chat=self.session.default_chat_id
        self.workspace=self.root/'workspace'
        self.session.set_workspace(self.chat,str(self.workspace))

    def request(self,method,path,data=None,token=True,ctype='application/json'):
        headers={'Content-Type':ctype}
        if token:headers['X-SmartAgent-Token']=self.session.token
        if method=='POST' and ctype=='application/json':data=json.dumps(data).encode()
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=10)
        conn.request(method,path,body=data,headers=headers)
        res=conn.getresponse();status=res.status;raw=res.read();conn.close()
        return status,raw

    def test_http_upload_list_download_zip(self):
        content=b'print("Hello")'
        args=urlencode({'chat_id':self.chat,'name':'main.py','extract':'0'})
        status,raw=self.request('POST','/api/files/upload?'+args,content,ctype='application/octet-stream')
        self.assertEqual(status,201,raw)
        saved=json.loads(raw)['file_path']
        status,raw=self.request('GET','/api/files?'+urlencode({'chat_id':self.chat}))
        self.assertEqual(status,200)
        self.assertTrue(any(x['path']==saved for x in json.loads(raw)['items']))
        status,raw=self.request('GET','/api/files/download?'+urlencode({'chat_id':self.chat,'path':saved}))
        self.assertEqual(status,200);self.assertEqual(raw,content)
        status,raw=self.request('GET','/api/files/export?'+urlencode({'chat_id':self.chat}))
        self.assertEqual(status,200)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:self.assertEqual(z.read('uploads/main.py'),content)

    def test_no_token_or_outside_path(self):
        status,_=self.request('GET','/api/files',token=False)
        self.assertEqual(status,403)
        status,_=self.request('POST','/api/files/upload?name=a.txt',b'hi',token=False,ctype='application/octet-stream')
        self.assertEqual(status,403)
        status,raw=self.request('GET','/api/files/download?'+urlencode({'chat_id':self.chat,'path':'../config.json'}))
        self.assertEqual(status,400)

    def test_zip_import_http(self):
        z=archive({'project/main.py':'print(1)'})
        status,raw=self.request('POST','/api/files/upload?'+urlencode({'chat_id':self.chat,'name':'project.zip','extract':'1'}),z,ctype='application/octet-stream')
        self.assertEqual(status,201,raw)
        result=json.loads(raw)
        self.assertTrue((self.workspace/result['project_path']/'project'/'main.py').exists())

if __name__=='__main__':unittest.main()

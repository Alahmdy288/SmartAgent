"""Unit and HTTP tests for optional Whisper setup in SmartAgent v0.8."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from voice_setup import WhisperSetup, model_is_cached
from web_ui import AgentSession, start_server


def cached_model(folder, model):
    out = Path(folder) / f'models--Systran--faster-whisper-{model}' / 'snapshots' / 'test'
    out.mkdir(parents=True, exist_ok=True)
    # Sparse model.bin is enough to verify the cache discovery in this test.
    with (out / 'model.bin').open('wb') as f:
        f.truncate(1_000_001)
    (out / 'config.json').write_text('{}', encoding='utf-8')


class WhisperSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_missing_and_cached_models_are_distinguished(self):
        self.assertFalse(model_is_cached(self.root, 'base'))
        cached_model(self.root, 'base')
        self.assertTrue(model_is_cached(self.root, 'base'))
        self.assertFalse(model_is_cached(self.root, 'small'))

    def test_install_explicit_only_and_ready_after_completion(self):
        flags={'package':False,'installs':0,'downloads':0}
        def install():
            flags['package']=True
            flags['installs']+=1
        def download(model, root):
            flags['downloads']+=1
            cached_model(root, model)
        setup=WhisperSetup(self.root, package_check=lambda:flags['package'],
                           install_package=install, download_model=download)
        self.assertFalse(setup.status()['installed'])
        self.assertEqual(flags['installs'], 0)
        setup.start('base')
        setup.thread.join(2)
        status=setup.status()
        self.assertFalse(status['busy'])
        self.assertTrue(status['installed'])
        self.assertTrue(status['models']['base'])
        self.assertEqual(flags['installs'],1)
        self.assertEqual(flags['downloads'],1)
        setup.start('base')
        setup.thread.join(2)
        self.assertEqual(flags['downloads'],1)

    def test_bad_model_rejected(self):
        setup=WhisperSetup(self.root, package_check=lambda:True)
        with self.assertRaises(ValueError): setup.start('../file')

    def test_downloading_failure_reported(self):
        def fail(*args):
            raise RuntimeError('mock network unavailable')
        setup=WhisperSetup(self.root, package_check=lambda:True, download_model=fail)
        setup.start('small')
        setup.thread.join(2)
        status=setup.status()
        self.assertEqual(status['stage'], 'failed')
        self.assertIn('network',status['message'])
        self.assertFalse(status['busy'])


class VoiceSetupHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.session=AgentSession(self.root/'config.json')
        self.download_called=[]
        def download(model, root):
            self.download_called.append(model)
            cached_model(root, model)
        self.session.voice_setup=WhisperSetup(self.root/'voice_models',
                package_check=lambda:True, download_model=download)
        self.server=start_server(self.session,0)
        self.port=self.server.server_address[1]
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, token=True, origin=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        headers={'Content-Type':'application/json'}
        if token: headers['X-SmartAgent-Token']=self.session.token
        if origin: headers['Origin']=origin
        conn.request(method,path,body=json.dumps(body or {}).encode('utf-8') if method=='POST' else None,headers=headers)
        response=conn.getresponse()
        status=response.status
        data=json.loads(response.read())
        conn.close()
        return status,data

    def test_status_read_does_not_install(self):
        status,data=self.request('GET','/api/voice/status')
        self.assertEqual(status,200)
        self.assertFalse(data['busy'])
        self.assertEqual(self.download_called,[])

    def test_download_requires_auth(self):
        status,data=self.request('POST','/api/voice/install',{'model':'base'},token=False)
        self.assertEqual(status,403)
        self.assertEqual(self.download_called,[])
        status,data=self.request('POST','/api/voice/install',{'model':'base'},origin='https://example.net')
        self.assertEqual(status,403)
        self.assertEqual(self.download_called,[])

    def test_auth_download_and_status(self):
        status,data=self.request('POST','/api/voice/install',{'model':'base'})
        self.assertEqual(status,202)
        self.assertTrue(data['accepted'])
        self.session.voice_setup.thread.join(2)
        status,data=self.request('GET','/api/voice/status')
        self.assertEqual(status,200)
        self.assertTrue(data['models']['base'])
        self.assertEqual(self.download_called,['base'])


if __name__=='__main__': unittest.main()

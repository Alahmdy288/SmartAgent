import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from web_ui import AgentSession, start_server, VERSION, ROOT

class FakeAgent:
    def __init__(self, workspace, model, endpoint, notify, approve, stop_event, max_steps):
        self.notify = notify
    def execute_task(self, prompt):
        self.notify('answer', 'تم الاستلام: ' + prompt)
        self.notify('done', 'اكتملت المهمة')

class ApprovalAgent:
    def __init__(self, workspace, model, endpoint, notify, approve, stop_event, max_steps):
        self.notify=notify
        self.approve=approve
    def execute_task(self, prompt):
        approved=self.approve('write_file','file.txt: hello')
        self.notify('answer', 'تمت الموافقة' if approved else 'تم الرفض')

class WebUiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.config=self.root/'config.json'
        self.session=AgentSession(self.config,agent_factory=FakeAgent)
        self.server=start_server(self.session, 0)
        self.addCleanup(self.server.server_close)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.port=self.server.server_address[1]

    def fetch(self, method, route, payload=None, token=True, extra_headers=None):
        headers=extra_headers or {}
        if method=='POST':
            headers.setdefault('Content-Type','application/json')
        if token: headers['X-SmartAgent-Token']=self.session.token
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        conn.request(method,route,body=json.dumps(payload or {}).encode('utf-8') if method=='POST' else None,headers=headers)
        resp=conn.getresponse()
        status=resp.status
        raw=resp.read()
        conn.close()
        return status,raw

    def test_html_rtl_and_side_fields(self):
        status,raw=self.fetch('GET','/')
        self.assertEqual(status,200)
        html=raw.decode('utf-8')
        self.assertIn('<html lang="ar" dir="rtl">',html)
        self.assertIn('<textarea id="message" dir="rtl"',html)
        self.assertIn(f'SmartAgent {VERSION}',html)
        self.assertIn('id="sidebar" dir="rtl"',html)
        status,raw=self.fetch('GET','/style.css')
        self.assertEqual(status,200)
        css=raw.decode('utf-8')
        self.assertIn('direction:rtl',css)
        self.assertIn('text-align:right !important',css)

    def test_config_and_send_and_receive(self):
        status,raw=self.fetch('GET','/api/state')
        self.assertEqual(status,200)
        state=json.loads(raw)
        self.assertEqual(state['version'],VERSION)
        self.assertEqual(state['config']['ollama_url'],'http://127.0.0.1:11434')
        payload={'message':'أنشئ برنامج حسابات','ollama_url':'http://127.0.0.1:11434','model':'qwen3.5:9b-q4_K_M',
                 'workspace':str(self.root/'workspace'),'max_steps':30}
        status,raw=self.fetch('POST','/api/start',payload)
        self.assertEqual(status,200,raw)
        self.assertTrue((self.root/'workspace').is_dir())
        self.assertTrue(self.config.exists())
        for _ in range(60):
            state=self.session.get_state()
            if not state['busy']:break
            time.sleep(0.01)
        self.assertFalse(state['busy'])
        events=state['events']
        self.assertTrue(any(x['type']=='user' and 'حسابات' in x['text'] for x in events))
        self.assertTrue(any(x['type']=='answer' and 'حسابات' in x['text'] for x in events))

    def test_bad_token_and_cross_origin_denied(self):
        status,_=self.fetch('POST','/api/stop',{},token=False)
        self.assertEqual(status,403)
        status,_=self.fetch('POST','/api/stop',{},extra_headers={'Origin':'https://other.example'})
        self.assertEqual(status,403)

    def test_invalid_config_preserves_text(self):
        payload={'message':'رسالة مهمة', 'workspace':str(self.root/'workspace'), 'ollama_url':'https://example.com','model':'x'}
        status,raw=self.fetch('POST','/api/start',payload)
        self.assertEqual(status,400)
        self.assertFalse(self.session.busy)
        self.assertFalse(any(e['type']=='user' for e in self.session.get_state()['events']))

    def test_approval_flow(self):
        self.session.agent_factory=ApprovalAgent
        payload={'message':'أنشئ ملف','workspace':str(self.root/'workspace'),'ollama_url':'http://127.0.0.1:11434','model':'m'}
        status,_=self.fetch('POST','/api/start',payload)
        self.assertEqual(status,200)
        approval = None
        for _ in range(100):
            approvals=[e for e in self.session.get_state()['events'] if e['type']=='approval']
            if approvals:
                approval=approvals[-1]
                break
            time.sleep(0.01)
        self.assertIsNotNone(approval)
        status,_=self.fetch('POST','/api/approve',{'approval_id':approval['approval_id'],'approved':False})
        self.assertEqual(status,200)
        for _ in range(100):
            if not self.session.get_state()['busy']:break
            time.sleep(0.01)
        self.assertTrue(any(e['type']=='answer' and 'تم الرفض' in e['text'] for e in self.session.get_state()['events']))

if __name__=='__main__':
    unittest.main()

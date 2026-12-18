import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from web_ui import AgentSession, start_server

class ChatHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.session=AgentSession(Path(self.temp.name)/'config.json')
        self.server=start_server(self.session,0)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.port=self.server.server_address[1]
    def api(self,method,path,payload=None,token=True):
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5)
        headers={'Content-Type':'application/json'}
        if token:headers['X-SmartAgent-Token']=self.session.token
        conn.request(method,path,body=json.dumps(payload or {}).encode() if method=='POST' else None,headers=headers)
        result=conn.getresponse();status=result.status;data=json.loads(result.read());conn.close()
        return status,data
    def test_create_rename_delete_api(self):
        a=self.session.default_chat_id
        status,chat=self.api('POST','/api/chats/create',{})
        self.assertEqual(status,200);self.assertNotEqual(chat['id'],a)
        status,data=self.api('POST','/api/chats/rename',{'chat_id':chat['id'],'title':'برنامج الديون'})
        self.assertEqual(status,200);self.assertEqual(data['title'],'برنامج الديون')
        status,data=self.api('GET','/api/state?chat_id='+chat['id'])
        self.assertEqual(status,200);self.assertEqual(data['chat']['title'],'برنامج الديون')
        self.assertEqual(len(data['chats']),2)
        status,deleted=self.api('POST','/api/chats/delete',{'chat_id':chat['id']})
        self.assertEqual(status,200);self.assertTrue(deleted['deleted'])
        status,_=self.api('GET','/api/state?chat_id='+chat['id'])
        self.assertEqual(status,404)
    def test_mutation_requires_token(self):
        status,_=self.api('POST','/api/chats/create',{},token=False)
        self.assertEqual(status,403)
        self.assertEqual(len(self.session.store.list_chats()),1)
    def test_rename_no_data_loss(self):
        a=self.session.default_chat_id
        self.session.add_event('user','تفاصيل مهمة',chat_id=a)
        self.api('POST','/api/chats/rename',{'chat_id':a,'title':'اسم محدّث'})
        _,state=self.api('GET','/api/state?chat_id='+a)
        self.assertTrue(any(x['text']=='تفاصيل مهمة' for x in state['events']))

if __name__=='__main__':unittest.main()

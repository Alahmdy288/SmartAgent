import json
import tempfile
import sqlite3
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import http.client

from chat_store import ChatStore
from web_ui import AgentSession,start_server
from instance_lock import InstanceLock,LockBusyError

class PausedAgent:
    entered=threading.Event()
    resume=threading.Event()
    def __init__(self,workspace,model,endpoint,notify,approve,stop_event,max_steps):
        self.notify=notify
    def execute_task(self,prompt):
        self.entered.set()
        self.resume.wait(3)
        self.notify('answer','done')
        self.last_outcome='completed'

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.session=AgentSession(self.root/'config.json',agent_factory=PausedAgent)
        self.cid=self.session.default_chat_id
        PausedAgent.entered.clear();PausedAgent.resume.clear()
        self.addCleanup(PausedAgent.resume.set)
    def payload(self,**extra):
        return {'chat_id':self.cid,'message':'test','workspace':str(self.root/'one'),
                'model':'local','ollama_url':'http://127.0.0.1:11434',**extra}
    def test_busy_workspace_and_revision(self):
        saved=self.session.set_workspace(self.cid,str(self.root/'one'))
        rev=saved['workspace_revision']
        self.session.start_task(self.payload(workspace_revision=rev))
        self.assertTrue(PausedAgent.entered.wait(2))
        with self.assertRaises(RuntimeError):
            self.session.set_workspace(self.cid,str(self.root/'two'),rev)
        self.assertEqual(self.session.workspace_for_chat(self.cid),self.root/'one')
        PausedAgent.resume.set(); self.session.worker.join(4)
        updated=self.session.set_workspace(self.cid,str(self.root/'two'),rev)
        self.assertGreater(updated['workspace_revision'],rev)
        with self.assertRaises(RuntimeError):
            self.session.start_task(self.payload(workspace_revision=rev))
        self.assertFalse(self.session.busy)
    def test_failure_before_worker_not_busy(self):
        with patch.object(self.session.store,'begin_task',side_effect=sqlite3.OperationalError('locked')):
            with self.assertRaises(sqlite3.OperationalError): self.session.start_task(self.payload())
        self.assertFalse(self.session.busy)
        self.assertFalse(any(e['type']=='user' for e in self.session.get_state()['events']))
    def test_thread_failure_releases_busy(self):
        with patch('web_ui.threading.Thread.start',side_effect=RuntimeError('failed')):
            with self.assertRaises(RuntimeError):self.session.start_task(self.payload())
        self.assertFalse(self.session.busy)
        self.assertIsNone(self.session.busy_task_id)
        self.assertEqual(self.session.store.previous_dialogue(self.cid),[])
    def test_config_failure_has_no_scope_effect(self):
        self.session.set_workspace(self.cid,str(self.root/'one'))
        with patch.object(self.session,'_save_config',side_effect=OSError('full')):
            with self.assertRaises(OSError):
                self.session.start_task(self.payload(workspace=str(self.root/'two')))
        self.assertEqual(self.session.workspace_for_chat(self.cid),self.root/'one')
    def test_home_workspace_rejected(self):
        with self.assertRaises(ValueError):self.session.start_task(self.payload(workspace=str(Path.home())))
    def test_long_checkpoint_and_incremental_events(self):
        p={'workspace':str(self.root),'reads':{'x'*230+str(i):[[1,10]] for i in range(400)}}
        self.session.store.save_checkpoint(self.cid,p)
        self.assertEqual(self.session.store.get_checkpoint(self.cid),p)
        db=self.session.store
        before=db.latest_id(self.cid)
        with db._db() as conn:
            for i in range(1205): db._insert_event(conn,self.cid,'status',str(i))
        first=self.session.get_state(after=before)
        self.assertEqual(first['events'][0]['text'],'0')
        self.assertTrue(first['has_more'])
        last=self.session.get_state(after=first['events'][-1]['id'])
        self.assertEqual([r['text'] for r in last['events']],list(map(str,range(1200,1205))))
        self.assertFalse(last['has_more'])
    def test_auth_and_no_token_in_state(self):
        server=start_server(self.session,0)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            port=server.server_address[1]
            for path in ('/api/state','/api/health','/api/voice/status'):
                with self.subTest(path=path):
                    c=http.client.HTTPConnection('127.0.0.1',port,timeout=3)
                    c.request('GET',path)
                    r=c.getresponse();r.read();self.assertEqual(r.status,403);c.close()
            c=http.client.HTTPConnection('127.0.0.1',port,timeout=3)
            c.request('GET','/api/state',headers={'X-SmartAgent-Token':self.session.token})
            r=c.getresponse();self.assertEqual(r.status,200)
            self.assertNotIn('token',json.loads(r.read()));c.close()
        finally:
            server.shutdown();server.server_close()
    def test_approval_hash_full_and_bound(self):
        class Approval:
            def __init__(self,workspace,model,endpoint,notify,approve,stop_event,max_steps):
                self.approve=approve
            def execute_task(self,prompt):
                self.approve('write_file','f'*20000)
                self.last_outcome='completed'
        self.session.agent_factory=Approval
        self.session.start_task(self.payload())
        for _ in range(100):
            s=self.session.get_state(chat_id=self.cid)
            if s['pending_approval_ids']: break
            time.sleep(.01)
        a=[e for e in s['events'] if e['type']=='approval'][-1]
        self.assertEqual(len(a['details']),20000)
        self.assertIn(self.cid,s['pending_approval_chat_ids'])
        with self.assertRaises(ValueError):
            self.session.answer_approval(a['approval_id'],True,self.cid,'wrong')
        self.session.answer_approval(a['approval_id'],False,self.cid,a['details_hash'])
        self.session.worker.join(3)
        self.assertFalse(self.session.busy)
    def test_process_lock(self):
        with InstanceLock(self.root/'app.lock'):
            with self.assertRaises(LockBusyError):
                with InstanceLock(self.root/'app.lock'): pass
        with InstanceLock(self.root/'app.lock'): pass

class MigrationTests(unittest.TestCase):
    def test_legacy_schema_migration_backup_and_history(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);path=root/'legacy.sqlite3'
            conn=sqlite3.connect(path)
            conn.executescript("""CREATE TABLE conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,
            created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
            INSERT INTO conversations VALUES ('one','Legacy','2020','2020');""")
            conn.close()
            db=ChatStore(path)
            self.assertEqual(db.get_chat('one')['title'],'Legacy')
            self.assertEqual(db.get_chat('one')['workspace_revision'],0)
            self.assertEqual(len(list(root.glob('*.bak'))),1)
            with db._db() as conn:
                self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],1)
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            db.begin_task('one',t,'partial','A')
            db.append('one','answer','not finished',{'task_id':'A'})
            db.end_task('one','A','partial','partial')
            db.begin_task('one',t,'completed','B')
            db.append('one','answer','interim',{'task_id':'B'})
            db.append('one','answer','final',{'task_id':'B'})
            db.end_task('one','B','completed','complete')
            self.assertEqual([i['content'] for i in db.previous_dialogue('one')],['completed','final'])
            db.begin_task('one',t,'interrupted','C')
            db.mark_interrupted()
            self.assertEqual(db.get_events('one')[-1]['outcome'],'interrupted')

if __name__=='__main__': unittest.main()

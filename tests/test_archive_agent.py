import json
import tempfile
import threading
import unittest
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

from agent_core import LocalAgent, select_tools, requires_archive
from agent_tools import AgentTools, DANGEROUS
from workspace_files import download_path, zip_export


class ArchiveToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = AgentTools(self.root, threading.Event())

    def test_archive_real_zip_and_second_archive_no_recursion(self):
        self.tools.write_file('src/main.py', 'print(44)')
        self.tools.write_file('README.md', 'اهلا')
        (self.root/'.env').write_text('SECRET=do_not_copy')
        first = self.tools.execute('create_archive', {'name':'حسابات.zip'})
        self.assertEqual(first['type'],'archive')
        self.assertEqual(first['files'],2)
        self.assertTrue(first['path'].startswith('exports/'))
        with zipfile.ZipFile(download_path(self.root, first['path'])) as f:
            self.assertEqual(set(f.namelist()), {'src/main.py', 'README.md'})
            self.assertNotIn('.env', f.namelist())
        again = self.tools.create_archive(name='حسابات.zip')
        self.assertNotEqual(first['path'], again['path'])
        with zipfile.ZipFile(self.root/again['path']) as f:
            self.assertEqual(set(f.namelist()), {'src/main.py','README.md'})

    def test_folder_archive_does_not_include_other_folders(self):
        self.tools.write_file('project/one.py','hello')
        self.tools.write_file('other/two.py','secret')
        out=self.tools.create_archive(path='project', name='export')
        with zipfile.ZipFile(self.root/out['path']) as f:
            self.assertEqual(f.namelist(),['one.py'])
            self.assertTrue(out['name'].endswith('.zip'))

    def test_archive_prevents_escape_or_empty(self):
        for path in ('../','C:/Windows', 'exports'):
            with self.assertRaises((ValueError,PermissionError)):
                self.tools.create_archive(path=path)
        with self.assertRaises(ValueError):
            self.tools.create_archive(path='.')

    def test_tool_present_and_requires_approval(self):
        names={t['function']['name'] for t in select_tools('اضغط المشروع ZIP للتنزيل')}
        self.assertIn('create_archive', names)
        self.assertIn('create_archive', DANGEROUS)
        for request in ('صدّر المشروع في ZIP', 'اضغط المشروع', 'جهز ملف مضغوط', 'اريد رابط تنزيل المشروع'):
            self.assertTrue(requires_archive(request),request)

    def test_agent_archive_event_and_success(self):
        self.tools.write_file('main.py','print(1)')
        events=[]
        agent=LocalAgent(self.root,'model','http://127.0.0.1:11434',
                         lambda k,v:events.append((k,v)),lambda n,d:True,threading.Event())
        replies=[{'content':'','tool_calls':[{'id':'arc1','type':'function','function':{
            'name':'create_archive','arguments':json.dumps({'path':'.','name':'مشروعي.zip'})}}]},
                 {'content':'تم إنشاء ZIP ويمكن تنزيله من المحادثة','tool_calls':[]}]
        with patch.object(agent, '_ask_model',side_effect=replies):
            agent.execute_task('اضغط المشروع zip')
        self.assertEqual(agent.last_outcome,'completed')
        artifacts=[json.loads(x) for kind,x in events if kind=='artifact']
        self.assertEqual(len(artifacts),1)
        self.assertTrue((self.root/artifacts[0]['path']).is_file())

    def test_no_false_success_without_archive(self):
        events=[]
        agent=LocalAgent(self.root,'model','http://127.0.0.1:11434',
                         lambda k,v:events.append((k,v)),lambda n,d:True,threading.Event())
        with patch.object(agent,'_ask_model',return_value={'content':'لا أستطيع إرسال ZIP','tool_calls':[]}):
            agent.execute_task('اضغط المشروع ZIP')
        self.assertEqual(agent.last_outcome,'failed')
        self.assertFalse(any(kind=='answer' for kind,_ in events))

    def test_fallback_packages_existing_workspace_when_model_refuses(self):
        self.tools.write_file('main.py', 'print(1)')
        events=[]
        approvals=[]
        agent=LocalAgent(self.root,'model','http://127.0.0.1:11434',
                         lambda k,v:events.append((k,v)),
                         lambda n,d:approvals.append(n) or True,threading.Event())
        with patch.object(agent, '_ask_model', return_value={'content':'لا أستطيع', 'tool_calls':[]}):
            agent.execute_task('اضغط المشروع ZIP')
        self.assertEqual(agent.last_outcome,'completed')
        self.assertIn('create_archive', approvals)
        self.assertTrue(any(kind=='artifact' for kind,_ in events))

    def test_fallback_must_get_user_permission(self):
        self.tools.write_file('main.py','print(1)')
        events=[]
        agent=LocalAgent(self.root,'model','http://127.0.0.1:11434',
                         lambda k,v:events.append((k,v)),lambda n,d:False,threading.Event())
        with patch.object(agent,'_ask_model',return_value={'content':'لا أستطيع','tool_calls':[]}):
            agent.execute_task('اضغط المشروع ZIP')
        self.assertEqual(agent.last_outcome,'failed')
        self.assertFalse(any(kind=='artifact' for kind,_ in events))

    def test_ui_archive_button_exists(self):
        javascript=(Path(__file__).resolve().parents[1]/'webui'/'app.js').read_text(encoding='utf-8')
        self.assertIn("event.type==='artifact'", javascript)
        self.assertIn("downloadWorkspaceFile(artifact.path,false,artifactCtx)",javascript)

if __name__=='__main__':unittest.main()

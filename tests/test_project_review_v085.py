import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlencode
import http.client

from agent_core import action_intent, select_tools
from agent_tools import AgentTools
from workspace_files import import_upload, files_children, project_root_hint, list_project_imports
from web_ui import AgentSession, start_server


def make_zip(entries):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name,content in entries.items():z.writestr(name,content)
    return out.getvalue()

class ProjectReviewV085(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
    def test_manifest_in_nested_flutter_project_selected(self):
        payload=make_zip({'PasswordManager_Android/pubspec.yaml':'name: password_manager',
            'PasswordManager_Android/lib/main.dart':'void main() {}',
            'PasswordManager_Android/README_AR.md':'Readme'})
        data=import_upload(self.root,io.BytesIO(payload),len(payload),'project.zip',True)
        self.assertEqual(data['recommended_project_path'],data['project_path']+'/PasswordManager_Android')
        self.assertEqual(data['framework'],'Flutter')
        self.assertTrue((self.root/data['recommended_project_path']/'pubspec.yaml').exists())
    def test_folder_browse_shows_one_level_not_all(self):
        (self.root/'projects'/'p'/'lib').mkdir(parents=True)
        (self.root/'projects'/'p'/'lib'/'main.dart').write_text('void main() {}')
        browse=files_children(self.root)
        self.assertEqual([i['path'] for i in browse['items']],['projects'])
        self.assertEqual(len(files_children(self.root,'projects/p/lib')['items']),1)
        with self.assertRaises(ValueError):files_children(self.root,'../')
    def test_review_tool_is_available_and_no_write_required(self):
        self.assertTrue(action_intent('راجع المشروع المرفوع'))
        self.assertIn('project_overview',{t['function']['name'] for t in select_tools('راجع المشروع')})
        (self.root/'pubspec.yaml').write_text('name: x')
        (self.root/'lib').mkdir();(self.root/'lib'/'main.dart').write_text('void main() {}')
        tool=AgentTools(self.root)
        info=json.loads(tool.project_overview())
        self.assertIn('lib/main.dart',info['tree_preview'])
        self.assertIn('pubspec.yaml',info['manifests'])
    def test_select_chat_project_not_all_projects(self):
        session=AgentSession(self.root/'config.json')
        chat=session.default_chat_id
        workspace=self.root/'workspace';session.set_workspace(chat,str(workspace))
        path=workspace/'projects'/'One'/'Flutter';path.mkdir(parents=True)
        (path/'pubspec.yaml').write_text('name: x')
        session.note_project_library(workspace)
        result=session.select_imported_project(chat,'projects/One/Flutter')
        self.assertEqual(Path(result['workspace']),path)
        self.assertEqual(session.workspace_for_chat(chat),path)
        with self.assertRaises(ValueError):session.select_imported_project(chat,'../secrets')
        with self.assertRaises(ValueError):session.select_imported_project(chat,'projects/../outside')
        second=session.create_chat('برنامج آخر')
        self.assertEqual(session.workspace_for_chat(second['id']),workspace)
        self.assertEqual(len(list_project_imports(workspace)['items']),1)
    def test_http_browse_and_select(self):
        session=AgentSession(self.root/'config.json')
        cid=session.default_chat_id
        w=self.root/'ws';session.set_workspace(cid,str(w))
        server=start_server(session,0)
        self.addCleanup(server.server_close)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        self.addCleanup(server.shutdown)
        port=server.server_address[1]
        def call(method,path,payload=None,raw=False):
            c=http.client.HTTPConnection('127.0.0.1',port,timeout=10)
            headers={'X-SmartAgent-Token':session.token, 'Content-Type':'application/octet-stream' if raw else 'application/json'}
            c.request(method,path,body=payload if raw else json.dumps(payload or {}).encode() if method=='POST' else None,headers=headers)
            rsp=c.getresponse();data=rsp.read();status=rsp.status;c.close();return status,json.loads(data)
        contents=make_zip({'PasswordManager_Android/pubspec.yaml':'name: password_manager',
                           'PasswordManager_Android/lib/main.dart':'void main(){}'})
        st,data=call('POST','/api/files/upload?'+urlencode({'chat_id':cid,'name':'app.zip','extract':1}),contents,True)
        self.assertEqual(st,201,data)
        self.assertEqual(data['framework'],'Flutter')
        self.assertTrue(data['recommended_project_path'].endswith('PasswordManager_Android'))
        st,data2=call('POST','/api/files/select_project',{'chat_id':cid,'project_path':data['recommended_project_path']})
        self.assertEqual(st,200,data2)
        st,listing=call('GET','/api/files/browse?'+urlencode({'chat_id':cid}))
        self.assertEqual(st,200)
        self.assertEqual([i['name'] for i in listing['items']],['lib','pubspec.yaml'])
        st,projects=call('GET','/api/files/projects?'+urlencode({'chat_id':cid}))
        self.assertEqual(st,200)
        self.assertEqual(projects['items'][0]['recommended_project_path'],data['recommended_project_path'])

if __name__=='__main__':unittest.main()

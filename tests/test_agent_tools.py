import tempfile
import threading
import unittest
from pathlib import Path
from agent_tools import AgentTools, TOOL_DEFS, DANGEROUS

class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.tools=AgentTools(self.root, threading.Event())
    def tearDown(self):
        self.tools.close()
        self.tmp.cleanup()
    def test_blocks_path_escape(self):
        for path in ('../test.txt','C:/Windows/system.ini','../../outside'):
            with self.assertRaises((PermissionError,ValueError)):
                self.tools.read_file(path)
    def test_file_create_and_backup(self):
        self.tools.write_file('src/demo.py', 'print(1)')
        self.assertEqual(self.tools.read_file('src/demo.py'),'print(1)')
        self.tools.replace_text('src/demo.py','print(1)','print(2)')
        self.assertEqual(self.tools.read_file('src/demo.py'),'print(2)')
        self.assertTrue(list((self.root/'.agent'/'backups').iterdir()))
    def test_duplicate_replace_rejected(self):
        self.tools.write_file('x.txt','two two')
        with self.assertRaises(ValueError):self.tools.replace_text('x.txt','two','three')
    def test_unknown_function_rejected(self):
        with self.assertRaises(ValueError):self.tools.execute('__class__',{})
    def test_executable_allowlist(self):
        with self.assertRaises(PermissionError):self.tools.run_command(['powershell','-Command','dir'])
    def test_schema_unique(self):
        names=[t['function']['name'] for t in TOOL_DEFS]
        self.assertEqual(len(names),len(set(names)))
        self.assertTrue(DANGEROUS.issubset(set(names)))

if __name__=='__main__':unittest.main()

import json
import tempfile
import unittest
from pathlib import Path
from agent_tools import AgentTools

class LargeFileReviewTests(unittest.TestCase):
    def test_read_sections_of_long_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'lib').mkdir()
            (root/'lib/main.dart').write_text('\n'.join(f'line {i}' for i in range(1,1000)),encoding='utf-8')
            tools=AgentTools(root)
            chunk=tools.read_file('lib/main.dart',start_line=920,max_lines=20)
            self.assertIn('920: line 920',chunk)
            self.assertIn('939: line 939',chunk)
            self.assertIn('start_line=940',chunk)

if __name__=='__main__':unittest.main()

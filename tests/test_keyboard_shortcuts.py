import unittest
from keyboard_shortcuts import task_enter_action


class EnterShortcutTests(unittest.TestCase):
    ENTER=(10, 13)
    SHIFT=1
    CTRL=2
    ALT=4
    KEYPAD=8

    def action(self, key, modifiers):
        return task_enter_action(key, modifiers, self.ENTER, self.SHIFT, self.CTRL, self.KEYPAD)

    def test_enter_sends(self):
        self.assertEqual(self.action(10, 0), 'send')
        self.assertEqual(self.action(13, 0), 'send')

    def test_numeric_keypad_enter_sends(self):
        self.assertEqual(self.action(13, self.KEYPAD), 'send')

    def test_shift_enter_newline(self):
        self.assertEqual(self.action(10, self.SHIFT), 'newline')

    def test_ctrl_enter_newline(self):
        self.assertEqual(self.action(13, self.CTRL), 'newline')

    def test_other_keys_do_not_send(self):
        self.assertEqual(self.action(65, 0), 'other')
        self.assertEqual(self.action(10, self.ALT), 'other')


if __name__ == '__main__':
    unittest.main()

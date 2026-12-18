"""Pure keyboard shortcut policy, independent of the chosen GUI toolkit."""


def task_enter_action(key: int, modifiers: int, enter_keys: tuple[int, int],
                      shift_mask: int, control_mask: int, keypad_mask: int = 0) -> str:
    """Return 'send', 'newline', or 'other'.

    Plain Enter sends. Shift/Ctrl+Enter insert a newline. Other key
    combinations are handled by the normal text editor.
    """
    if key not in enter_keys:
        return 'other'
    modifiers = modifiers & ~keypad_mask
    if modifiers & (shift_mask | control_mask):
        return 'newline'
    if modifiers == 0:
        return 'send'
    return 'other'

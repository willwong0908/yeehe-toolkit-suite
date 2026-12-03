"""Choose a directory only in the disposable Electron process's open native dialog."""
import sys
import time
import win32api
import win32con
import win32gui
import win32process

def windows(parent=None):
    found = []
    collect = lambda hwnd, _: found.append(hwnd)
    if parent is None:
        win32gui.EnumWindows(collect, None)
    else:
        win32gui.EnumChildWindows(parent, collect, None)
    return found

def main(pid, folder):
    for _ in range(120):
        dialogs = [w for w in windows() if win32gui.IsWindowVisible(w)
                   and win32gui.GetClassName(w) == "#32770" and win32process.GetWindowThreadProcessId(w)[1] == pid]
        # A shell folder marked as recent by a previous disposable profile can
        # already be gone. Acknowledge only this Windows notice in our test PID.
        stale = next((w for w in dialogs if win32gui.GetWindowText(w) in ("位置不可用","Location is not available")),None)
        if stale:
            win32gui.PostMessage(stale,win32con.WM_CLOSE,0,0)
        elif len(dialogs) == 1:
            break
        time.sleep(.08)
    else:
        raise RuntimeError(f"No unique folder picker in the isolated desktop {pid}")
    dialog = dialogs[0]
    if not folder:
        win32gui.PostMessage(dialog, win32con.WM_COMMAND, win32con.IDCANCEL, 0)
    else:
        for _ in range(40):
            edits = [w for w in windows(dialog) if win32gui.IsWindowVisible(w) and win32gui.GetClassName(w) == "Edit"]
            if len(edits) == 1:
                break
            time.sleep(.05)
        if len(edits) != 1:
            controls=[(win32gui.GetClassName(w),win32gui.GetDlgCtrlID(w)) for w in windows(dialog)]
            raise RuntimeError(f"Expected one folder edit, got {len(edits)} in {win32gui.GetWindowText(dialog)!r}: {controls}")
        win32gui.SendMessage(edits[0],win32con.WM_SETTEXT,0,folder)
        confirm = win32gui.GetDlgItem(dialog,win32con.IDOK)
        win32gui.PostMessage(dialog,win32con.WM_COMMAND,win32api.MAKELONG(win32con.IDOK,win32con.BN_CLICKED),confirm)
    for i in range(80):
        if not win32gui.IsWindow(dialog) or not win32gui.IsWindowVisible(dialog):
            return
        if folder and i in (7, 36):
            # The first confirmation may navigate into the typed directory.
            toolbar = [win32gui.GetWindowText(w) for w in windows(dialog)
                       if win32gui.GetClassName(w) == "ToolbarWindow32"]
            if any(folder.casefold() in text.casefold() for text in toolbar):
                win32gui.PostMessage(confirm,win32con.BM_CLICK,0,0)
        time.sleep(.08)
    ui=[(win32gui.GetClassName(w),win32gui.GetDlgCtrlID(w),win32gui.GetWindowText(w)) for w in windows(dialog)
        if win32gui.GetClassName(w) in ("Edit","ToolbarWindow32","Button") and win32gui.IsWindowVisible(w)]
    raise RuntimeError("The native directory picker did not close: "+repr(ui))

if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])

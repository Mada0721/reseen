"""
Reseen — What the window hands to the service when it starts it
The key of the application changes at each start and travels through a private pipe: it is never
written to a file, an argument or the environment, where any other program could read it.
Started without a window, the service makes a key that nobody knows and only captures.
"""
import json
import logging
import os
import threading

import config
import vault

log = logging.getLogger("reseen.launch")

# Wait for the process, stop it, ask its name and its use of the computer. Never its memory.
ASK_AND_STOP = 0x100000 | 0x0001 | 0x1000 | 0x0400


def read():
    if os.environ.pop("RESEEN_LAUNCH", "") != "stdin":
        return
    line = b""
    while not line.endswith(b"\n"):   # not one byte more: what follows is for _follow_the_window
        byte = os.read(0, 1)
        if not byte:
            raise SystemExit("The window left before giving its key")
        line += byte
    given = json.loads(line)
    config.use_api_token(given["key"])
    vault.use_password(given.get("password") or "")
    # Moved away from the standard input: Windows makes any library that looks at it wait for
    # the end of a read in progress, and this one lasts as long as the window.
    link, nothing = os.dup(0), os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    if os.name == "nt":
        import msvcrt
        import win32api
        win32api.SetStdHandle(win32api.STD_INPUT_HANDLE, msvcrt.get_osfhandle(0))
    threading.Thread(target=_follow_the_window, args=(link,), daemon=True, name="ReseenLink").start()


def _follow_the_window(link: int):
    """The window names its processes as it opens them. It holds the other end of the pipe:
    closed on purpose or by a crash, the service is over."""
    try:
        with os.fdopen(link, "rb", buffering=0) as pipe:
            waiting = b""
            while received := pipe.read(4096):
                *lines, waiting = (waiting + received).split(b"\n")
                for line in lines:
                    close_window(line)
    except Exception as exc:
        log.warning("The link with the window broke: %s", type(exc).__name__)
    stop_now()


def stop_now():
    """Ends the service at once. An ordinary exit waits for the libraries that are still loading, and
    could leave the capture running after its window."""
    if os.name == "nt":
        import win32api
        win32api.TerminateProcess(win32api.GetCurrentProcess(), 0)
    os._exit(0)


def close_window(line: bytes):
    """Closes the processes of the window to the other programs, and no process but those."""
    import psutil
    parent = psutil.Process(int(os.environ["RESEEN_PARENT_PID"]))
    for pid in json.loads(line)["close"]:
        try:
            process = psutil.Process(int(pid))
            if process == parent or (process.exe() == parent.exe() and parent in process.parents()):
                protect_process(process.pid)
        except psutil.NoSuchProcess:
            continue
        except Exception as exc:
            if getattr(exc, "winerror", 0) != 5:   # 5: closed already, by the service that ran before
                log.warning("A window could not be closed to other programs: %s", type(exc).__name__)


def protect_process(pid: int | None = None):
    """Refuses to let the other programs of this account read the memory of a process, where the
    keys are. An administrator still can, and so can a program that opened it before."""
    import win32api
    import win32con
    import win32security
    user = win32security.GetTokenInformation(
        win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY),
        win32security.TokenUser)[0]
    allowed = win32security.ACL()
    for sid, rights in (
            (user, ASK_AND_STOP),
            # Without this line about the owner, the same person could give the rights back.
            (win32security.ConvertStringSidToSid("S-1-3-4"), win32con.READ_CONTROL),
            (win32security.ConvertStringSidToSid("S-1-5-18"), win32con.PROCESS_ALL_ACCESS),       # Windows
            (win32security.ConvertStringSidToSid("S-1-5-32-544"), win32con.PROCESS_ALL_ACCESS)):  # administrators
        allowed.AddAccessAllowedAce(win32security.ACL_REVISION, rights, sid)
    process = (win32api.GetCurrentProcess() if pid is None
               else win32api.OpenProcess(win32con.WRITE_DAC | win32con.READ_CONTROL, False, pid))
    win32security.SetSecurityInfo(
        process, win32security.SE_KERNEL_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, allowed, None)

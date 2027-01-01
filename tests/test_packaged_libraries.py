"""The packaged programs carry every library that a new Windows does not have.

The computer they are built on hides the lack: other programs installed theirs there.
"""
import os
import unittest
from pathlib import Path

PROGRAMS = ("RESEEN_DAEMON_EXE", "RESEEN_MCP_EXE", "RESEEN_CLI_EXE")
# In every Windows 10 and 11. Not msvcp, vcruntime, mfc nor concrt: those come with other programs.
WINDOWS = set("""advapi32 bcrypt bcryptprimitives cfgmgr32 combase comctl32 comdlg32 crypt32 d3d11 d3d12 dbghelp dnsapi dwmapi dxgi
gdi32 imm32 iphlpapi kernel32 mpr msimg32 msvcrt ncrypt netapi32 ntdll ntdsapi ole32 oleaut32 pdh powrprof propsys psapi rpcrt4 secur32
setupapi shell32 shlwapi ucrtbase user32 userenv uxtheme version winhttp winmm winspool wintrust ws2_32 wtsapi32""".split())


def missing(program: str) -> dict:
    import pefile
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(program)
    carried = {Path(name).name.lower() for name in archive.toc}
    lacking = {}
    for name in archive.toc:
        if not name.lower().endswith((".dll", ".pyd")):
            continue
        library = pefile.PE(data=archive.extract(name), fast_load=True)
        library.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        for entry in getattr(library, "DIRECTORY_ENTRY_IMPORT", []):
            wanted = entry.dll.decode().lower()
            if wanted not in carried and wanted.rsplit(".", 1)[0] not in WINDOWS and not wanted.startswith(("api-ms-", "ext-ms-")):
                lacking[wanted] = name
    return lacking


class PackagedLibraries(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RESEEN_DAEMON_EXE"), "packaged application only")
    def test_nothing_is_borrowed_from_the_computer_that_built_them(self):
        for variable in PROGRAMS:
            if program := os.environ.get(variable):
                with self.subTest(variable):
                    self.assertEqual(missing(program), {})


if __name__ == "__main__":
    unittest.main()

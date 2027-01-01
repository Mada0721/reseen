# Runs inside the sandbox as the system: adds the text recognition that this kind of Windows lacks.
takeown /f C:\Windows\OCR /r /d O | Out-Null
icacls C:\Windows\OCR /grant '*S-1-5-18:(OI)(CI)F' /t | Out-Null
robocopy C:\in\ocr C:\Windows\OCR /E /B /NJH /NJS | Out-Null

"""Fetch the pinned local semantic-search model for source and packaged builds."""
from pathlib import Path

from model_store import TEXT_BASE_URL, TEXT_FILES, TEXT_MODEL, ModelDownload

ROOT = Path(__file__).resolve().parents[1] / "ui" / "assets" / "models"


def main():
    download = ModelDownload(TEXT_MODEL, TEXT_FILES, TEXT_BASE_URL, ROOT)
    download.start()
    download.wait()
    status = download.status()
    if status["state"] != "ready":
        raise RuntimeError("Embedding model incomplete: " + str(status["error"]))
    print(f"Local embedding model ready: {download.target}")


if __name__ == "__main__":
    main()

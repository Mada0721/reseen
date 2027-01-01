# Bundled model provenance

- OCR: Windows.Media.Ocr, part of Windows, used through the MIT-licensed [PyWinRT](https://github.com/pywinrt/pywinrt) packages. No model is bundled for it.
- Tesseract fallback language data: English and French files from [tesseract-ocr/tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast), stored in `ui/assets/tessdata/` with its Apache 2.0 license.
- Semantic search: [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2), revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, Apache 2.0. `daemon/download_embedding_model.py` downloads `tokenizer.json` and the full-precision `onnx/model.onnx` (91 MB) into `ui/assets/models/` during installation. The files are excluded from Git and included in the Windows installer built locally. ONNX Runtime runs them on the CPU.
- Visual search (optional, off by default): [onnx-community/siglip2-base-patch16-224-ONNX](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX), revision `dedd1e35000301332db9d8d769b3c0f9d5af72ad`, an ONNX conversion of [google/siglip2-base-patch16-224](https://huggingface.co/google/siglip2-base-patch16-224), Apache 2.0. The int8 image and text encoders and the tokenizer (412 MB) are not in the installer. They are downloaded into the Reseen data folder only when the user asks for it.

The [model downloader](../daemon/model_store.py) checks sizes and SHA-256 values before installing downloaded files. Model discovery checks file sizes. If copying models for offline use, verify hashes against the pinned values before use.

## Offline model layout

On a computer with the model already installed, copy only the model directory. Do not copy the whole user profile. The default destination on Windows is `%USERPROFILE%\.reseen\models\`. The app also searches the directory set by `RESEEN_MODELS`. Keep the model folder name and relative paths intact.

```text
models/
  all-MiniLM-L6-v2/
    tokenizer.json
    onnx/model.onnx
  siglip2-base-patch16-224/
    tokenizer.json
    onnx/text_model_int8.onnx
    onnx/vision_model_int8.onnx
```

The Windows installer already contains the first model. For optional picture search, restart the application after placing the verified second model and enable picture search in Settings. A missing model must never cause a remote inference fallback.

The Tesseract executable is optional and never installed automatically; it is used only when Windows OCR is unavailable or fails. The packaged OCR data works without writing into the Tesseract installation directory.

# Local OCR and lecture transcription

Extracts the text of images, audio and video kept in the knowledge store and links it to the same original item. Tesseract reads English and Korean together. FFmpeg extracts the first audio track of a video, and whisper.cpp detects the language and writes the original words with timestamps. The original file and its database row stay as they are; the result can be found by the knowledge search and read with Kelly's `raw` action. [Tesseract](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html) · [whisper.cpp](https://github.com/ggml-org/whisper.cpp)

## In Kelly

- Upload an image to Discord and ask for its text, or upload a lecture and ask for a transcript. Kelly's `media_submit` stores the attachment and gets an id for reading it later. With several recent files of the same kind, Kelly asks which one.
- Files already registered by the knowledge importer as `pending:ocr` or `pending:transcription`, and new files in a supported format, are processed one at a time by themselves. A lecture can take a long time to wait and to process. Kelly can be asked again about the state or the text of the same file.
- States: `pending`, `waiting_model`, `retrying`, `complete`, `empty`, `failed`. Recognition can be wrong, so important text needs a human check. Limits: 50 MB per image, 4 GB and 3 hours per recording, 1 hour of processing per transcript.
- OCR reads PNG, JPEG, GIF, WebP, BMP and TIFF. Transcription reads WAV, MP3, M4A, AAC, FLAC, Ogg and Opus audio, and MP4, MOV, MKV, AVI, WebM, M4V and WMV video.

## Deployment

1. The owner downloads the [multilingual base model of whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin) to `D:\personal_ai\data\knowledge\models\ggml-base.bin`. OCR works right away; audio and video show `waiting_model` until the model is there.
2. With the stack reserved for this change, back up the live database from the original folder `D:\personal_ai` with `scripts\stack.ps1 backup knowledge`. Then run `rebuild knowledge-media`, `rebuild knowledge` and, so that Hermes reads the new tool code, `restart hermes`.
3. Check the services with `scripts\stack.ps1 ps`, then test submitting and reading with an image and a short recording that hold no personal information. For `waiting_model`, check the model path.

The processing container has no network and no service credentials. It uses read-only folders for originals and models and a Unix socket of its own; temporary audio and subtitles stay in the container's memory file system. Only the knowledge service updates the database and the search index.

## Tests

```powershell
python -B -m unittest discover -s services/knowledge-media
docker build -t personal-ai-knowledge-media:verify services/knowledge-media
```

# CoFoundry speech service

Internal HTTP service used only by the CoFoundry API (`apps/api`): **faster-whisper**
speech-to-text (MIT; Whisper weights MIT) and **Piper** text-to-speech (GPL-3.0, invoked as a
separate process with `python -m piper`, never imported). Python 3.9+, CPU is enough.

From the repository root, `npm run speech:setup` does all of the following (virtualenv, pinned
packages, the `en_US-ljspeech-medium` voice, the Whisper model, and the `.env` settings) and
`npm run speech:dev` starts the service with the `.env` values (`npm run dev` runs it too). Options:
`npm run speech:setup -- --voice <piper-voice> --model <whisper-model> --skip-models --no-env`.

Manual equivalent:

```bash
cd services/speech
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m piper.download_voices en_US-ljspeech-medium --data-dir models
SPEECH_SERVICE_TOKEN=$(openssl rand -hex 24) \
PIPER_VOICE=models/en_US-ljspeech-medium.onnx \
.venv/bin/python -m cofoundry_speech
```

| Variable                         | Default            | Meaning                                                                                   |
| -------------------------------- | ------------------ | ----------------------------------------------------------------------------------------- |
| `SPEECH_SERVICE_TOKEN`           | (required)         | Bearer token, ≥ 32 characters; same value as the API's                                    |
| `SPEECH_HOST`/`PORT`             | 127.0.0.1/8765     | Bind address (keep it on loopback or a private network)                                   |
| `WHISPER_MODEL`                  | `small.en`         | Model name (downloaded from Hugging Face on first start) or a local CTranslate2 directory |
| `WHISPER_DEVICE`                 | `cpu`              | `cpu` or `cuda`                                                                           |
| `WHISPER_COMPUTE_TYPE`           | `int8`             | CTranslate2 compute type                                                                  |
| `WHISPER_DOWNLOAD_ROOT`          | (cache)            | Where models are stored                                                                   |
| `WHISPER_MAX_SECONDS`            | 185                | Longest accepted recording; decoding stops as soon as it is exceeded                      |
| `WHISPER_DECODE_TIMEOUT_SECONDS` | 30                 | Wall-clock budget for decoding one upload                                                 |
| `SPEECH_MAX_CONCURRENT`          | 4                  | Transcriptions/syntheses at once; more get `503 busy`                                     |
| `SPEECH_MAX_CONNECTIONS`         | 16                 | Open connections at once; more are answered `503` without a thread                        |
| `SPEECH_SOCKET_TIMEOUT_SECONDS`  | 30                 | A stalled socket read or write drops the connection                                       |
| `SPEECH_BODY_TIMEOUT_SECONDS`    | 60                 | Total time to receive one request body (`408` after it)                                   |
| `PIPER_VOICE`                    | (required for TTS) | Path to `<voice>.onnx` (its `.onnx.json` beside it)                                       |

API: `GET /healthz`, `POST /v1/transcribe` (raw `audio/webm|ogg|wav|x-wav|mp4|mpeg` ≤ 4 MiB,
`X-Language: en`), `POST /v1/synthesize` (`{"text"}` ≤ 1,000 chars → `audio/wav`). Audio and text
are processed in memory and never written or logged.

## Untrusted audio (decompression bombs)

A compressed upload can describe far more audio than its size suggests: three hours of Opus
silence fit in about 3 MB (under the 4 MiB cap) and decode to 345 MB of 16 kHz samples.
`cofoundry_speech/audio.py` therefore decodes with PyAV itself instead of faster-whisper's
`decode_audio` (which buffers everything before the length is known):

- the container is the one the `Content-Type` names (`webm`, `ogg`, `wav`, `mp4`, `mp3`); FFmpeg
  never auto-probes another format, and only the codecs browsers record are accepted inside it
  (Opus/Vorbis in WebM and Ogg, PCM in WAV, AAC/Opus in MP4, MP3);
- a declared duration above `WHISPER_MAX_SECONDS` is refused before any frame is decoded;
- decoding is incremental with a running sample count and stops (`422 audio too long`) as soon
  as the limit is passed, so memory and CPU stay bounded even when the file hides or fakes its
  duration (MediaRecorder WebM files have none); a wall-clock budget covers slow inputs.

The API also caps uploads per user; rejected recordings are reported back as `rejected`.

## Logs

One JSON object per line on stdout, in the same shape as the API's logs, so one collector can
ingest both:

```text
{"time":"2026-11-28T10:15:02.114Z","level":"warning","service":"cofoundry-speech","msg":"request","event":"speech.request","requestId":"6f1c…","method":"POST","path":"/v1/transcribe","status":422,"ms":41,"error":"audio too long","bytes":620981}
```

`requestId` is the `X-Request-Id` the API sends (validated: 1–128 characters of
`[A-Za-z0-9._:-]`, otherwise omitted) and is echoed in the response, so a slow or failed
transcription can be matched to the API request that caused it. Levels use the API's names: `info` (2xx), `warning`
(4xx, refused connections), `error` (5xx, handler failures), `critical` (startup refused). Only
metadata is logged (method, path, status, duration, body size, fixed rejection reasons) —
never audio, text or tokens.

## Decoding quality

Decoding avoids invented words: Silero VAD removes silence, `condition_on_previous_text=False`
prevents repetition loops, and per-segment `avgLogprob`, `noSpeechProb` and `compressionRatio`
are returned so the API marks unclear audio as `[unclear audio]` and uncertain words for the
candidate to correct.

Voice licences differ per voice: check each voice's `MODEL_CARD`. `en_US-ljspeech-*` is trained
on the public-domain LJ Speech dataset; `lessac` voices use a dataset with its own restrictive
licence.

Notes verified while building (18 October 2026): faster-whisper 1.2.1's `decode_audio` fails
with PyAV 16+ (`metadata_errors` was removed), hence `av==15.1.0` (the service's own decoder
works with both); Piper must be called with `-f -`, otherwise it plays audio through `ffplay` or
writes `output.wav` into the working directory.

## Tests

`npm run test:speech` (or `python -m unittest discover -s tests -t .` in this directory). No
models are needed. The real-media tests (bounded decoding, the decompression-bomb cases) need
PyAV and NumPy and are skipped without them; CI installs `requirements.txt` and runs them all.
Audit with `npm run audit:speech` (pip-audit): it checks the pinned `requirements.txt` and, once
`npm run speech:setup` has created `services/speech/.venv`, every package installed there
(including transitive dependencies such as ctranslate2 and onnxruntime, which are not pinned).

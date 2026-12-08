import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import wave

from flask import Blueprint, current_app, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge


transcription = Blueprint("transcription", __name__)
MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_AUDIO_SECONDS = 60
AUDIO_FORMATS = {
    "audio/webm": "matroska", "video/webm": "matroska",
    "audio/mp4": "mov", "video/mp4": "mov",
    "audio/ogg": "ogg", "audio/wav": "wav",
}
transcription_lock = Lock()


def transcription_dependencies():
    search_path = os.pathsep.join([os.defpath, os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"])
    model = Path(os.environ.get("WHISPER_MODEL", Path(current_app.instance_path) / "ggml-base.en.bin")).expanduser()
    return shutil.which("ffmpeg", path=search_path), shutil.which("whisper-cli", path=search_path), model


@transcription.post("/api/ai/transcribe")
def transcribe_audio():
    audio_format = AUDIO_FORMATS.get(request.mimetype)
    if audio_format is None:
        return jsonify(error="This browser’s recording format is not supported."), 415
    request.max_content_length = MAX_AUDIO_BYTES
    try:
        audio = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return jsonify(error="The recording is too large. Try a shorter clip."), 413
    if not audio:
        return jsonify(error="No audio was recorded."), 400

    ffmpeg, whisper, model = transcription_dependencies()
    if not ffmpeg or not whisper or not model.is_file():
        return jsonify(error="Local transcription needs FFmpeg, Whisper.cpp, and the Whisper model on the app server."), 503
    if not transcription_lock.acquire(blocking=False):
        return jsonify(error="Another recording is being transcribed. Try again in a moment."), 429

    try:
        with TemporaryDirectory(prefix="todo-transcription-") as directory:
            recorded = Path(directory) / "recording"
            normalized = Path(directory) / "speech.wav"
            output = Path(directory) / "transcript"
            recorded.write_bytes(audio)
            subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                 "-f", audio_format, "-i", str(recorded), "-map", "0:a:0", "-t", str(MAX_AUDIO_SECONDS),
                 "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(normalized)],
                check=True, capture_output=True, timeout=15,
            )
            with wave.open(str(normalized), "rb") as clip:
                if not any(clip.readframes(clip.getnframes())):
                    return jsonify(error="No speech was picked up. Try recording again."), 422
            subprocess.run(
                [whisper, "-m", str(model), "-f", str(normalized), "-l", "en", "-ng", "-nt", "-sns", "-otxt",
                 "-of", str(output)],
                check=True, capture_output=True, timeout=60,
            )
            text = output.with_suffix(".txt").read_text(encoding="utf-8").strip()
            text = " ".join(text.split())
            if not text or text in {"[BLANK_AUDIO]", "(silence)"}:
                return jsonify(error="No speech was picked up. Try recording again."), 422
            return jsonify(text=text)
    except subprocess.TimeoutExpired:
        return jsonify(error="Transcription timed out. Try a shorter recording."), 504
    except subprocess.CalledProcessError as error:
        if error.cmd[0] == ffmpeg:
            return jsonify(error="Couldn’t read the recording. Try recording again."), 422
        return jsonify(error="Whisper couldn’t transcribe the recording."), 502
    except (OSError, EOFError, UnicodeError, wave.Error):
        return jsonify(error="Couldn’t process the recording."), 502
    finally:
        transcription_lock.release()

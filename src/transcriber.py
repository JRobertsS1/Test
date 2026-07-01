"""Downloads show audio and transcribes it locally so show content can be
analyzed the same way articles are, without depending on a third-party
transcription API.
"""

import logging
import os
import tempfile

log = logging.getLogger(__name__)

_whisper_model = None


def _get_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel

        from src.config import CONFIG

        log.info("Loading whisper model '%s' (first use is slow)...", CONFIG.whisper_model_size)
        _whisper_model = WhisperModel(CONFIG.whisper_model_size, device="cpu", compute_type="int8")
    return _whisper_model


def download_audio(media_url: str, out_dir: str) -> str:
    import yt_dlp

    out_template = os.path.join(out_dir, "%(id)s.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_template,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "128",
        }],
        "quiet": True,
        "noprogress": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(media_url, download=True)
        filename = ydl.prepare_filename(info)
        base, _ = os.path.splitext(filename)
        return base + ".mp3"


def transcribe_show(media_url: str) -> str:
    """Downloads the show's audio and returns a plain-text transcript."""
    model = _get_model()
    with tempfile.TemporaryDirectory() as tmp_dir:
        audio_path = download_audio(media_url, tmp_dir)
        segments, _info = model.transcribe(audio_path, beam_size=5)
        return " ".join(segment.text.strip() for segment in segments)

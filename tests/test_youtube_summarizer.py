"""Exercise the bundled skill without a network connection or Whisper model."""
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not Path("/.dockerenv").exists(), reason="Requires the pi.lot image")
def test_youtube_runtime(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend("/root/.pi/agent/skills/youtube-summarizer/scripts")
    from faster_whisper.audio import decode_audio
    from media_tools import downloader, ffmpeg
    from youtube_summarizer import YouTubeTranscriptApi

    assert YouTubeTranscriptApi is not None
    subprocess.run([*downloader(), "--version"], check=True)
    sample = tmp_path / "sample.wav"
    subprocess.run([ffmpeg(), "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-t", "0.1", str(sample)], check=True)
    assert len(decode_audio(str(sample))) == 1600

import shutil
import sys


def ffmpeg():
    binary = shutil.which('ffmpeg')
    if binary:
        return binary
    from imageio_ffmpeg import get_ffmpeg_exe
    return get_ffmpeg_exe()


def downloader():
    cmd = [sys.executable, '-m', 'yt_dlp', '--ignore-config']
    if shutil.which('node'):
        cmd.extend(['--js-runtimes', 'node'])
    return cmd

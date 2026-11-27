"""Download only the transcript .txt files from the Fareez et al. (2022) dataset.

Source: https://doi.org/10.6084/m9.figshare.c.5545842.v1 (CC0). The data is one ~1 GB
Data.zip containing mp3 audio + transcripts; HTTP range requests let us read just the
zip index and the text files, skipping the audio.

Run: python3 fetch_transcripts.py
"""
import io
import urllib.request
import zipfile
from pathlib import Path

URL = "https://ndownloader.figshare.com/files/30598530"
OUT = Path(__file__).parent / "data" / "fareez" / "transcripts"


class HttpRangeFile(io.RawIOBase):
    """Read-only, seekable file over HTTP using Range requests."""

    def __init__(self, url):
        self.url, self.pos = url, 0
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-0"})) as r:
            self.size = int(r.headers["Content-Range"].split("/")[1])

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = {io.SEEK_SET: offset, io.SEEK_CUR: self.pos + offset, io.SEEK_END: self.size + offset}[whence]
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        if n == 0 or self.pos >= self.size:
            return b""
        end = min(self.pos + n, self.size) - 1
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end}"})
        with urllib.request.urlopen(req) as r:
            data = r.read()
        self.pos += len(data)
        return data

    def readinto(self, b):
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)


def decode(raw):
    """A few transcripts are UTF-16; normalise everything to UTF-8 with \\n line endings."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    remote = io.BufferedReader(HttpRangeFile(URL), buffer_size=1 << 16)
    with zipfile.ZipFile(remote) as z:
        texts = [i for i in z.infolist() if i.filename.lower().endswith(".txt") and not i.is_dir()]
        print(f"{len(texts)} transcripts in archive ({len(z.infolist())} entries total)")
        for info in texts:
            name = Path(info.filename).name  # flatten folders, no path traversal
            if name.startswith("._"):  # macOS metadata files
                continue
            target = OUT / name
            if target.exists():
                continue
            target.write_text(decode(z.read(info)), encoding="utf-8")
    print(f"Saved to {OUT}: {len(list(OUT.glob('*.txt')))} files")


if __name__ == "__main__":
    main()

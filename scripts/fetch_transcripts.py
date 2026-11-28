"""Download the source datasets (text only, never audio). Free: no OpenAI calls.

Run: python scripts/fetch_transcripts.py                # all sources
     python scripts/fetch_transcripts.py primock57      # one source: fareez | primock57 | agentclinic

- fareez:      Fareez et al. (2022), 272 OSCE interview transcripts. https://doi.org/10.6084/m9.figshare.c.5545842.v1
               (CC0). One ~1 GB Data.zip with mp3 + text; HTTP range requests read only the text files.
- primock57:   Korfiatis et al. (2022), 57 mock primary-care consultations. https://github.com/babylonhealth/primock57
               (CC BY 4.0). Per-speaker TextGrid files are merged into the same "D: / P:" format as Fareez;
               the clinician's note is kept for the diagnosis.
- agentclinic: Schmidgall et al. (2024), AgentClinic-MedQA extended, 215 OSCE-style patient cases.
               https://github.com/samuelschmidgall/agentclinic (MIT).
"""
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

FAREEZ_URL = "https://ndownloader.figshare.com/files/30598530"
PRIMOCK_RAW = "https://raw.githubusercontent.com/babylonhealth/primock57/main"
PRIMOCK_TREE = "https://api.github.com/repos/babylonhealth/primock57/git/trees/main?recursive=1"
AGENTCLINIC_URL = "https://raw.githubusercontent.com/samuelschmidgall/agentclinic/main/agentclinic_medqa_extended.jsonl"


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "dataset-fetch"})) as r:
        return r.read()


# ------------------------------------------------------------------ Fareez --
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


def fetch_fareez():
    out = DATA / "fareez" / "transcripts"
    out.mkdir(parents=True, exist_ok=True)
    remote = io.BufferedReader(HttpRangeFile(FAREEZ_URL), buffer_size=1 << 16)
    with zipfile.ZipFile(remote) as z:
        texts = [i for i in z.infolist() if i.filename.lower().endswith(".txt") and not i.is_dir()]
        print(f"fareez: {len(texts)} transcripts in archive ({len(z.infolist())} entries total)")
        for info in texts:
            name = Path(info.filename).name  # flatten folders, no path traversal
            if name.startswith("._"):  # macOS metadata files
                continue
            target = out / name
            if not target.exists():
                target.write_text(decode(z.read(info)), encoding="utf-8")
    print(f"fareez: {len(list(out.glob('*.txt')))} files in {out}")


# --------------------------------------------------------------- PriMock57 --
_INTERVAL = re.compile(r'xmin = ([\d.]+)\s*\n\s*xmax = [\d.]+\s*\n\s*text = "((?:[^"]|"")*)"')


def textgrid_utterances(raw):
    """[(start_seconds, text)] from a Praat TextGrid, with transcriber tags removed."""
    utterances = []
    for start, text in _INTERVAL.findall(raw):
        text = text.replace('""', '"')
        text = re.sub(r"<(UNIN|INAUDIBLE_SPEECH)/>", "", text)  # unintelligible audio
        text = re.sub(r"</?[A-Za-z_]+/?>", "", text)            # e.g. <UNSURE>..</UNSURE>: keep the words
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            utterances.append((float(start), text))
    return utterances


def merge_speakers(doctor, patient):
    """Interleave both speakers by start time into 'D: ... / P: ...' lines (consecutive lines merged)."""
    turns = sorted([(t, "D", s) for t, s in doctor] + [(t, "P", s) for t, s in patient])
    lines = []
    for _, who, text in turns:
        if lines and lines[-1][0] == who:
            lines[-1][1] += " " + text
        else:
            lines.append([who, text])
    return "\n\n".join(f"{who}: {text}" for who, text in lines) + "\n"


def fetch_primock57():
    base = DATA / "primock57"
    (base / "transcripts").mkdir(parents=True, exist_ok=True)
    (base / "notes").mkdir(parents=True, exist_ok=True)
    tree = json.loads(get(PRIMOCK_TREE))["tree"]
    ids = sorted({Path(i["path"]).name.rsplit("_", 1)[0] for i in tree
                  if i["path"].startswith("transcripts/") and i["path"].endswith(".TextGrid")})
    print(f"primock57: {len(ids)} consultations")
    for cid in ids:
        target = base / "transcripts" / f"{cid}.txt"
        if not target.exists():
            doctor = textgrid_utterances(get(f"{PRIMOCK_RAW}/transcripts/{cid}_doctor.TextGrid").decode("utf-8"))
            patient = textgrid_utterances(get(f"{PRIMOCK_RAW}/transcripts/{cid}_patient.TextGrid").decode("utf-8"))
            target.write_text(merge_speakers(doctor, patient), encoding="utf-8")
        note = base / "notes" / f"{cid}.json"
        if not note.exists():
            note.write_bytes(get(f"{PRIMOCK_RAW}/notes/{cid}.json"))
    print(f"primock57: {len(list((base / 'transcripts').glob('*.txt')))} transcripts in {base}")


# ------------------------------------------------------------- AgentClinic --
def fetch_agentclinic():
    out = DATA / "agentclinic"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "agentclinic_medqa_extended.jsonl"
    if not target.exists():
        target.write_bytes(get(AGENTCLINIC_URL))
    n = sum(1 for line in target.read_text(encoding="utf-8").splitlines() if line.strip())
    print(f"agentclinic: {n} cases in {target}")


FETCHERS = {"fareez": fetch_fareez, "primock57": fetch_primock57, "agentclinic": fetch_agentclinic}


def main():
    names = sys.argv[1:] or list(FETCHERS)
    for name in names:
        if name not in FETCHERS:
            sys.exit(f"Unknown source {name!r}; choose from {', '.join(FETCHERS)}")
        FETCHERS[name]()


if __name__ == "__main__":
    main()

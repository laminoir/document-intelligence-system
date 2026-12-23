"""Download the models (about 2.6 GB, once) into models/ and check them against known SHA-256 sums."""
import hashlib
import io
import sys
import tarfile
import urllib.request
from pathlib import Path

MODELS = Path(__file__).resolve().parents[1] / "models"
QWEN = ("Qwen3-4B-Q4_K_M.gguf", "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf",
        "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5")  # Apache-2.0
TESS = ("tessdata/eng.traineddata", "https://registry.npmjs.org/@tesseract.js-data/eng/-/eng-1.0.0.tgz",
        "5dc5d8d640a212c9d6184921ba103b186f50e0fed9ee716c53e6b312b400d747")  # Tesseract's English data


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def fetch(name, url, want, unpack=False):
    path = MODELS / name
    if path.exists() and sha(path) == want:
        return print(f"{name}: already there")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    print(f"{name}: downloading")
    with urllib.request.urlopen(url) as r:
        if unpack:
            import gzip
            with tarfile.open(fileobj=io.BytesIO(r.read())) as t:
                member = next(m for m in t.getmembers() if "4.0.0_best_int" in m.name and m.name.endswith("eng.traineddata.gz"))
                part.write_bytes(gzip.decompress(t.extractfile(member).read()))
        else:
            with open(part, "wb") as f:
                while block := r.read(1 << 20):
                    f.write(block)
    if sha(part) != want:
        part.unlink()
        sys.exit(f"{name}: the checksum is wrong, so the file was not kept.")
    part.replace(path)


if __name__ == "__main__":
    if "--without-llm" not in sys.argv:
        fetch(*QWEN)
    fetch(*TESS, unpack=True)
    from fastembed import TextEmbedding
    TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(MODELS / "embed"))  # MIT
    print("Models are ready.")

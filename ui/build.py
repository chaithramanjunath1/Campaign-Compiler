"""Build dashboard.html, the offline replay of the interface.  Usage: python3 code/ui/build.py
Thumbnails are embedded when Pillow and ffmpeg are available; without them the page still works."""
import base64
import io
import json
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
from agent import view  # noqa: E402
from serve import index, page, requests, store  # noqa: E402


def thumb(path):
    try:
        from PIL import Image
        source = store.data / path
        if path.endswith(".mp4"):
            raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-i", str(source), "-frames:v", "1",
                                  "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                                 capture_output=True, check=True).stdout
            source = io.BytesIO(raw)
        image = Image.open(source).convert("RGB")
        image.thumbnail((200, 200))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
    except Exception:
        return None


traps = json.loads((CODE / "evaluation" / "traps.json").read_text())
data = {"live": False, "index": index(), "media": store.media, "traps": traps,
        "thumbs": {p: thumb(p) for p in store.media},
        "cases": {c: view.run(store, r) for c, r in requests.items()}}
(CODE.parent / "dashboard.html").write_text(page(data), encoding="utf-8")
print("dashboard.html written")

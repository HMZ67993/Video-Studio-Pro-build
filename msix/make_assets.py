# Generates the Store tile assets from icon.ico so the MSIX layout is complete without hand-made art.
# Run: python msix/make_assets.py   (writes msix/Assets/*.png)
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "Assets"
BG = (15, 17, 21, 255)          # matches the app's dark background
ACCENT = (0, 210, 230, 255)     # HMZ accent

SIZES = {
    "Square44x44Logo.png": (44, 44),
    "Square71x71Logo.png": (71, 71),
    "Square150x150Logo.png": (150, 150),
    "Square310x310Logo.png": (310, 310),
    "Wide310x150Logo.png": (310, 150),
    "StoreLogo.png": (50, 50),
    "SplashScreen.png": (620, 300),
}


def load_mark() -> Image.Image:
    ico = ROOT / "icon.ico"
    if ico.is_file():
        try:
            image = Image.open(ico)
            image.size = (256, 256)
            return image.convert("RGBA")
        except Exception as exc:  # fall back to a drawn mark
            print(f"icon.ico could not be read ({exc}); drawing a placeholder mark")
    mark = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    from PIL import ImageDraw
    draw = ImageDraw.Draw(mark)
    draw.rounded_rectangle([16, 16, 240, 240], radius=40, fill=ACCENT)
    draw.rectangle([92, 92, 164, 164], fill=BG)
    return mark


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    mark = load_mark()
    for name, (w, h) in SIZES.items():
        canvas = Image.new("RGBA", (w, h), BG if name != "Square44x44Logo.png" else (0, 0, 0, 0))
        side = int(min(w, h) * (0.62 if name != "SplashScreen.png" else 0.42))
        scaled = mark.resize((side, side), Image.LANCZOS)
        canvas.alpha_composite(scaled, ((w - side) // 2, (h - side) // 2))
        canvas.save(OUT / name)
        print(f"wrote {OUT / name} ({w}x{h})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

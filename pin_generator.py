#!/usr/bin/env python3
"""
Etherlume Pinterest Pin Generator
-----------------------------------
Nimmt vorhandene Flux-generierte Bilder und wandelt sie automatisch in
fertige Pinterest-Pins (1000x1500px) mit Titel-Overlay, Marken-Branding
und passenden SEO-Metadaten um.

Nutzung:
    python3 pin_generator.py --input /pfad/zu/bildern --niche mushroom --title "Bioluminescent Mushroom Beings"

Batch-Modus (ganzer Ordner, ein Niche):
    python3 pin_generator.py --input /pfad/zu/ordner --niche psychedelic --batch

Output:
    ./output/pins/{niche}/{slug}.jpg   -> fertiger Pin
    ./output/manifest.csv              -> Zeile pro Pin mit SEO-Titel/Beschreibung
                                           (bereit für Notion-Import / API-Push-Skript)

Fonts:
    Standard: DejaVu Sans Bold (System-Font, funktioniert überall)
    Empfehlung für besseres Branding auf dem Mac: lade eine Display-Serif
    (z.B. "Playfair Display" oder "Cormorant") und setz FONT_PATH unten.
"""

import argparse
import csv
import os
import random
import textwrap
from pathlib import Path
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

# ---------------------------------------------------------------------------
# KONFIGURATION — hier anpassen
# ---------------------------------------------------------------------------

PIN_WIDTH = 1000
PIN_HEIGHT = 1500  # Pinterest-Standard 2:3

# Optional: Pfad zu einer eigenen .ttf-Font setzen (empfohlen für Branding).
# Wenn None, wird die System-DejaVu-Font genutzt (funktioniert überall).
FONT_PATH_TITLE = None
FONT_PATH_BODY = None

FALLBACK_FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FALLBACK_FONT_REGULAR = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

# Nischen-spezifisches Branding (Akzentfarbe, Overlay-Ton, Wasserzeichen-Text)
NICHE_STYLES = {
    "psychedelic": {
        "accent": (255, 70, 180),       # pink/magenta
        "overlay_top": (30, 0, 50, 0),
        "overlay_bottom": (20, 0, 40, 230),
        "watermark": "ETHERLUME",
        "board_default": "Psychedelic Art & Prints",
    },
    "mushroom": {
        "accent": (90, 220, 130),       # green
        "overlay_top": (5, 25, 15, 0),
        "overlay_bottom": (5, 20, 10, 230),
        "watermark": "ETHERLUME",
        "board_default": "Mushroom Beings & Fungal Art",
    },
    "consciousness": {
        "accent": (90, 160, 255),       # blue
        "overlay_top": (5, 10, 30, 0),
        "overlay_bottom": (5, 8, 25, 230),
        "watermark": "ETHERLUME",
        "board_default": "Consciousness & Sacred Geometry",
    },
}

# SEO-Beschreibungstemplates (US-Englisch, Keyword-dicht, CTA am Ende)
DESCRIPTION_TEMPLATES = {
    "psychedelic": [
        "{title} — psychedelic wall art print for meditation spaces & mindful homes. "
        "Trippy, visionary digital art. Instant download. Shop the full collection at Etherlume.",
        "Visionary psychedelic art: {title}. Perfect for trippy wall decor, altered states "
        "inspiration & consciousness-expanding spaces. Digital print, instant download.",
    ],
    "mushroom": [
        "{title} — mystical mushroom being art print. Fungal creature illustration for "
        "nature lovers & mycology fans. Instant digital download at Etherlume.",
        "Bioluminescent fungal art: {title}. Whimsical mushroom being print for cottagecore "
        "& forestcore spaces. Shop the digital download now.",
    ],
    "consciousness": [
        "{title} — sacred geometry & consciousness art print. Ideal for yoga studios, "
        "meditation rooms & mindful decor. Instant digital download.",
        "Explore consciousness through art: {title}. Sacred geometry inspired wall print "
        "for spiritual & mindful spaces. Digital download, shop now.",
    ],
}

OUTPUT_DIR = Path("./output")


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def slugify(text: str) -> str:
    text = text.lower().strip()
    keep = [c if c.isalnum() else "-" for c in text]
    slug = "".join(keep)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")[:80]


def load_font(path, fallback, size):
    try:
        if path:
            return ImageFont.truetype(path, size)
        return ImageFont.truetype(fallback, size)
    except Exception:
        return ImageFont.load_default()


def fit_and_crop(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Resize+crop image to exactly fill target dimensions (like CSS object-fit: cover)."""
    src_ratio = img.width / img.height
    target_ratio = target_w / target_h

    if src_ratio > target_ratio:
        new_h = target_h
        new_w = int(new_h * src_ratio)
    else:
        new_w = target_w
        new_h = int(new_w / src_ratio)

    img = img.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return img.crop((left, top, left + target_w, top + target_h))


def wrap_text(draw, text, font, max_width):
    words = text.split()
    lines, current = [], ""
    for word in words:
        test = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def make_gradient_overlay(width, height, top_rgba, bottom_rgba):
    """Vertical gradient overlay, transparent at top, colored/opaque at bottom
    (classic Pinterest text-legibility gradient)."""
    gradient = Image.new("RGBA", (1, height), color=0)
    for y in range(height):
        t = y / max(height - 1, 1)
        r = int(top_rgba[0] + (bottom_rgba[0] - top_rgba[0]) * t)
        g = int(top_rgba[1] + (bottom_rgba[1] - top_rgba[1]) * t)
        b = int(top_rgba[2] + (bottom_rgba[2] - top_rgba[2]) * t)
        a = int(top_rgba[3] + (bottom_rgba[3] - top_rgba[3]) * t)
        gradient.putpixel((0, y), (r, g, b, a))
    return gradient.resize((width, height))


# ---------------------------------------------------------------------------
# CORE
# ---------------------------------------------------------------------------

def generate_pin(image_path: Path, title: str, niche: str, out_dir: Path) -> Path:
    if niche not in NICHE_STYLES:
        raise ValueError(f"Unknown niche '{niche}'. Choose from: {list(NICHE_STYLES)}")

    style = NICHE_STYLES[niche]

    base = Image.open(image_path).convert("RGB")
    base = fit_and_crop(base, PIN_WIDTH, PIN_HEIGHT)

    # leichte Kontrast-/Sättigungsanhebung -> Pins stechen im Feed mehr hervor
    base = ImageEnhance.Contrast(base).enhance(1.08)
    base = ImageEnhance.Color(base).enhance(1.12)

    canvas = base.convert("RGBA")

    # Gradient-Overlay unten für Textlesbarkeit
    overlay = make_gradient_overlay(PIN_WIDTH, PIN_HEIGHT, style["overlay_top"], style["overlay_bottom"])
    canvas = Image.alpha_composite(canvas, overlay)

    draw = ImageDraw.Draw(canvas)

    # Titel-Font-Größe grob an Textlänge anpassen
    title_size = 72 if len(title) < 30 else 58 if len(title) < 50 else 46
    title_font = load_font(FONT_PATH_TITLE, FALLBACK_FONT_BOLD, title_size)
    tag_font = load_font(FONT_PATH_BODY, FALLBACK_FONT_REGULAR, 30)

    margin = 60
    max_text_width = PIN_WIDTH - 2 * margin
    lines = wrap_text(draw, title.upper(), title_font, max_text_width)

    line_height = title_size + 12
    text_block_height = len(lines) * line_height
    y = PIN_HEIGHT - margin - text_block_height - 70  # Platz für Watermark-Zeile unten lassen

    # Akzent-Balken über dem Titel
    accent = style["accent"]
    draw.rectangle([margin, y - 30, margin + 90, y - 22], fill=accent)

    for line in lines:
        draw.text((margin, y), line, font=title_font, fill=(255, 255, 255, 255))
        y += line_height

    # Watermark / Branding unten rechts
    watermark = style["watermark"]
    wbbox = draw.textbbox((0, 0), watermark, font=tag_font)
    wm_w = wbbox[2] - wbbox[0]
    draw.text((PIN_WIDTH - margin - wm_w, PIN_HEIGHT - margin), watermark,
               font=tag_font, fill=(255, 255, 255, 200))

    out_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(title) or f"pin-{random.randint(1000,9999)}"
    out_path = out_dir / f"{slug}.jpg"
    canvas.convert("RGB").save(out_path, "JPEG", quality=92)
    return out_path


def build_manifest_row(title, niche, out_path, source_image):
    style = NICHE_STYLES[niche]
    desc_template = random.choice(DESCRIPTION_TEMPLATES[niche])
    description = desc_template.format(title=title)
    return {
        "pin_title": title,
        "niche": niche,
        "board_suggestion": style["board_default"],
        "description": description,
        "image_path": str(out_path),
        "source_image": str(source_image),
        "target_link": "",  # hier später Etsy/Gumroad-Link eintragen
        "status": "Geplant",
        "created": datetime.now().isoformat(timespec="seconds"),
    }


def title_from_filename(path: Path) -> str:
    name = path.stem.replace("_", " ").replace("-", " ")
    return " ".join(w.capitalize() for w in name.split())


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Etherlume Pinterest Pin Generator")
    parser.add_argument("--input", required=True, help="Bilddatei oder Ordner mit Bildern")
    parser.add_argument("--niche", required=True, choices=list(NICHE_STYLES.keys()))
    parser.add_argument("--title", help="Pin-Titel (nur bei Einzelbild; sonst aus Dateinamen abgeleitet)")
    parser.add_argument("--batch", action="store_true", help="Ganzen Ordner verarbeiten")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="Output-Basisordner")
    args = parser.parse_args()

    out_base = Path(args.out)
    pins_dir = out_base / "pins" / args.niche
    manifest_path = out_base / "manifest.csv"
    out_base.mkdir(parents=True, exist_ok=True)

    rows = []
    input_path = Path(args.input)

    if args.batch or input_path.is_dir():
        images = sorted([p for p in input_path.glob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")])
        if not images:
            print(f"Keine Bilder in {input_path} gefunden.")
            return
        for img_path in images:
            title = title_from_filename(img_path)
            out_path = generate_pin(img_path, title, args.niche, pins_dir)
            rows.append(build_manifest_row(title, args.niche, out_path, img_path))
            print(f"✓ {img_path.name} -> {out_path}")
    else:
        title = args.title or title_from_filename(input_path)
        out_path = generate_pin(input_path, title, args.niche, pins_dir)
        rows.append(build_manifest_row(title, args.niche, out_path, input_path))
        print(f"✓ {input_path.name} -> {out_path}")

    # Manifest schreiben (append-fähig, falls Datei schon existiert)
    file_exists = manifest_path.exists()
    with open(manifest_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)

    print(f"\n{len(rows)} Pin(s) erstellt. Manifest: {manifest_path}")


if __name__ == "__main__":
    main()

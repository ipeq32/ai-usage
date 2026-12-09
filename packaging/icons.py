"""Draws ai_usage/icon.svg into the icon files the packages need, in build/icons:
PNGs, a Windows .ico and, on macOS, an .icns."""

import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image  # noqa: E402
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'build/icons'


def draw(renderer, size, margin=0.0):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    inset = size * margin
    renderer.render(painter, QRectF(inset, inset, size - 2 * inset, size - 2 * inset))
    painter.end()
    return image


def main():
    app = QGuiApplication(sys.argv[:1])  # noqa: F841 (Qt needs it for painting)
    renderer = QSvgRenderer(str(ROOT / 'ai_usage/icon.svg'))
    if not renderer.isValid():
        sys.exit('icon.svg could not be read')
    OUT.mkdir(parents=True, exist_ok=True)
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        draw(renderer, size).save(str(OUT / f'{size}.png'))
    sizes = [(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]
    Image.open(OUT / '256.png').save(OUT / 'ai-usage.ico', sizes=sizes)
    if sys.platform == 'darwin':
        # macOS icons leave a margin around the artwork (the system grid uses about 10%)
        iconset = OUT / 'ai-usage.iconset'
        iconset.mkdir(exist_ok=True)
        for base in (16, 32, 128, 256, 512):
            draw(renderer, base, 0.1).save(str(iconset / f'icon_{base}x{base}.png'))
            draw(renderer, base * 2, 0.1).save(str(iconset / f'icon_{base}x{base}@2x.png'))
        subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o', str(OUT / 'ai-usage.icns')], check=True)
    print('icons:', ', '.join(sorted(p.name for p in OUT.iterdir())))


if __name__ == '__main__':
    main()

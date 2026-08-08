"""The app artwork, drawn rather than shipped.

The mark is the one in `frontend/public/favicon.svg` — the same rounded square
and rising arrow the dashboard shows in a browser tab. It is redrawn here with
AppKit instead of being rasterised from that file because macOS has no
dependable SVG rasteriser available to a Python process, and a checked-in set
of PNGs would be one more copy of the logo to keep in step.

Coordinates below are the SVG's own 64x64 viewBox, verbatim. `_context` maps
that space onto the bitmap, flipping the y axis, so the numbers here can be
compared against the SVG line by line.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import AppKit
from Foundation import NSAffineTransform, NSAffineTransformStruct

VIEWBOX = 64.0
CORNER_RADIUS = 16.0
GRADIENT_FROM = (0x6D / 255, 0x8B / 255, 0xFF / 255)
GRADIENT_TO = (0x6D / 255, 0x3F / 255, 0xD8 / 255)
STROKE_WIDTH = 5.5

#: The rising line and the arrow head, as in the SVG's two <path> elements.
ARROW = ((15, 41), (27, 29), (35, 37), (49, 23))
HEAD = ((40, 23), (49, 23), (49, 32))

#: Bounding box of the glyph including its stroke, used to blow it up to fill
#: the menu bar image where there is no rounded square to sit inside.
GLYPH_FILL = 1.52

ICNS_SIZES = (16, 32, 128, 256, 512)


def _bitmap(px: int) -> AppKit.NSBitmapImageRep:
    return AppKit.NSBitmapImageRep.alloc().\
        initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, px, px, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)


def _concat(px: int, scale: float) -> None:
    """Map the SVG viewBox onto a px-square bitmap, y axis flipped.

    `scale` blows the drawing up about the centre of the box, so the same
    coordinates serve both the full icon (1.0) and the menu bar glyph, which
    has no background to leave room for.
    """
    s = px / VIEWBOX
    offset = s * (VIEWBOX / 2) * (1 - scale)
    t = NSAffineTransform.transform()
    t.setTransformStruct_(NSAffineTransformStruct(
        m11=s * scale, m12=0.0, m21=0.0, m22=-s * scale,
        tX=offset, tY=px - offset))
    t.concat()


def _stroke(points, width: float, color) -> None:
    path = AppKit.NSBezierPath.bezierPath()
    path.moveToPoint_(points[0])
    for point in points[1:]:
        path.lineToPoint_(point)
    path.setLineWidth_(width)
    path.setLineCapStyle_(AppKit.NSLineCapStyleRound)
    path.setLineJoinStyle_(AppKit.NSLineJoinStyleRound)
    color.setStroke()
    path.stroke()


def _render(px: int, painter, scale: float = 1.0) -> bytes:
    rep = _bitmap(px)
    ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(ctx)
    ctx.setShouldAntialias_(True)
    _concat(px, scale)
    painter()
    AppKit.NSGraphicsContext.restoreGraphicsState()
    return bytes(rep.representationUsingType_properties_(
        AppKit.NSBitmapImageFileTypePNG, {}))


def _paint_app_icon() -> None:
    box = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        ((0, 0), (VIEWBOX, VIEWBOX)), CORNER_RADIUS, CORNER_RADIUS)
    gradient = AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(
        AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*GRADIENT_FROM, 1.0),
        AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*GRADIENT_TO, 1.0))
    gradient.drawInBezierPath_angle_(box, 45.0)
    white = AppKit.NSColor.whiteColor()
    _stroke(ARROW, STROKE_WIDTH, white)
    _stroke(HEAD, STROKE_WIDTH, white)


def _paint_glyph(alpha: float):
    """The menu bar mark: strokes only, no background.

    Drawn in black with a variable alpha and flagged as a template image, so
    macOS recolours it for the light or dark menu bar and the dimmed variant
    reads as "not running" without needing a second shape.
    """
    def paint() -> None:
        black = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0, 0, 0, alpha)
        _stroke(ARROW, STROKE_WIDTH * 0.82, black)
        _stroke(HEAD, STROKE_WIDTH * 0.82, black)
    return paint


def write_menubar_icons(directory: Path) -> dict[str, Path]:
    """The active and idle status images, at 2x for retina menu bars."""
    directory.mkdir(parents=True, exist_ok=True)
    written = {}
    for name, alpha in (("menubar", 1.0), ("menubar-idle", 0.4)):
        path = directory / f"{name}.png"
        path.write_bytes(_render(44, _paint_glyph(alpha), scale=GLYPH_FILL))
        written[name] = path
    return written


def write_icns(path: Path) -> Path:
    """Build an .icns via iconutil, which wants a populated .iconset first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for size in ICNS_SIZES:
            (iconset / f"icon_{size}x{size}.png").write_bytes(
                _render(size, _paint_app_icon))
            (iconset / f"icon_{size}x{size}@2x.png").write_bytes(
                _render(size * 2, _paint_app_icon))
        subprocess.run(["/usr/bin/iconutil", "-c", "icns",
                        str(iconset), "-o", str(path)], check=True)
    return path


def write_png(path: Path, px: int = 512) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_render(px, _paint_app_icon))
    return path


def dock_image(px: int = 512) -> AppKit.NSImage:
    """The Dock icon, set at runtime rather than read from the bundle.

    `CFBundleIconFile` would be the normal route, but this app's executable is
    a shell script: the framework python re-execs through its own Python.app,
    so `NSBundle.mainBundle()` is org.python.python and the Dock would show
    the Python rocket. Handing AppKit the image directly sidesteps that.
    """
    data = AppKit.NSData.dataWithBytes_length_(
        (png := _render(px, _paint_app_icon)), len(png))
    return AppKit.NSImage.alloc().initWithData_(data)

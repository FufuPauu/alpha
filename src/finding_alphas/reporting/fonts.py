"""Keep names in their original script when generating research dossiers."""

from functools import lru_cache
from html import escape
from itertools import groupby
from pathlib import Path
import os

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont, TTFError


@lru_cache(maxsize=1)
def embedded_fonts() -> tuple[TTFont, ...]:
    """Load installed TrueType fonts and subset the used glyphs when writing a PDF."""
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    linux = Path("/usr/share/fonts/truetype")
    paths = (windows/"ARIALUNI.ttf", windows/"msyh.ttc", windows/"malgun.ttf",
             linux/"wqy/wqy-zenhei.ttc", linux/"dejavu/DejaVuSans.ttf")
    fonts = []
    for index, path in enumerate(paths):
        if path.is_file():
            try:
                font = TTFont(f"DossierUnicode{index}",str(path))
            except (TTFError, OSError):
                continue
            pdfmetrics.registerFont(font)
            fonts.append(font)
    return tuple(fonts)


def font_for(character: str) -> str | None:
    """Select a font with the original glyph for characters outside WinAnsi."""
    try:
        character.encode("cp1252")
        return None
    except UnicodeEncodeError:
        codepoint = ord(character)
    for font in embedded_fonts():
        if font.face.charToGlyph.get(codepoint):
            return font.fontName
    if 0x3040 <= codepoint <= 0x30ff:
        fallback = "HeiseiMin-W3"
    elif 0xac00 <= codepoint <= 0xd7af:
        fallback = "HYSMyeongJo-Medium"
    elif 0x3400 <= codepoint <= 0x9fff:
        fallback = "STSong-Light"
    else:
        return None
    if fallback not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(fallback))
    return fallback


def paragraph_markup(value: str) -> str:
    """Escape untrusted text and mark only the runs that need a fallback font."""
    return "".join(f'<font name="{font}">{escape("".join(run))}</font>' if font else escape("".join(run))
                   for font, run in groupby(value,font_for)).replace("\n","<br/>")

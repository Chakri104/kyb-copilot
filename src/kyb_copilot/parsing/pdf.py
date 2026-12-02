"""Render PDF pages to images for OCR.

PDFium (via pypdfium2) is not thread-safe, so all rendering goes through one lock;
the slow part (the OCR API call) still runs concurrently.
"""

import asyncio
import io
from dataclasses import dataclass

import pypdfium2 as pdfium

# Share of dark pixels below which a page counts as blank. The faintest real page in
# Tesco's 236-page report has 0.9% ink, so 0.1% leaves a wide safety margin.
BLANK_INK_RATIO = 0.001
RENDER_SCALE = 2.0  # 144 dpi: small table figures stay legible


@dataclass(frozen=True)
class RenderedPage:
    page_number: int  # 1-based
    png: bytes
    ink_ratio: float

    @property
    def is_blank(self) -> bool:
        return self.ink_ratio < BLANK_INK_RATIO


class PdfRenderer:
    def __init__(self, data: bytes, scale: float = RENDER_SCALE) -> None:
        self._pdf = pdfium.PdfDocument(data)
        self._scale = scale
        self._lock = asyncio.Lock()

    @property
    def page_count(self) -> int:
        return len(self._pdf)

    def _render(self, page_number: int) -> RenderedPage:
        image = self._pdf[page_number - 1].render(scale=self._scale).to_pil()
        gray = image.convert("L")
        dark = sum(gray.histogram()[:128])
        buf = io.BytesIO()
        gray.save(buf, format="PNG", optimize=True)  # greyscale: smaller, same legibility
        return RenderedPage(page_number, buf.getvalue(), dark / (gray.width * gray.height))

    async def render(self, page_number: int) -> RenderedPage:
        async with self._lock:
            return await asyncio.to_thread(self._render, page_number)

    def close(self) -> None:
        self._pdf.close()

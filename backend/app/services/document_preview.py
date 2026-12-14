import io
import tempfile
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageOps


def raster_preview(source: Path) -> tuple[Path, str]:
    target = None
    try:
        with Image.open(source) as image:
            multiple = getattr(image, "n_frames", 1) > 1
            with tempfile.NamedTemporaryFile(suffix=".pdf" if multiple else ".png", delete=False) as handle:
                target = Path(handle.name)
            if not multiple:
                with ImageOps.exif_transpose(image) as oriented:
                    with oriented.convert("RGBA") as frame:
                        frame.save(target, format="PNG")
                return target, "image/png"
            with fitz.open() as pdf:
                for index in range(image.n_frames):
                    image.seek(index)
                    with ImageOps.exif_transpose(image) as oriented:
                        with oriented.convert("RGB") as frame:
                            buffer = io.BytesIO()
                            frame.save(buffer, format="PNG")
                            page = pdf.new_page(width=frame.width, height=frame.height)
                            page.insert_image(page.rect, stream=buffer.getvalue())
                pdf.save(target, deflate=True)
            return target, "application/pdf"
    except BaseException:
        if target is not None:
            target.unlink(missing_ok=True)
        raise

"""OCR for scanned PDF pages and photos (price lists, flyers, menus)."""

import base64
import io
import shutil
from dataclasses import dataclass
from typing import Protocol

import httpx
from PIL import Image, ImageOps

from ..config import get_settings


class OcrUnavailable(Exception):
    pass


@dataclass
class OcrResult:
    text: str
    confidence: float | None  # 0-100 (Tesseract mean word confidence); None when the provider has no score


class OcrEngine(Protocol):
    name: str

    def recognize(self, image: Image.Image) -> OcrResult: ...


def preprocess(image: Image.Image) -> Image.Image:
    """Grayscale + auto-contrast; small images are upscaled (Tesseract likes ~300 DPI glyph sizes)."""
    img = ImageOps.exif_transpose(image).convert("L")
    if max(img.size) < 1500:
        factor = 1500 / max(img.size)
        img = img.resize((int(img.width * factor), int(img.height * factor)), Image.LANCZOS)
    return ImageOps.autocontrast(img)


class TesseractOCR:
    name = "tesseract"

    def __init__(self, languages: str):
        if shutil.which("tesseract") is None:
            raise OcrUnavailable("Tesseract no está instalado (apt install tesseract-ocr tesseract-ocr-spa)")
        self.languages = languages

    def recognize(self, image: Image.Image) -> OcrResult:
        import pytesseract

        data = pytesseract.image_to_data(
            preprocess(image), lang=self.languages, config="--psm 3", output_type=pytesseract.Output.DICT
        )
        lines: dict[tuple, list[str]] = {}
        confs: list[float] = []
        for i, word in enumerate(data["text"]):
            word = (word or "").strip()
            conf = float(data["conf"][i])
            if not word or conf < 0:
                continue
            key = (data["page_num"][i], data["block_num"][i], data["par_num"][i], data["line_num"][i])
            lines.setdefault(key, []).append(word)
            confs.append(conf)
        text, prev_par = [], None
        for key in sorted(lines):
            if prev_par is not None and key[:3] != prev_par:
                text.append("")  # paragraph break -> helps chunking
            text.append(" ".join(lines[key]))
            prev_par = key[:3]
        return OcrResult("\n".join(text).strip(), round(sum(confs) / len(confs), 1) if confs else None)


class NimVisionOCR:
    """Transcription with a vision-language model on NVIDIA NIM (OpenAI-compatible chat API)."""

    name = "nim_vision"
    PROMPT = (
        "Transcribe exactamente todo el texto de la imagen, en su idioma original. Conserva el orden de lectura "
        "y una línea por fila de tabla (separa columnas con ' | '). No agregues comentarios."
    )

    def __init__(self) -> None:
        s = get_settings()
        if not s.nvidia_api_key:
            raise OcrUnavailable("NVIDIA_API_KEY es necesario para OCR_PROVIDER=nim_vision")
        self.url = f"{s.nvidia_base_url.rstrip('/')}/chat/completions"
        self.key, self.model = s.nvidia_api_key, s.ocr_vision_model

    def recognize(self, image: Image.Image) -> OcrResult:
        buf = io.BytesIO()
        img = image.convert("RGB")
        img.thumbnail((1600, 1600))
        img.save(buf, format="JPEG", quality=90)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        r = httpx.post(
            self.url,
            timeout=120,
            headers={"Authorization": f"Bearer {self.key}"},
            json={
                "model": self.model,
                "temperature": 0,
                "max_tokens": 2048,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": self.PROMPT},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
            },
        )
        if r.status_code >= 400:
            raise OcrUnavailable(f"NIM vision HTTP {r.status_code}: {r.text[:200]}")
        return OcrResult((r.json()["choices"][0]["message"]["content"] or "").strip(), None)


def get_ocr() -> OcrEngine | None:
    s = get_settings()
    if s.ocr_provider == "tesseract":
        return TesseractOCR(s.ocr_languages)
    if s.ocr_provider == "nim_vision":
        return NimVisionOCR()
    return None

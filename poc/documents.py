from base64 import b64decode, b64encode
from contextlib import closing
import os
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.etree import ElementTree
from zipfile import ZipFile

import pypdfium2 as pdfium
from openpyxl import load_workbook
from PIL import Image


MAX_FILE = 8 * 1024 * 1024
MAX_PDF_PAGES = 6
MAX_CELLS = 40000
PDF_LOCK = Lock()


@dataclass
class Document:
    sources: dict
    images: dict

    def parts(self):
        parts = []
        if self.sources:
            text = "\n\n".join(f"{location}\n{content}" for location, content in self.sources.items())
            text = redact(text)
            if len(text) > 160_000:
                raise ValueError("A kinyert szöveg túl hosszú a feldolgozáshoz.")
            parts.append({"type": "text", "text": text})
        for location, image in self.images.items():
            encoded = b64encode(image).decode("ascii")
            parts.extend([
                {"type": "text", "text": f"A következő kép forrásazonosítója: {location}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
            ])
        return parts


REDACTIONS = [
    (re.compile(r"\b\d{8}-\d-\d{2}\b"), "[adószám]"),
    (re.compile(r"\b\d{8}-\d{8}(?:-\d{8})?\b"), "[bankszámla]"),
    (re.compile(r"\bHU\d{2}(?: ?\d{4}){6}\b"), "[IBAN]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[e-mail]"),
    (re.compile(r"(?:\+36|06)[ -/]?\d{1,2}[ -/]?\d{3}[ -]?\d{3,4}"), "[telefon]"),
    (re.compile(r"^((?:Vevő|Ügyfél|Megrendelő|Név|Munkavállaló)\s*:?\s*)[^\n]+", re.M | re.I), r"\1[kitakarva]"),
]


def redact(text):
    """Személyes és azonosító adatok kitakarása, mielőtt szöveg kerül a modellhez (MODEL_REDACT=0 kikapcsolja)."""
    if os.getenv("MODEL_REDACT", "1") == "0":
        return text
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def as_jpeg(image):
    image.thumbnail((1800, 1800))
    buffer = BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=89)
    return buffer.getvalue()


def read_pdf(data, *, pages_as_images=False):
    sources, images = {}, {}
    with PDF_LOCK, closing(pdfium.PdfDocument(data)) as pdf:
        if not 1 <= len(pdf) <= MAX_PDF_PAGES:
            raise ValueError(f"Az alkalmazás dokumentumonként legfeljebb {MAX_PDF_PAGES} PDF-oldalt dolgoz fel.")
        for index in range(len(pdf)):
            location = f"oldal:{index + 1}"
            with closing(pdf[index]) as page:
                original = ""
                if not pages_as_images:
                    with closing(page.get_textpage()) as textpage:
                        original = textpage.get_text_bounded().strip()
                if len(original) >= 100:
                    sources[location] = original
                else:
                    with closing(page.render(scale=min(2.2, 1800 / max(page.get_size())))) as bitmap:
                        images[location] = as_jpeg(bitmap.to_pil())
    return Document(sources, images)


def read_excel(data):
    with ZipFile(BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 35 * 1024 * 1024:
            raise ValueError("Az Excel kibontott mérete túl nagy.")
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    sources = {}
    try:
        for sheet in workbook:
            for index, row in enumerate(sheet.iter_rows(), 1):
                if index > 2000 or len(row) > 60:
                    raise ValueError("Az alkalmazás munkalaponként legfeljebb 2000 sort és 60 oszlopot kezel.")
                for cell in row:
                    if cell.value is not None:
                        if len(sources) >= MAX_CELLS:
                            raise ValueError("Az Excel túl sok kitöltött cellát tartalmaz.")
                        sources[f"{sheet.title}!{cell.coordinate}"] = str(cell.value)
    finally:
        workbook.close()
    if not sources:
        raise ValueError("Az Excelben nincs beolvasható adat.")
    return Document(sources, {})


def read_nav_xml(data):
    def parse(payload):
        if len(payload) > 5 * 1024 * 1024 or b'<!DOCTYPE' in payload or b'<!ENTITY' in payload:
            raise ValueError('Nem támogatott XML.')
        root = ElementTree.fromstring(payload)
        for element in root.iter():
            element.tag = element.tag.split('}')[-1]
        return root

    root = parse(data)
    encoded = root.findtext('.//invoiceData')
    return parse(b64decode(encoded)) if encoded and encoded.strip() else root


def load_document(filename, data, *, llm_only=False):
    if not data or len(data) > MAX_FILE:
        raise ValueError("A fájl üres, vagy nagyobb 8 MB-nál.")
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return read_pdf(data, pages_as_images=llm_only)
    if suffix == ".xlsx":
        return read_excel(data)
    if llm_only and suffix == ".xml":
        return Document({"XML": ElementTree.tostring(read_nav_xml(data), encoding="unicode")}, {})
    if llm_only and suffix == ".json":
        return Document({"JSON": data.decode("utf-8-sig")}, {})
    if suffix in (".jpg", ".jpeg", ".png"):
        with Image.open(BytesIO(data)) as image:
            return Document({}, {"oldal:1": as_jpeg(image)})
    raise ValueError("Válassz PDF, JPG, PNG vagy XLSX fájlt.")

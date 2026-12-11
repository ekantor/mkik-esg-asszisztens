from base64 import b64encode
from decimal import Decimal
import os
from pathlib import Path
import re
from zipfile import BadZipFile

from flask import Flask, jsonify, render_template, request
from openpyxl.utils.exceptions import InvalidFileException
from PIL import Image
from pypdfium2 import PdfiumError

from .documents import MAX_FILE, load_document
from .fuel_check import check_fuel, printed_number
from .model import ChatModel, ModelError


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "versenyanyag" / "MKIK_ESG_versenyzoi_csomag"
SAMPLE_ROOT = Path(os.getenv("SAMPLE_DIR", PACKAGE / "mintacegek"))
SAMPLES = {
    "aram": (
        "Villanyszámla",
        "01_Kovaszos_Kenyer_Kft/szamlak/villamos_energia/2025-01_villamos_energia_szamla.pdf",
    ),
    "foldgaz": (
        "Helyesbítő gázszámla",
        "01_Kovaszos_Kenyer_Kft/szamlak/foldgaz/2025-03_foldgaz_HELYESBITO_szamla.pdf",
    ),
    "szkennelt": (
        "Szkennelt üzemanyag-kivonat · 1. oldal",
        "03_Tiszaut_Trans_Kft/szamlak/uzemanyag/"
        "2025-08_uzemanyagkartya_kivonat_SZKENNELT_1.oldal.jpg",
    ),
    "excel": (
        "Napelemtermelés (Excel)",
        "02_Precizfem_Kft/egyeb/napelem_termeles_2025.xlsx",
    ),
}


def compact(text):
    return "".join(text.split()).replace("−", "-")


def annotate_sources(result, document):
    for item in result["tetelek"]:
        place = item["forrashely"]
        source = document.sources.get(place, "")
        quote = compact(item["idezet"])
        printed = compact(item["mennyiseg"])
        found = bool(source and quote and printed and quote in compact(source)
                     and re.search(r"(?<![0-9])" + re.escape(printed) + r"(?![0-9])", quote))
        item["forras_allapota"] = (
            "megtalálható a forrás szövegében" if found else
            "forráskép · ellenőrizendő" if place in document.images else
            "forrásrészlet nem igazolt"
        )

        item["fuel_check"] = check_fuel(item, document.images)
        item["kwh"] = None
        if (not found and place not in document.images) or item["szerep"] != "elszamolt_fogyasztas":
            continue
        amount = printed_number(item["mennyiseg"])
        if amount is None:
            continue
        unit = (item["egyseg"] or "").strip().casefold()
        if unit == "kwh":
            item["kwh"] = format(amount, "f")
        elif result["tipus"] == "foldgaz" and unit == "mj":
            item["kwh"] = format(amount / Decimal("3.6"), "f")
        elif result["tipus"] == "tavho" and unit == "gj":
            item["kwh"] = format(amount * Decimal("277.78"), "f")
    return result


@app.get("/dokumentum")
def index():
    model = ChatModel()
    return render_template("index.html", model=model.model, host=model.hostname,
                           samples=SAMPLES, models=model.options, ready=model.ready, local=model.local)


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error="A feltöltéshez tartozó kérés meghaladja a 80 MB-os korlátot."), 413


@app.post("/interpret")
def interpret():
    try:
        if request.headers.get("X-MKIK-Interpret") != "1":
            return jsonify(error="A feldolgozást az alkalmazás felületéről indítsd."), 400
        model = ChatModel().select(request.form.get("model"))
        sample = SAMPLES.get(request.form.get("sample", ""))
        upload = request.files.get("document")
        if upload and upload.filename:
            filename, data = upload.filename, upload.read(MAX_FILE + 1)
        elif sample:
            path = SAMPLE_ROOT / sample[1]
            filename, data = path.name, path.read_bytes()
        else:
            raise ValueError("Válassz mintát vagy tölts fel egy dokumentumot.")
        document = load_document(filename, data)
        result, usage = model.interpret(document)
        return jsonify(filename=Path(filename).name, model=model.model, usage=usage,
                       result=annotate_sources(result, document),
                       sources=document.sources,
                       source_images={place: b64encode(image).decode("ascii")
                                      for place, image in document.images.items()})
    except ModelError as error:
        return jsonify(error=str(error)), 502
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except (OSError, BadZipFile, InvalidFileException, PdfiumError, Image.DecompressionBombError):
        return jsonify(error="A dokumentum nem olvasható ebben a formátumban."), 400


from .company_web import site
app.register_blueprint(site)

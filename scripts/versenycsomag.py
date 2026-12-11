"""A rögzített szervezői csomag futtatáshoz szükséges fájljainak telepítése."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1] / "versenyanyag"
URL = "https://hackx.hu/letoltes.php?k=versenyzoi"
SHA256 = "5e44a9a27b84f6b21bd5ec13f8bb483af9cb0156465651669bfd1754af379195"


def install():
    local = ROOT / "versenyzoi.zip"
    if local.is_file():
        data = local.read_bytes()
    else:
        with urlopen(URL, timeout=60) as response:
            data = response.read(10 * 1024**2)
    if sha256(data).hexdigest() != SHA256:
        raise SystemExit("A csomag eltér a 2026-os verseny ellenőrzött kiadásától.")
    with ZipFile(BytesIO(data)) as archive:
        for member in archive.infolist():
            parts = Path(member.filename).parts
            if (len(parts) >= 3 and parts[0] == "MKIK_ESG_versenyzoi_csomag"
                    and parts[1] in {"mintacegek", "tamogato_anyagok", "kimeneti_formatum"}
                    and parts[-1] != "tulajdonosi_valaszok.md"):
                archive.extract(member, ROOT)


if __name__ == "__main__":
    install()

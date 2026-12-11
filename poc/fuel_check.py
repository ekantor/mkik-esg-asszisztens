"""Cross-check separately transcribed amounts from scanned fuel receipts."""
from decimal import Decimal
import re


def printed_number(text):
    if not isinstance(text, str):
        return None
    value = text.strip().replace('\xa0', ' ').replace('\u202f', ' ')
    if not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?: [0-9]{3})+)(?:[.,][0-9]+)?', value):
        return None
    return Decimal(value.replace(' ', '').replace(',', '.'))


def check_fuel(row, images):
    if not images or row['szerep'] != 'uzemanyag_tetel':
        return None
    place = row['forrashely']
    page = place if place in images else None
    liters = printed_number(row['mennyiseg'])
    price = printed_number(row.get('egysegar_brutto_ft'))
    total = printed_number(row.get('sorosszeg_brutto_ft'))

    def hu(value):
        return format(value, 'f').replace('.', ',')

    if not page or (row['egyseg'] or '').strip().lower() not in ('l','liter') or None in (liters, price, total):
        status = 'missing'
        message = 'A számtani ellenőrzéshez olvasható oldalszám, liter, bruttó egységár és bruttó sorösszeg szükséges.'
    else:
        expected = liters * price
        diff = abs(expected - total)
        # Card statements show liters and Ft/l to hundredths and the line total in whole Ft.
        # Finer printed decimals reduce the corresponding rounding interval.
        half_liter = Decimal(1).scaleb(min(-2, liters.as_tuple().exponent)) / 2
        half_price = Decimal(1).scaleb(min(-2, price.as_tuple().exponent)) / 2
        tolerance = Decimal('0.5') + abs(liters)*half_price + abs(price)*half_liter + half_liter*half_price
        status = 'match' if diff <= tolerance else 'mismatch'
        message = (f'{hu(liters)} l × {hu(price)} Ft/l = {hu(expected)} Ft. '
                   f'A kivonaton {hu(total)} Ft szerepel. Eltérés {hu(diff)} Ft '
                   f'(kerekítési határ ≈ {hu(tolerance.quantize(Decimal("0.01")))} Ft).')
    return dict(status=status, message=message, quote=row['idezet'], page=page)

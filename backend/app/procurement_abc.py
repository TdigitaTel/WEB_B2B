"""Clasificación ABC por consumo neto del periodo para toda la empresa."""
from collections import defaultdict
from decimal import Decimal
from itertools import groupby

from .replenishment_source import CALCULATION_DELEGATIONS


def rank(values):
    """Los empates reciben la misma clase; el grupo usa el acumulado previo."""
    positive = [(sku, amount) for sku, amount in values.items() if amount > 0]
    total = sum((amount for _,amount in positive), Decimal(0))
    if not total:
        return {}
    result = {}
    accumulated = Decimal(0)
    for amount, group in groupby(sorted(positive, key=lambda item:(-item[1],item[0])), key=lambda item:item[1]):
        rows = list(group)
        category = 'A' if accumulated < total * Decimal('.80') else 'B' if accumulated < total * Decimal('.95') else 'C'
        for sku,_ in rows:
            result[sku] = category
        accumulated += amount * len(rows)
    return result


def classifications(sales):
    """Consolida netos por artículo y delegación antes de limitar negativos a cero."""
    by_branch = defaultdict(lambda:defaultdict(Decimal))
    company = defaultdict(Decimal)
    for row in sales:
        sku=str(row['sku']).strip()
        if not sku:
            continue
        branch=str(row.get('delegation') or '').strip()
        amount=Decimal(str(row['consumption']))
        if not amount.is_finite():
            raise ValueError('EXIT devolvió un consumo no válido para ABC')
        company[sku]+=amount
        by_branch[branch][sku]+=amount
    return {'company':rank(company), 'delegations':{branch:rank(by_branch[branch]) for branch in CALCULATION_DELEGATIONS}}

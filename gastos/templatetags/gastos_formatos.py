from decimal import Decimal

from django import template


register = template.Library()


@register.filter
def mxn(centavos):
    return f"${Decimal(centavos) / 100:,.2f}"


@register.filter
def decimal_mxn(centavos):
    return f"{Decimal(centavos) / 100:.2f}"

from decimal import Decimal

from django import template


register = template.Library()


@register.filter
def mxn(centavos):
    return f"${Decimal(centavos) / 100:,.2f}"


@register.filter
def mxn_signo(centavos):
    signo = "−" if centavos < 0 else "+" if centavos > 0 else ""
    return signo + mxn(abs(centavos))


@register.filter
def decimal_mxn(centavos):
    return f"{Decimal(centavos) / 100:.2f}"

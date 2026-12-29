from django.db import migrations


def recompute(apps, schema_editor):
    """Re-evaluate early-payment discounts after correcting the 2.5% deadline.

    The 2.5% deadline had been set to 15 Oct 2027 by mistake instead of the
    communicated cut-off of 31 Oct 2026, so stands paid after that date were
    wrongly granted the 2.5% discount. Replaying evaluation, line pricing and
    invoice refresh reverses those discounts and restores the correct balances.
    """
    from invoices.models import Invoice
    from invoices.views import (
        evaluate_invoice_discounts, reprice_invoice_lines, refresh_invoice,
    )
    for inv in Invoice.objects.all():
        try:
            evaluate_invoice_discounts(inv)
            reprice_invoice_lines(inv)
            refresh_invoice(inv)
        except Exception:
            # Never block a deploy on a single problematic invoice; the invoice
            # will be recomputed next time it is opened in the ERP.
            pass


class Migration(migrations.Migration):

    dependencies = [
        ('invoices', '0022_invoice_discount_fixed_amount_invoice_discount_type_and_more'),
    ]

    operations = [
        migrations.RunPython(recompute, migrations.RunPython.noop),
    ]

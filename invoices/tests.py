import datetime
from decimal import Decimal

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone

from events.models import Venue, Event, Zone, Stall
from bookings.models import Booking
from invoices.models import Invoice, Payment
from invoices.views import (
    ensure_booking_invoice, evaluate_invoice_discounts, refresh_invoice,
)

User = get_user_model()


class PaymentStandAllocationTests(TestCase):
    """A payment made for one stand must be reflected on THAT stand, not on
    whichever stand happens to be billed first on the consolidated invoice."""

    def setUp(self):
        self.venue = Venue.objects.create(
            name='Test Venue', address='1 Test Rd',
            width_meters=100, length_meters=80,
        )
        self.event = Event.objects.create(
            name='Allocation Event', venue=self.venue,
            start_date='2026-12-01', end_date='2026-12-31',
            status='published', booking_open=True, is_public=True,
            vat_rate=Decimal('0.00'),
        )
        self.zone = Zone.objects.create(
            event=self.event, name='Hall 1', zone_type='exhibition',
            color='#5B2C6F', is_bookable=True,
        )
        self.exhibitor = User.objects.create_user(
            username='alloc_exhibitor', email='alloc@test.com',
            password='pass12345', user_type='exhibitor',
            company_name='Allocation Co',
        )

        self.bookings = []
        self.invoice = None
        for i, name in enumerate(['S1', 'S2', 'S3'], start=1):
            stall = Stall.objects.create(
                event=self.event, zone=self.zone, name=name,
                status='available', width=3000, height=3000,
                size_sqm=9, base_price=Decimal('3000.00'),
            )
            booking = Booking.objects.create(
                booking_reference=f'ALLOC-{i}',
                event=self.event, exhibitor=self.exhibitor, stall=stall,
                stall_price=Decimal('3000.00'),
                electricity_deposit=Decimal('500.00'),
                subtotal=Decimal('3500.00'),
                total_amount=Decimal('3500.00'),
                balance_due=Decimal('3500.00'),
                requires_power=True,
                status='pending', payment_status='unpaid',
            )
            inv, _ = ensure_booking_invoice(booking)
            self.invoice = inv
            self.bookings.append(booking)

    def _paid(self):
        for b in self.bookings:
            b.refresh_from_db()
        return {b.booking_reference: b.amount_paid for b in self.bookings}

    def test_payment_tagged_to_later_stand_lands_on_that_stand(self):
        """Pay stand 3 in full -> only stand 3 should show as paid."""
        target = self.bookings[2]  # S3 (last line)
        Payment.objects.create(
            invoice=self.invoice, booking=target,
            amount=Decimal('3500.00'), payment_method='eft',
            status='verified', verified_by=self.exhibitor,
        )
        refresh_invoice(self.invoice)

        paid = self._paid()
        self.assertEqual(paid['ALLOC-3'], Decimal('3500.00'))
        self.assertEqual(paid['ALLOC-1'], Decimal('0'))
        self.assertEqual(paid['ALLOC-2'], Decimal('0'))

    def test_full_invoice_payment_tagged_to_one_stand_settles_all_stands(self):
        """An over-payment on one stand spills to the exhibitor's other stands."""
        Payment.objects.create(
            invoice=self.invoice, booking=self.bookings[0],
            amount=Decimal('10500.00'), payment_method='eft',
            status='verified', verified_by=self.exhibitor,
        )
        refresh_invoice(self.invoice)

        paid = self._paid()
        self.assertEqual(paid['ALLOC-1'], Decimal('3500.00'))
        self.assertEqual(paid['ALLOC-2'], Decimal('3500.00'))
        self.assertEqual(paid['ALLOC-3'], Decimal('3500.00'))

    def test_untagged_payment_spreads_in_line_order(self):
        """Legacy payments with no stand tag are still spread across stands."""
        Payment.objects.create(
            invoice=self.invoice, booking=None,
            amount=Decimal('3500.00'), payment_method='eft',
            status='verified', verified_by=self.exhibitor,
        )
        refresh_invoice(self.invoice)

        paid = self._paid()
        self.assertEqual(paid['ALLOC-1'], Decimal('3500.00'))
        self.assertEqual(paid['ALLOC-2'], Decimal('0'))
        self.assertEqual(paid['ALLOC-3'], Decimal('0'))


class EarlyPaymentDiscountDeadlineTests(TestCase):
    """The 2.5% early-payment discount closes on 31 Oct 2026 (+5 day grace)."""

    def setUp(self):
        self.venue = Venue.objects.create(
            name='Deadline Venue', address='1 Test Rd',
            width_meters=100, length_meters=80,
        )
        self.event = Event.objects.create(
            name='Deadline Event', venue=self.venue,
            start_date='2026-12-24', end_date='2027-01-03',
            status='published', booking_open=True, is_public=True,
            vat_rate=Decimal('0.00'),
        )
        self.zone = Zone.objects.create(
            event=self.event, name='Hall 1', zone_type='exhibition',
            color='#5B2C6F', is_bookable=True,
        )
        self.exhibitor = User.objects.create_user(
            username='deadline_exhibitor', email='deadline@test.com',
            password='pass12345', user_type='exhibitor',
            company_name='Deadline Co',
        )
        self.stall = Stall.objects.create(
            event=self.event, zone=self.zone, name='D1',
            status='available', width=3000, height=3000,
            size_sqm=9, base_price=Decimal('10000.00'),
        )
        self.booking = Booking.objects.create(
            booking_reference='DEADLINE-1',
            event=self.event, exhibitor=self.exhibitor, stall=self.stall,
            stall_price=Decimal('10000.00'),
            electricity_deposit=Decimal('0.00'),
            subtotal=Decimal('10000.00'),
            total_amount=Decimal('10000.00'),
            balance_due=Decimal('10000.00'),
            requires_power=False,
            status='pending', payment_status='unpaid',
        )
        self.invoice, _ = ensure_booking_invoice(self.booking)

    def _pay_on(self, day):
        payment = Payment.objects.create(
            invoice=self.invoice, booking=self.booking,
            amount=Decimal('10000.00'), payment_method='eft',
            status='verified', verified_by=self.exhibitor,
        )
        payment.payment_date = timezone.make_aware(datetime.datetime.combine(day, datetime.time(12, 0)))
        payment.save(update_fields=['payment_date'])
        evaluate_invoice_discounts(self.invoice)
        self.booking.refresh_from_db()

    def test_full_payment_on_cutoff_gets_2_5_percent(self):
        self._pay_on(datetime.date(2026, 10, 31))
        self.assertEqual(self.booking.early_payment_tier, '2.5')
        self.assertEqual(self.booking.early_payment_discount, Decimal('250.00'))

    def test_full_payment_after_cutoff_and_grace_gets_no_discount(self):
        self._pay_on(datetime.date(2026, 11, 6))
        self.assertEqual(self.booking.early_payment_tier, '')
        self.assertEqual(self.booking.early_payment_discount, Decimal('0'))

    def test_full_payment_in_september_gets_5_percent(self):
        self._pay_on(datetime.date(2026, 9, 30))
        self.assertEqual(self.booking.early_payment_tier, '5')
        self.assertEqual(self.booking.early_payment_discount, Decimal('500.00'))

# Support note: promo codes

**Status:** FIRST1 (Hobby free for 1 month) and EARLY3 (Hobby free for 3 months) expired on 1 Jan 2027 01:29 IST
(31 Dec 2026 23:59 UTC+4) and are no longer advertised. Stripe rejects them after that time. No promo code is
currently advertised. History: `docs/billing-promos.md`.

**"FIRST1 / EARLY3 doesn't work":** expected after expiry. Don't extend or recreate them from support; ask the owner.

**"My code doesn't work":**
1. `GET /v1/admin/promos`: is the code still active, with uses remaining and not expired?
2. `GET /v1/admin/accounts/{id}/promo-eligibility`: `eligible_first_time_codes: false` means the account has paid
   through Stripe before (`stripe_paid_charges` / `stripe_paid_invoices` / `local_paid_sessions`), so Stripe rejects it. That's by design.
3. Is the customer subscribing to Hobby? The codes give nothing on Pro or on top-ups.

**Don't:** create, edit or extend codes in Stripe from support. Ask the owner. Don't hand out a code to an existing payer
as a workaround. Offer a credit adjustment through the owner dashboard instead, if the owner approves.

# Commercial and Onboarding Layer: Pricing, Payments, Trial, Setup Wizard, First-Run, Trust, Offboarding (Nigeria, Dec 2026)

Scope note: this covers the money-and-onboarding surface a Nigerian SMB touches *without a sales call*. Tenant provisioning mechanics (DB-per-tenant, Redis namespaces, job isolation) are another researcher's scope; here I only specify the **states and hand-off points** the commercial layer must expose to provisioning.

---

## Pricing for Nigerian HR/payroll/accounting SaaS in 2026 — what the market actually charges, and which model converts

### Takeaway
The Nigerian market has bifurcated: incumbents (SeamlessHR, PaidHR, Workpay) have all moved to **quote-only, sales-gated pricing with a 20-employee floor**, while the self-serve challengers compete at **₦500–₦3,000 per employee per month or a ₦5,000–₦12,000 flat floor**. Published NGN pricing is itself the differentiator — every competitor review I found names "quote only" as the buyer's biggest complaint. Paroll should publish NGN prices, use **tiered-flat-with-included-seats plus PEPM overage** (not pure PEPM), and never charge a self-serve onboarding fee.

### Cited Findings

**Incumbents: quote-only, sales-gated**
- SeamlessHR's pricing page lists Lite / Core / Advantage / Custom with **no figure at any tier**; it says "Get a personalised quote for the solutions you need" — [SeamlessHR](https://seamlesshr.com/pricing); corroborated as "no price on any plan" by a competitor teardown dated 16 Nov 2026 — [Avant One comparison](https://www.avantone.io/compare/seamlesshr)
- SeamlessHR plan gating is real, not cosmetic: payroll+leave in Lite; performance and expense claims only from Core; **time & attendance, disciplinary and exit/off-boarding only in Advantage** — [SeamlessHR pricing](https://seamlesshr.com/pricing)
- SeamlessHR's last *published* numbers are from 2022: **₦2,000/employee/month (Pro), ₦3,000/employee/month (Premium), plus a one-time onboarding and implementation fee that varied with team size and modules**, and a 20-employee minimum — [Techpoint Africa, Sep 2022](https://techpoint.africa/insight/hr-solutions-nigeria-2022-nigeria/). Current plan names differ; treat as history.
- PaidHR: Standard is **20–100 employees**, Enterprise 100+, Custom above; all quote-only — [PaidHR pricing](https://www.paidhr.com/pricing). A Jan 2025 third-party write-up lists **Flex ₦600/employee/month (payroll only), Standard ₦3,000/employee/month** — [Cloudenly, 15 Jan 2025](https://cloudenly.com/blog/top-7-payroll-software-solutions-in-nigeria-payroll-software-comparison) — but PaidHR's own pricing page no longer shows either number, and its 2024 post says it **eliminated upfront implementation costs and subscription fees, charging only when payroll is disbursed** — [PaidHR blog](https://www.paidhr.com/blog/paidhr-pricing). PaidHR also charges **3% of remittance + ₦2,000 per processed payment** on the payout rail per the 2025 write-up (same Cloudenly source).
- Workpay publishes only per-unit starting prices: **payroll+HR from $5/employee/month, outsourced payroll from $25, EOR from $299–$320/employee/month, contractors $40–$60** — [Workpay pricing](https://www.myworkpay.com/pricing); [hr.software review](https://www.hr.software/reviews/workpay)

**Self-serve / published-NGN challengers (the real price floor)**
- SoftSuite publishes **₦3,000/employee (Business Lite) and ₦5,000/employee (Business Enterprise)**, billing period not stated — [SoftSuite pricing](https://softsuite.com/pricing); [Rople teardown, 17 Nov 2026](https://rople.app/blog/hr-software-for-small-business-in-nigeria)
- Bento: **₦100 per employee per month** flat (CEO's own figure, Jan 2025), down from an earlier **₦2,000/month + ₦150–₦175/employee** — [TechCabal, 27 Jan 2025](https://techcabal.com/2025/01/27/bento-africa-investigation/); earlier rates via [Techpoint 2022](https://techpoint.africa/insight/hr-solutions-nigeria-2022-nigeria/)
- WadataHR (vendor's own comparison, declared non-neutral): **free up to 5 staff, then ₦2,000 per active staff/month, minimum ₦12,000** — [WadataHR, 20 Oct 2026](https://www.wadatahr.com/best-payroll-software-nigeria)
- HRPayHub: **from ₦499 per user/month billed yearly, minimum 5 users** — same WadataHR source
- PrimePayroll: **₦5,000/month flat for 1–10 staff, 30-day trial** — same source
- SalarioPay: **₦1,500–₦4,000 per employee/month**, free up to ~10 employees (self-reported) — [Kua comparison, Jul 2026](https://www.kuahr.com/blog/best-payroll-software-nigeria)
- Kua prices at **~1% of funded payroll, no per-employee fee, free at any team size** — [Kua](https://www.kuahr.com/blog/best-payroll-software-nigeria)
- Avant One: **₦40,000/month for up to 25 employees, every module included, ₦1,500 per extra employee** — [Avant One](https://www.avantone.io/compare/seamlesshr)
- Aggregate market rate quoted by a vendor-side blog: "**₦500 to ₦2,000 per employee per month** with discounts at higher headcounts" — [BettaPay, 10 Jun 2026](https://bettapay.ng/guides/best-payroll-software-nigeria); another puts it at **₦1,500–₦4,000 PEPM** — [Kua](https://www.kuahr.com/blog/best-payroll-software-nigeria)

**Adjacent SaaS anchors (accounting/office suite)**
- Zoho's Nigerian list prices (published in NGN, VAT extra): **Zoho Books ₦3,600–₦99,600 per organisation/month; Zoho One ₦28,490 per employee/month annual; Zoho People free up to 5 users** — [Digital Masterpiece (authorised Zoho partner), Oct 2026](https://digitalmltd.com/zoho-pricing-in-nigeria); [Zoho People free tier via Rople](https://rople.app/blog/hr-software-for-small-business-in-nigeria)
- **Zoho Payroll is not offered in Nigeria** — Nigeria is not on Zoho Payroll's country list — [WadataHR, 20 Oct 2026](https://www.wadatahr.com/best-payroll-software-nigeria); [Punch, 11 Aug 2026](https://punchng.com/top-5-hr-payroll-software-in-nigeria/). So "Zoho Payroll Nigeria" is not a live competitor; Zoho competes only as People+Books.
- QuickBooks does not run Nigerian payroll; its Nigeria page redirects to a separate payroll service — [WadataHR](https://www.wadatahr.com/best-payroll-software-nigeria). Third-party price guesses for Sage/QuickBooks Nigeria (₦15,000–₦150,000/month) come from a systems integrator's blog and are **unverified** — [Raspib, 18 Jul 2026](https://www.raspibtech.com/blog/hr-payroll-software-nigeria)

**Conversion patterns: trial length**
- 14-day, no-card trial: **18.2% trial→paid (organic), 17.4% (paid traffic)**; card-required: **48.8% / 51.0%**, but visitor→trial collapses from 8.5% to 2.5% — [First Page Sage, Sep 2025](https://firstpagesage.com/seo-blog/saas-free-trial-conversion-rate-benchmarks)
- ChartMogul (200 products, Feb 2026): median free→paid **8%**; good = 4–6% no-card, 25–35% card-required; opt-in 8.9% vs card 31.4% — [1Capture summary](https://www.1capture.io/blog/free-trial-conversion-benchmarks-2025)
- Randomized test, 337,724 users: **7-day 15.36%, 14-day 14.96%, 30-day 14.67%** — longer trials bought nothing — [Empact summary of Yoganarasimhan et al., Management Science 2023](https://www.empact.partners/empact-zone/free-trial-conversion-statistics)
- Rule of thumb from A/B data: match trial length to ~2× time-to-value; 14 days wins for 5–7 day TTV products; every 10-minute delay to first value costs ~8% conversion — [Athenic, Aug 2025](https://getathenic.com/blog/saas-free-trial-optimization-7-vs-14-vs-30-day); [Customer.io](https://customer.io/learn/product-led-growth/free-trial-length)

### Inferences
- **Do not copy SeamlessHR's gate.** A 20-employee minimum excludes the 5–19 employee segment that is Paroll's wedge (and Bento/WadataHR/PrimePayroll already serve it at ₦5,000–₦12,000/month). A quote-only funnel is incompatible with "no sales team".
- **Price at the challenger ceiling, not the incumbent floor.** ₦100 PEPM (Bento) is a land-grab price that cannot fund a DB-per-tenant silo or statutory support; ₦3,000–₦5,000 PEPM (SoftSuite) is what compliance-heavy buyers already pay. Position between: **₦550–₦1,000 effective PEPM** with a flat floor.
- **Tiered-flat + included seats beats pure PEPM** for Nigerian SMBs because (a) micro-employers cannot model PEPM, (b) hiring a 3rd employee shouldn't move the bill by 30%, (c) accounting+inventory modules need value-based pricing, not headcount pricing. Competitors already do this (Avant One ₦40k/25 seats; Zoho's per-org tiers).
- **Pure PEPM with a ₦ floor is what creates the "bill shock" churn event** at 15→25 employees. Included-seat bands with a low overage rate flatten that curve.
- **Annual discount: 2 months free (16.7%)** is the market-standard lever; Nigerian SMBs are cash-constrained and will prepay for a discount, which also funds the VPS. Offer 10 months' price for 12.
- **Zero onboarding fee for self-serve; paid assisted onboarding as an upsell.** SeamlessHR's 2022 model charged an implementation fee because implementation was human. A self-serve wizard must not; instead sell "Guided setup + first payroll run with us on WhatsApp" at a fixed ₦25,000–₦40,000 one-off, which is also the escape valve for the 20% who fail self-setup.
- **Suggested 2026 price card** (all NGN, exclusive of 7.5% VAT, monthly; annual = ×10):

| Plan | Monthly | Included active employees | Overage /employee | Modules |
|---|---|---|---|---|
| Starter | ₦9,500 | 10 | ₦800 | HR + Payroll + Leave + self-service |
| Growth | ₦28,000 | 50 | ₦550 | + Accounting (CoA, journals, invoices) |
| Scale | ₦72,000 | 150 | ₦400 | + Inventory, multi-branch, approvals, API |
| Enterprise | from ₦120,000 | 200+ | quoted | + SSO, dedicated number, SLA |

  Add-ons: Inventory on Starter/Growth +₦5,000/mo; extra admin seat ₦2,500/mo; compliance archive after cancellation ₦2,000/mo (see Offboarding).
- **Billable seat definition matters more than the rate.** Define as "employees with an active payroll record or an employment status of active during the billing month"; snapshot the max count in the month; never bill on invited-but-never-activated users (kills referral/HR-collaborator adoption).

### Gaps
- No Nigerian vendor publishes a *current* (2024–2026) per-employee rate card for its top tiers; SeamlessHR/PaidHR/Workpay figures are 2022–2025 vintage or third-party-reported. Anyone quoting them as current is guessing.
- I found no Nigerian-specific data on trial→paid conversion, churn, or ARPU for HR/payroll SaaS. All conversion benchmarks above are global/US-centric.
- No reliable pricing found for Kredete (appears to be a diaspora credit-building fintech, not payroll) or Talenta (appears to be an Indonesian HRIS, not a Nigerian product); search for the latter failed outright. Treat both as non-competitors until proven otherwise.
- No source found on whether Nigerian SMBs accept per-employee pricing better than flat tiers; the tiered recommendation is inference from competitor structure, not tested evidence.

---

## Payments: gateways, subscriptions, dunning, VAT, chargebacks, and the Django state machine

### Takeaway
Use **Paystack as the charge rail, not as your subscription brain**. Paystack's Plans are fixed-amount and its subscription charges are **explicitly not retried on failure**, so any variable (per-employee) bill forces you to own the billing clock anyway: store the `authorization_code`, charge it yourself with `charge_authorization` on a Celery beat schedule, and build dunning. Add a Paystack **Dedicated Virtual Account** for bank-transfer reconciliation, and expect card recurring to fail 6–10% of the time in Nigeria — dunning is not optional, it is the product.

### Cited Findings

**Gateway economics (Nigeria, published rates, before/around VAT)**
- Paystack: local cards/USSD/transfer **1.5% + ₦100**, ₦100 waived under ₦2,500, **capped at ₦2,000**; international cards 3.9% + ₦100 (Amex 4.5%); DVA **1% capped at ₦300**; transfers out ₦10/₦25/₦50 by band; settlement T+1 — [Paystack pricing](https://paystack.com/pricing)
- Flutterwave: **2.0% local (1.4% + 0.6% platform), no published cap**, 4.8% international, **7.5% VAT added to the fee and "cannot be passed to customers"** — [Flutterwave pricing via Payment Review, 18 Oct 2026](https://paymentreview.com/blog/nigeria-payment-gateway-pos-fees-2026/); [Startupik, Nov 2026](https://startupik.com/payment-gateways-for-startups-in-nigeria/)
- Monnify: **1.5% capped ₦2,000** on cards/USSD/transfer, with a **₦500 flat option on transfers**; 4% international; **same-day settlement by 22:00 including weekends**; rates VAT-exclusive — [DST, 21 Jul 2026](https://dst.com.ng/payment-gateway-nigeria-2026-paystack-flutterwave-monnify-squad/); [FlyingEze, Nov 2026](https://www.flyingeze.com/paystack-vs-flutterwave-vs-monnify-nigeria-payment-gateways)
- Squad (HabariPay/GTCO): **1.2% (+₦50 gateway fee), capped ₦1,500**; virtual account capped ₦1,000; next-business-day settlement — [DST](https://dst.com.ng/payment-gateway-nigeria-2026-paystack-flutterwave-monnify-squad/)
- Effective fee by ticket size (local card, ex-VAT): ₦5,000 → Paystack ₦175 (3.5%), Monnify ₦75 (1.5%); ₦20,000 → ₦400 / ₦300; ₦150,000 → ₦2,000 (cap) / ₦2,000 — [DST](https://dst.com.ng/payment-gateway-nigeria-2026-paystack-flutterwave-monnify-squad/). At Paroll's ₦9,500–₦72,000 price points, the **₦100 fixed fee is 0.14–1.05% of revenue** — material at the low tier.
- Bank-transfer collection is dramatically cheaper than cards via DVA: **1% capped ₦300 vs 2% uncapped at Flutterwave** on a ₦500k payment is a >30× spread — [DST](https://dst.com.ng/payment-gateway-nigeria-2026-paystack-flutterwave-monnify-squad/)
- New since 1 Jan 2026 (Nigeria Tax Act 2025): the ₦50 electronic-transfer levy became a **stamp duty of ₦50 on transfers ≥₦10,000, borne by the sender**; Paystack charges it on transfers *out* of your balance since 18 Feb 2026, **except for merchants registered with it as payroll businesses** — [Payment Review, 18 Oct 2026](https://paymentreview.com/blog/nigeria-payment-gateway-pos-fees-2026/). Single-source; verify with Paystack before relying on the payroll exemption.

**Paystack subscription mechanics (primary docs)**
- Plan intervals: hourly, daily, weekly, monthly, quarterly, biannually, annually; optional max number of payments — [Paystack support](https://support.paystack.com/en/articles/2133058)
- Subscription statuses: `active`, `non-renewing`, `attention` (latest charge failed, "we'll attempt charging the card again on the next payment date"), `completed`, `cancelled` — [Paystack docs](https://paystack.com/docs/payments/subscriptions)
- **"Subscriptions aren't retried. If a subscription charge fails, we don't retry it."** — [Paystack docs, Subscriptions](https://paystack.com/docs/payments/subscriptions). This directly contradicts a widely-circulated 2026 tutorial claiming Paystack auto-retries on its own schedule — [mctaba, 20 Jul 2026](https://mctaba.com/learn/paystack/handling-failed-recurring-charges-and-dunning-on-paystack). **Trust the primary doc; design as if there are zero retries.**
- Events: `subscription.create`, `charge.success`, `subscription.not_renew`, `subscription.disable` (also emitted with status `complete` at end of billing life), `invoice.create`, `invoice.payment_failed`, `invoice.update` — [Paystack docs](https://paystack.com/docs/payments/subscriptions)
- Cancel = `POST /subscription/disable {code, token}`; resume = `POST /subscription/enable` — [Subscription API](https://paystack.com/docs/api/subscription). Paystack does **not** decide immediate-vs-end-of-period access; you do.
- Recurring charges: first successful card charge creates an `authorization`; store the **whole authorization object and the exact email used**, because "only the email used to create an authorization can be used to charge it"; dedupe on `authorization.signature`; **minimum first charge NGN 50** — [Paystack docs, Recurring Charges](https://paystack.com/docs/payments/recurring-charges)
- Card constraints: **Amex cannot be used for recurring collections by Nigeria-based businesses**; some Verve cards return "Not a reusable verve card" and must be re-tokenized — [Slicker, Nigeria payment methods](https://www.slickerhq.com/payment-methods/nigeria); [Paystack error guide via Slicker]
- Direct Debit (NIBSS e-mandate) is available to Nigeria-based businesses; **you cannot charge a mandate until 6 hours after authorisation completes** — [Slicker](https://www.slickerhq.com/payment-methods/nigeria); NIBSS lists **₦30 per successful direct debit**, fixed or variable mandates (variable needs a max amount and pre-debit notice) — [Pryme, 19 Oct 2026](https://www.mypryme.com/blog/direct-debit-mandate-recurring-payments-nigeria); mandate gates: payer's bank verifies within 3 business days, then it is deemed active — [Slicker citing CBN Direct Debit Regulations 2018]

**Webhook verification and idempotency**
- New scheme: header `Paystack-Signature: t=<unix>,v1=<whk_key_id>:<hex>`; HMAC-**SHA512** over `t + "." + raw_body` using the full `whsec_…` secret; reject if `t` is >300 s from server time; an event may carry multiple `v1` values — verify all; return 401 on mismatch, 200 before processing — [Paystack docs, Webhooks](https://paystack.com/docs/payments/webhooks)
- Legacy scheme: `x-paystack-signature` = HMAC-SHA512 of the raw body keyed with the secret key, no timestamp — so **replays verify forever**; you must record processed events — [Hookdeck](https://hookdeck.com/webhooks/paystack); [Paystack docs](https://paystack.com/docs/payments/webhooks)
- Paystack bodies carry **no event ID** — dedupe on `(event, data.id/reference)` — [Hookdeck](https://hookdeck.com/webhooks/paystack)
- Django gotchas: verify over `request.body` (raw bytes) before JSON parsing; `@csrf_exempt` is required; `request.META['HTTP_X_PAYSTACK_SIGNATURE']`; use `hmac.compare_digest` — [mctaba Django/DRF](https://mctaba.com/learn/paystack/handle-paystack-webhooks-in-django-rest-framework); [paystack-django docs](https://paystack-django.readthedocs.io/en/latest/webhooks.html)
- Verify-then-fulfil: webhook should trigger `GET /transaction/verify/{reference}` rather than trusting the payload amount — [paydev-africa Django guide](https://paydev-africa.pages.dev/guides/paystack-mobile-money-ghana-kenya-django)

**Refunds, chargebacks, settlement**
- Refund windows from 15 Oct 2026: **1 year** from transaction date for card and transfer; refunds reach the customer in **3–10 working days**; **transaction fees are non-refundable** — [Paystack support](https://support.paystack.com/en/articles/2127106)
- Chargeback response deadline for **Nigerian** businesses: **16 hours** (48 h for GH/ZA/KE); **no response = auto-accept = customer refunded at your expense**; pre-arbitration gives 24 h; revalidation 8 h in Nigeria; merchants are not charged a dispute fee but the transaction value is reversed from the next settlement — [Paystack first chargeback](https://support.paystack.com/en/articles/2127234); [Paystack terms](http://paystack.com/terms)
- Dispute events: `charge.dispute.create`, `charge.dispute.remind` (every 4 h), `charge.dispute.resolve` — [Paystack support](https://support.paystack.com/en/articles/2125442)
- Paystack settlement: T+1 next working day, no settlement fee; DVA funds likewise — [Paystack pricing](https://paystack.com/pricing)

**VAT and invoicing**
- VAT stays **7.5%**, now administered by the **Nigeria Revenue Service (NRS)**, which replaced FIRS; returns monthly by the **21st** — [NRS VAT](https://www.nrs.gov.ng/tax-services/value-added-tax)
- **Small-company exemption: turnover ≤₦100m AND fixed assets <₦250m — exempt from filing and paying VAT — but "professional service providers do not qualify"** — [Clientlly VAT guide, 13 Oct 2026](https://clientlly.com/blog/vat-guide/ng). Whether SaaS is a "professional service" is unresolved; assume Paroll must charge VAT.
- A compliant VAT invoice must show: supplier **Tax ID (13-digit, replaced TIN on 1 Jan 2026)**, **sequential invoice number**, supplier name/address, **CAC incorporation number**, **date of supply**, purchaser name, gross amount, **VAT amount and rate**; invoice issues **on supply whether or not paid** — [NTA 2025 s.153 via InvoiceQuickly](https://invoicequickly.com/blog/invoice-requirements-nigeria)
- NRS e-invoicing (Merchant-Buyer Solution) rollout: >₦5bn turnover live Aug 2025; **₦1–5bn from 1 Jul 2026**; **<₦1bn from 1 Jul 2027** — so Paroll is not yet mandated, but must be able to export structured invoices — [Clientlly](https://clientlly.com/blog/vat-guide/ng)
- Competitors already handle this: Zoho's Nigerian prices are NGN list, **VAT charged on top** — [Digital Masterpiece](https://digitalmltd.com/zoho-pricing-in-nigeria); Rople states its prices "exclude 7.5% VAT, which Nigerian invoices add" — [Rople](https://rople.app/blog/performance-management-software-nigeria)

**Failure/dunning reality**
- Card token recurring failure in Nigeria: **6–10% per month**; recurring mobile-money mandate 8–12%; manual monthly retry 20–35% (author's 2026 estimate, single source, method not disclosed) — [Kolonell, 10 Aug 2026](https://kolonell.com/en/blog/recurring-subscription-billing-momo-nigeria-2026)
- **61.2% of all failed-payment recoveries happen in week 1**; 11.7% week 2; 8.7% week 3; 12.1% week 5+ — [Churnkey](https://churnkey.co/guides/reduce-involuntary-churn). 52% of eventually-recovered payments land within 3 days, 75% within 7, 90% within 14 — [Baremetrics Recovery Index Q3 2026](https://baremetrics.com/benchmarks/payment-recovery)
- Median company recovers **29.4%** of failed payments; processor defaults recover **40–55%**; email+SMS dunning campaigns average **42%**; 17% of recoveries happen before any email — [Baremetrics](https://baremetrics.com/benchmarks/payment-recovery); [Churnkey State of Retention 2025](https://churnkey.co/reports/state-of-retention-2025)
- Involuntary churn is ~**33% of SaaS churn**; potential subscriber loss ~7.2%/month if unmanaged — [Recurly benchmarks](https://recurly.com/research/subscriber-retention-benchmarks); [Tagada summary](https://www.tagada.io/features/dunning/failed-payment-dunning-statistics)

### Inferences

**Why not Paystack Plans as the source of truth.** A Plan's amount is fixed at creation; Paroll's bill varies with headcount, so you would need a Plan per (tenant, tier, seat count) — combinatorial and unmaintainable. Since Paystack does not retry failed subscription charges anyway, Plans buy you nothing but a second state machine you don't control. Own it:

```
# billing/models.py (sketch)
class BillingAccount(models.Model):
    company = models.OneToOneField("company.Company", on_delete=models.PROTECT)
    gateway = models.CharField(default="paystack")
    customer_code = models.CharField(max_length=64, blank=True)   # CUS_...
    email_used = models.EmailField(blank=True)                    # must match tokenisation email
    authorization_code = models.CharField(max_length=64, blank=True)  # AUTH_...
    authorization_json = models.JSONField(default=dict)           # store whole object
    card_signature = models.CharField(max_length=128, blank=True)  # dedupe re-tokenisation
    card_brand = models.CharField(max_length=16, blank=True)       # visa/mastercard/verve
    card_last4 = models.CharField(max_length=4, blank=True)
    card_exp_month = models.PositiveSmallIntegerField(null=True)
    card_exp_year = models.PositiveSmallIntegerField(null=True)
    status = models.CharField(max_length=24, default="trialing")
    # trialing|active|past_due|grace|read_only|suspended|cancelled|delinquent
    plan = models.ForeignKey("billing.Plan", null=True, on_delete=models.PROTECT)
    seats_billed = models.PositiveIntegerField(default=0)
    current_period_start = models.DateField(null=True)
    current_period_end = models.DateField(null=True)
    grace_until = models.DateField(null=True)
    read_only_at = models.DateTimeField(null=True)
    cancel_at_period_end = models.BooleanField(default=False)
    dunning_stage = models.PositiveSmallIntegerField(default=0)
    next_charge_at = models.DateTimeField(null=True, db_index=True)
    trial_ends_at = models.DateTimeField(null=True)
```

State machine (explicit, enforced by one service function, not by webhook handlers scattered around):

| From | Event | To | Side effects |
|---|---|---|---|
| `trialing` | day 14, card present, charge ok | `active` | issue VAT invoice, seat snapshot |
| `trialing` | day 14, no card | `read_only` (payroll-run exception) | email #5, banner |
| `trialing` | employee cap or 2nd payroll attempted | `active` (prompt) | upgrade modal |
| `active` | charge ok | `active` | new period, invoice |
| `active` | charge fails | `past_due` | dunning stage 1, email + in-app banner; **access unchanged** |
| `past_due` | retry ok (any stage) | `active` | clear dunning, receipt |
| `past_due` | day +7 | `grace` | banner "payroll still runs until {date}" |
| `grace` | day +10 | `read_only` | block writes **except** payroll run, payslip download, export |
| `read_only` | day +30 | `suspended` | login only, data intact, export allowed |
| `suspended` | day +90 | retained, DB stopped | nightly logical dump kept 6 yrs for tax |
| any | user cancels | `cancel_at_period_end` | access until `current_period_end` |
| `active` | upgrade | `active` | immediate prorated one-off charge |
| `active` | downgrade | `active` (at renewal) | no refund; new seat count next period |

**Proration without gateway support.** Paystack has no proration primitive. Implement: on upgrade, `prorated = (new_price - old_price) * days_remaining / days_in_period`, charge it as a **one-off transaction against the stored authorization** with `metadata={type:"proration", company_id, from, to}`; on downgrade, change the plan in your DB only and apply at `current_period_end` (no refund — state this in the ToS; Nigerian SMBs will ask).

**Dunning sequence that fits the evidence** (week 1 carries 61% of recoveries — front-load):
- T+0: in-app banner + email with **one-click "pay now"** (Paystack payment link, no login) + WhatsApp message if opted in.
- T+1 (payday-aware): auto-retry #1. Retry timing matters more than retry count — move the first retry to the 25th–28th or the customer's stated payday if you capture it in the wizard. Evidence: moving first retry from 2 h to 24 h added 6.5% recovery; three extra retries added 20.2% — [Paddle via BeastInsights](https://beastinsights.com/blog/involuntary-churn-statistics).
- T+3: retry #2 + email "your card was declined, here are 3 ways to pay" (card, transfer to DVA, USSD).
- T+7: retry #3 + SMS/WhatsApp + "service limits on {date}".
- T+10: `read_only` with payroll exception.
- T+30: `suspended`.
- Cap at 3–5 attempts: repeated failures get merchant accounts flagged — [mctaba](https://mctaba.com/learn/paystack/paystack-subscriptions-and-recurring-billing-complete-guide). Card-scheme limits (Visa 15 / Mastercard 35 attempts per 30 days) are a hard ceiling — [Churnkey](https://churnkey.co/reports/state-of-retention-2025).

**Bank transfer and USSD are the default, not the fallback.** Cards are the minority rail for a Nigerian SME paying a ₦28,000 bill. Give every tenant a **permanent Paystack DVA** at signup (1% capped ₦300, far cheaper than the 1.5%+₦100 card fee at ₦28k = ₦520) and reconcile inbound transfers by `customer_code`/DVA account number, not by amount. USSD is worth keeping because Paystack charges the same 1.5%+₦100 on it — no premium. Manual reconciliation is the fallback: a "I paid by transfer" form that takes amount + date + session ID and creates a `pending_manual_payment` row for one-click admin approval, because DVA webhooks will miss transfers from a *different* account name.

**VAT display.** Show prices **exclusive of VAT with the 7.5% line itemised**, matching every local competitor and the invoice format NRS requires. Nigerian B2B buyers expect to reclaim input VAT and will reject a "VAT-inclusive" quote because it hides the line they need. Show "₦28,000 + ₦2,100 VAT = ₦30,100/month" on the pricing page — the number they will actually see on the debit alert.

**Idempotency and provisioning hand-off.** Provisioning is expensive and non-atomic; make it resumable and keyed on the payment reference:

```
# Webhook handler shape
@csrf_exempt
@require_POST
def paystack_webhook(request):
    raw = request.body
    if not verify_paystack_signature(request.headers, raw):   # supports both schemes
        return HttpResponse(status=401)
    payload = json.loads(raw)
    evt, data = payload["event"], payload.get("data", {})
    key = f"{evt}:{data.get('id') or data.get('reference')}"
    obj, created = WebhookEvent.objects.get_or_create(
        dedupe_key=key, defaults={"event": evt, "payload": payload})
    if not created and obj.processed:
        return HttpResponse(status=200)          # replay: no-op
    process_paystack_event.delay(obj.pk)          # Celery; return 200 immediately
    return HttpResponse(status=200)
```

```
# provisioning entitlement, idempotent on reference
@transaction.atomic
def ensure_tenant_for_payment(reference: str):
    acct = BillingAccount.objects.select_for_update().get(
        payments__reference=reference)
    tenant, _ = Tenant.objects.get_or_create(
        company=acct.company, defaults={"state": "provisioning"})
    if tenant.state in ("ready", "provisioning"):
        return tenant                                # double-click safe
    provision_tenant_db.delay(tenant.pk)             # separate Celery queue
    tenant.state = "provisioning"; tenant.save(update_fields=["state"])
    return tenant
```

### Gaps
- Paystack does not publish its **subscription retry schedule** (because there is none per current docs) nor invoice-retry behaviour; the conflicting third-party claim could not be reconciled from primary sources. Design for zero retries.
- No published Paystack/Flutterwave/Monnify rate for **subscription-specific** processing; all rates above are the standard collection rates. Whether Paystack prices recurring charges differently is unverified.
- Monnify's exact bank-transfer pricing is contract-dependent ("1.5% capped ₦2,000 / ₦500 flat" appears on its page but which merchants get which is not established) — [FlyingEze](https://www.flyingeze.com/paystack-vs-flutterwave-vs-monnify-nigeria-payment-gateways).
- No source found on Nigerian **card success-rate by issuer bank** (GTB vs Access vs Opay etc.), which would materially change retry timing. Treat as unknown.
- Whether Paroll qualifies for the NTA 2025 "small company" VAT exemption (₦100m turnover) depends on whether SaaS counts as a "professional service"; no NRS guidance found either way.

---

## Trial and plan enforcement: what to gate, and how never to lock a customer out at month-end

### Takeaway
Gate on **value milestones, not clocks**: employee count, payroll runs, and modules — with a **hard floor that payroll itself never stops**. A payroll product that goes read-only on the 28th has not lost a subscription, it has caused a salary default, an NHF/PAYE penalty, and a defamation event in a WhatsApp group. Enforce expiry with a **read-only mode that always excepts (a) running payroll for the current period, (b) downloading payslips, (c) exporting all data**.

### Cited Findings
- Trial→paid benchmarks by model and length (14-day no-card 18.2%; card 48.8%; 30-day trials convert worse) — [First Page Sage](https://firstpagesage.com/seo-blog/saas-free-trial-conversion-rate-benchmarks); [Athenic A/B](https://getathenic.com/blog/saas-free-trial-optimization-7-vs-14-vs-30-day)
- Usage/time-based trials convert ~2× better than feature-gated or seat-limited models — [Customer.io summary](https://customer.io/learn/product-led-growth/free-trial-length)
- Card-required trials produce better *conversion* but worse 90-day retention; no-CC trials attract 3–4× the signups — [Customer.io](https://customer.io/learn/product-led-growth/free-trial-length); [Chargebee via Customer.io]
- Dunning timing: 61.2% of recoveries in week 1, 52% within 3 days — [Churnkey](https://churnkey.co/guides/reduce-involuntary-churn); [Baremetrics](https://baremetrics.com/benchmarks/payment-recovery)
- "Do not wait for `subscription.disable` to act; by the time Paystack gives up, the customer has had days of unpaid access" — dunning should start on the failure event — [mctaba](https://mctaba.com/learn/paystack/handling-failed-recurring-charges-and-dunning-on-paystack)
- Nigerian payroll penalties that make lockout catastrophic: PAYE remitted **by the 21st** of the following month; pension within **7 working days** of paying salaries; ITF **1% of annual payroll by 1 April** with a **5% per month** late penalty; NSITF monthly — [Clientlly payroll guide](https://clientlly.com/blog/payroll-guide/ng); [Indegate](https://indegate.com/blog/hiring-employees-in-nigeria)
- Payroll data must be retained **6 years** (Nigeria Tax Administration Act 2025 s.31; Labour Act s.75 only requires 3), so a suspended tenant's data cannot simply be dropped — [Pryme](https://www.mypryme.com/blog/payroll-records-to-keep-nigeria)

### Inferences

**Trial design for Paroll (recommendation).**
- **14 days, no card at signup.** Rationale: card-required kills 70% of top-of-funnel (8.5% → 2.5% visitor→trial), and Paroll has no brand trust yet. Pay the cost in conversion rate, not in signups.
- **Trial caps:** 20 employees imported, **unlimited payroll runs but only the current + previous period**, all modules enabled. Let them run a real payroll — that *is* the activation event.
- **Card capture at the moment of value, not at signup:** after the first successful payroll run, or on day 10, whichever first — "Add a card to keep payroll running after {date}". This converts the intent that the trial created, and matches the evidence that activation, not trial length, drives conversion.
- **Extend the trial by one payroll cycle (not by days) on request** — a self-serve "my payday is the 25th, extend to cover it" button. This is the single highest-leverage trial tweak for payroll specifically; day-based trials misalign with monthly pay cycles.
- **Never auto-charge a card captured mid-trial before day 14** without an explicit confirmation screen; Nigerian buyers are chargeback-prone when surprised (`no value for payment made` is a listed chargeback reason — [Paystack terms](http://paystack.com/terms)).

**What to gate, and how hard.**

| Dimension | Trial | Paid | Expired (`read_only`) | Rationale |
|---|---|---|---|---|
| Employees (active) | 20 | plan seats + overage | read-only, no new | growth trigger, not a cliff |
| Payroll runs | 2 periods | unlimited | **current period allowed** | payroll must never stop |
| Admin users | 2 | plan | read-only | collaboration = retention |
| Modules (accounting/inventory) | all on | by plan | read-only | let them feel the bundle |
| Payslip PDF download | yes | yes | **yes (all history)** | employee legal right |
| Data export | yes (CSV) | yes | **yes (full)** | NDPA portability/exit |
| API/webhooks | no | Scale+ | no | cost control |
| New journal entries / invoices | yes | yes | no | accounting can pause safely |

**Soft vs hard limits.** Soft-limit *everything except money movement*: at 90% of seats show an inline banner ("18 of 20 employees — upgrade to add more"), at 100% allow the 21st employee but nag daily. Hard-limit only (a) API access, (b) creating a second company/tenant on one subscription, (c) bulk imports above 2× the plan. Rationale: an HR admin who cannot add a new hire on a Friday will churn; an HR admin who sees a persistent banner will upgrade on Monday.

**Read-only mode implementation.** Put the check in `ActiveCompanyMiddleware` (you already resolve tenant there) as a single `billing.can_write(company, action)` gate, with an explicit action allow-list, rather than sprinkling `if expired` through views:

```python
# company/middleware.py
READ_ONLY_ALLOWED = {
    "payroll.run_current_period", "payroll.view_run", "payslip.download",
    "export.create", "billing.pay", "auth.*", "support.*",
}

def __call__(self, request):
    ...
    company = request.user.active_company
    if company and company.billing.status in ("read_only", "suspended"):
        request.billing_read_only = True
        if request.resolver_match:
            action = request.resolver_match.view_name
            if not any(fnmatch(action, pat) for pat in READ_ONLY_ALLOWED):
                if request.method not in ("GET", "HEAD", "OPTIONS"):
                    return JsonResponse(
                        {"error": "account_read_only",
                         "pay_url": reverse("billing:pay"),
                         "export_url": reverse("export:index")}, status=402)
    return self.get_response(request)
```

Note the **402 Payment Required** (not 403) so the frontend can render the paywall consistently and analytics can separate billing blocks from permission errors.

**Preventing payroll lockout — the "month-end amnesty".** A Celery beat task runs daily and detects any tenant whose `payroll_period` closes within 5 days while `status in (read_only, suspended)`; it (a) emails the owner + billing contact, (b) emits a `payroll_risk` flag that the support dashboard sorts to the top, (c) **temporarily re-enables payroll for that one run** with a banner "Payroll unlocked for {month} — settle ₦X to keep access". This costs at most one month's revenue per delinquent tenant and prevents the only failure mode that generates public complaints.

**Reactivation.** One click, no new signup: `POST /billing/reactivate` charges the stored authorization for the outstanding amount + next period, sets `status=active`, and re-runs provisioning health checks (DB reachable, migrations current, Redis namespace intact). If the authorization is dead, fall back to a fresh Paystack checkout with `metadata.company_id` so the new authorization overwrites the old one.

**Onboarding email cadence** (Nigerian SMB, WhatsApp-first, email-secondary):

| When | Channel | Content |
|---|---|---|
| T+0 min | email + in-app | "Your workspace is ready" + 3-step checklist + WhatsApp number |
| T+0 +2 h | WhatsApp (if opted in) | "Hi {first name}, I'm {agent} from Paroll — need help adding staff?" |
| Day 1 | email | "Import your staff from Excel in 4 minutes" (link to CSV template) |
| Day 2 | email | "Set your PAYE state and pension PFA" (the two fields people get wrong) |
| Day 4 | email | "Run a dry-run payroll — no payslips sent" |
| Day 7 | email | "You've got 7 days left" + one-click call booking |
| Day 10 | email + banner | "Add a card to keep payroll running after {date}" |
| Day 13 | email + WhatsApp | "Payroll for {month} closes in 2 days" |
| Day 14 | in-app | Paywall with read-only + payroll exception message |
| Day 15/17/21 | email | Dunning-lite if no card: "your data is safe, export any time" |

### Gaps
- No Nigerian-specific data on trial conversion, trial length, or plan-enforcement norms; all benchmarks are US/global.
- I found no source documenting how Nigerian payroll vendors (SeamlessHR, PaidHR, Bento) handle expiry/lockout. Whether any of them offers a month-end amnesty is unknown — this is a differentiation opportunity, not an established norm.
- No legal source on whether a SaaS vendor may withhold access to payroll data during a billing dispute in Nigeria; the NDPA erasure/portability rights and the 6-year tax retention duty suggest withholding *export* would be indefensible, but that is my reading, not a cited holding.

---

## The company setup wizard: exact fields and steps for a Nigerian company

### Takeaway
Six screens, four of them skippable, **two required facts**: legal name + RC/BN number, and the company's **default PAYE state**. Everything else — TIN/Tax ID, CoA, departments, employees — can be seeded with sane Nigerian defaults and corrected later. Critically, **PAYE state is a per-employee attribute** (state of residence on 1 January), not just a company attribute; getting that model wrong means every remittance schedule is wrong for multi-state employers.

### Cited Findings

**Identity fields and what actually exists in 2026**
- CAC verification is available by API from multiple vendors: **₦70 to verify number+name+status, ₦500 with officer names** (refunded if CAC cannot answer) — [FastCAC](https://fastcac.com/api/cac-verification); search ₦50, full lookup incl. officers/shares ₦400 — [FastCAC lookup](https://fastcac.com/api/cac-lookup); alternatives: Dojah (`/api/v1/kyc/cac/basic|advance`) — [Dojah docs](https://docs.dojah.io/api-reference/business-verification/lookup-cac); CreditChek — [docs](https://docs.creditchek.africa/nigeria/identity/cacverification); MetaMap GovChecks — [docs](https://docs.metamap.com/reference/govchecks-nigeria-cac). CAC itself runs a VAS API platform — [vas.cac.gov.ng](https://vas.cac.gov.ng/)
- Response shape you can prefill from: `company_name`, `rc_number`, `address`, `state`, `city`, `lga`, `email`, `type_of_company` (BUSINESS_NAME / COMPANY / INCORPORATED_TRUSTEES / LTD_PARTNERSHIP / LLP), `date_of_registration`, `status` ACTIVE/INACTIVE — [Dojah](https://docs.dojah.io/api-reference/business-verification/lookup-cac)
- **TIN was replaced by a 13-digit Tax ID from 1 January 2026** — [Clientlly](https://clientlly.com/blog/vat-guide/ng). A wizard that still says "TIN" will look out of date to any accountant.
- CAC entity types matter for payroll: `BUSINESS_NAME` (BN) proprietors are not employees of a limited company; `INCORPORATED_TRUSTEES` (churches, associations) often pay "staff" who are not PAYE employees. Ask, don't assume.

**Statutory configuration (2026 rates the wizard must seed)**
- **PAYE (Nigeria Tax Act 2025, in force 1 Jan 2026):** 0% on first ₦800,000 of *chargeable* income, then 15% to ₦3m, 18% to ₦12m, 21% to ₦25m, 23% to ₦50m, 25% above. **CRA abolished.** — [Pryme](https://www.mypryme.com/blog/personal-income-tax-rates-reliefs-nigeria-2026); [Joint Revenue Board 2026 PIT Guidelines (PDF)](https://www.jrb.gov.ng/assets/2026-pit-guidelines-TJG3n9-T.pdf)
- **Eligible deductions:** employee pension, NHF, NHIS, life assurance, mortgage interest on owner-occupied home, and **rent relief = 20% of annual rent, capped ₦500,000**, which must be *claimed in writing with evidence* (s.31–32) — [Pryme](https://www.mypryme.com/blog/personal-income-tax-rates-reliefs-nigeria-2026); [worknigeria](https://worknigeria.ng/guides/rent-relief-nigeria-new-tax-law)
- **Minimum-wage exemption:** employment income at or below the national minimum wage is exempt from PAYE — [The Lagos Times, 13 Dec 2026](https://thelagostimes.com.ng/how-nigerias-new-paye-rules-change-your-take-home-pay/)
- **Minimum wage ₦70,000/month** (National Minimum Wage (Amendment) Act 2024, signed 29 Jul 2024; 3-year review cycle, next due 2027; applies to establishments of 25+ employees) — [BettaPay](https://bettapay.ng/guides/minimum-wage-nigeria); [Indegate](https://indegate.com/blog/hiring-employees-in-nigeria)
- **PAYE is remitted to the state where the employee had their place or principal place of residence on 1 January** (or on their start date) — [Clientlly](https://clientlly.com/blog/payroll-guide/ng). This is per employee.
- **Pension: employee ≥8%, employer ≥10%, base = basic + housing + transport (floor), no ceiling; 20% if the employer bears both shares.** Remit within **7 working days** of paying salaries; applies to employers with **3+ employees** — [PenCom PRA 2014 via openaccountants](https://github.com/openaccountants/openaccountants/blob/main/agent-skills/ng-pension-nhf-social-contributions/SKILL.md); [BizEdge](https://bizedgeapp.com/resources/library/nigeria-payroll-rates-2026)
- **NHF: 2.5% of basic, employee-only, and voluntary for private-sector employees since Feb 2023** (Business Facilitation (Miscellaneous Provisions) Act 2022 amended NHF Act s.4); still compulsory for public servants — [TM Business](https://tmbusiness.ng/blog/employer-pension-nhf-nsitf-itf); [PwC tax summaries via Indegate](https://indegate.com/blog/hiring-employees-in-nigeria)
- **NSITF: 1% of total monthly payroll, employer only, every employer regardless of size**, via the NSITF employer portal — [NSITF](https://nsitf.gov.ng/services/); [TM Business](https://tmbusiness.ng/blog/employer-pension-nhf-nsitf-itf)
- **ITF: 1% of annual payroll, employer only, if ≥5 employees OR turnover ≥₦50m; due by 1 April; up to 50% reimbursable for approved training; 5%/month late penalty** — [TM Business](https://tmbusiness.ng/blog/employer-pension-nhf-nsitf-itf)
- **NHIA (health): 10% of basic, employer; 5% employee** — reported by [BizEdge](https://bizedgeapp.com/resources/library/nigeria-payroll-rates-2026) and [Multiplier](https://www.usemultiplier.com/nigeria/payroll). *Conflicting/low-quality sourcing — flag in product copy as "confirm with your HMO/NHIA".*
- **Group life insurance: cover ≥3× annual total emoluments, employer-paid** — [Clientlly](https://clientlly.com/blog/payroll-guide/ng)
- **Filing calendar:** PAYE by the **21st** of the following month; employer annual return of all emoluments by **31 January**; pension within 7 working days; NSITF monthly; ITF by 1 April — [Clientlly](https://clientlly.com/blog/payroll-guide/ng)

**Setup-quality evidence from competitors**
- SeamlessHR ships a **"Tax Reform 2025" tax mode that must be switched on in payroll settings** — a documented 2026 migration hazard, i.e. even incumbents punt the statutory switch to the user — [WadataHR, 20 Oct 2026](https://www.wadatahr.com/best-payroll-software-nigeria)
- Bento's alleged failure mode — collecting tax/pension from clients and remitting manually via bank, leaving employers liable for ₦50m in unpaid taxes/pension — is the trust event that defines this category — [TechCabal, 27 Jan 2025](https://techcabal.com/2025/01/27/bento-africa-investigation/)

### Inferences

**Wizard architecture: 6 steps, 2 required, server-side draft.**

```
Step 1  Account            email, phone (+234), password, WhatsApp opt-in          [required]
Step 2  Company identity   legal name*, RC/BN*, Tax ID, CAC verify, address, LGA,
                           state*, industry, size band, fiscal year start, pay cycle [required: 3]
Step 3  Statutory          default PAYE state (= HQ state), pension employer code,
                           default PFA, NHF on/off, NHIA on/off, ITF auto-detect,
                           NSITF on, group life provider                            [skippable]
Step 4  Pay structure      component defaults (Basic/Housing/Transport/Other %),
                           pension base = B+H+T, pay date, cut-off day              [skippable]
Step 5  People             CSV import | manual add | sample data; departments       [skippable]
Step 6  Review             "Run a dry-run payroll" primary CTA                      [required: review]
```

Implementation notes that make it survivable:
- **One `CompanySetupDraft` JSONField row keyed on the signup token**, saved on every step (`PATCH` per field, debounced 500 ms). A Nigerian SME owner will start this on a phone, get a call, and come back on a laptop three days later. Losing the draft is the single biggest funnel leak in a wizard this long.
- **Progressive disclosure over all-at-once**: step 2 shows 4 fields, then "Add more details (TIN, industry, logo)" collapsed. Every extra field on the first screen costs completions; the required set above is the minimum that lets payroll calculate.
- **Auto-detect, don't ask**: ITF applicability from headcount (≥5) and a turnover question; NSITF always on (1% for every employer); pension always on but with an explicit "we have fewer than 3 employees / micro-pension" escape; NHF default **off** with a tooltip explaining the 2023 change (most Nigerian SMEs still think it is mandatory — telling them it is voluntary is an instant credibility win).
- **CAC verification should be optional and non-blocking.** ₦70 is trivial, but CAC data is patchy (inactive/renamed entities, BN vs RC mismatches) and a hard failure at step 2 will kill legitimate signups. Pattern: verify async after signup, show a green "CAC verified — ADA FOODS LIMITED, ACTIVE" badge, and only hard-block at the point of *statutory remittance* (where the RC number appears on a filing). Store `cac_status`, `cac_verified_at`, `cac_name`, `cac_address_json` for prefill and audit.
- **Industry list** must include the shapes Nigerian payroll actually takes: oil & gas services, construction, logistics/transport, schools, hospitals/clinics, churches/NGOs, microfinance, hospitality, agriculture, public sector contractors. This drives nothing computationally but drives the CoA seed and the sample data, and it makes the demo feel local.
- **Fiscal year** default 1 Jan (Nigerian companies almost universally use the calendar year for PAYE annual returns); allow 1 Apr only for those with a 31 March year-end. **Currency fixed to NGN, timezone fixed to Africa/Lagos** — do not offer a picker; a picker invites the wrong choice and breaks every report.
- **Pay cycle**: monthly (default), with `pay_date` (e.g. 25th or last working day) and `cut_off_day` (e.g. 20th). Bi-weekly/weekly exist in retail/security/hospitality but should be a plan-gated option, not a default.

**Chart of accounts seeding** — a Nigerian SME's minimum viable CoA (4-digit, IFRS-ish, payroll-friendly). Seed exactly this, then let them add:

```
1000 Cash & Bank
  1010 Cash on hand            1020 Bank — operating (NGN)
  1030 Bank — payroll          1040 Bank — Domiciliary (USD)
1100 Trade Receivables        1110 Staff advances
1200 Inventory                1210 Inventory — raw materials
  1220 Inventory — WIP        1230 Inventory — finished goods
1300 Prepayments              1310 VAT input (recoverable)
1400 Fixed Assets             1410 Accum. depreciation
2000 Trade Payables           2010 Accruals
2100 VAT output (payable)     2110 PAYE payable
  2120 Pension payable (employee 8%)   2121 Pension payable (employer 10%)
  2130 NHF payable            2140 NSITF payable
  2150 ITF payable            2160 NHIA payable
  2170 Salaries payable       2180 Net pay clearing
2200 Loans / Notes payable
3000 Share capital            3100 Retained earnings
4000 Revenue                  4010 Sales — goods
  4020 Sales — services       4030 Other income
5000 Cost of sales            5010 Purchases
  5020 Direct labour          5030 Freight & clearing
6000 Salaries & wages         6010 Basic salaries
  6020 Housing allowance      6030 Transport allowance
  6040 Overtime               6050 Bonuses
  6060 Employer pension (10%) 6070 NSITF (1%)
  6080 ITF (1% accrual)       6090 Group life premium
6100 Rent & rates             6200 Utilities
6300 Professional fees        6400 Bank charges
6500 Depreciation             6600 Repairs & maintenance
6700 Marketing                6800 Travel & transport
6900 Other expenses
```

Rules that make it work: every payroll deduction must post to a **liability** account (21xx) with a matching remittance payment clearing it; **employer contributions are cost (60xx), never a liability netted against salary**; and `2180 Net pay clearing` must zero out when the bank file is confirmed — that account is your disbursement reconciliation point.

**Bank accounts step**: capture bank name (from a fixed Nigerian bank list — GTB, Access, Zenith, UBA, First, Fidelity, Stanbic, Sterling, Wema/ALAT, Polaris, FCMB, Union, Unity, Providus, Kuda, Opay, Moniepoint, Palmpay), account number (10 digits), resolved account name via Paystack `/bank/resolve`. Verify name↔company mismatch and warn (fraud control for salary diversion — a real attack: HR changes the payroll account). Support **multiple accounts** (operating + payroll) but require one default.

**Departments seeding**: offer one-click defaults by industry (e.g. Retail → Operations, Sales, Finance, Warehouse; School → Teaching, Admin, Bursary, Support) and let them rename. Empty department lists block cost-centre reporting, which is a plan-gated feature — so seed them rather than leave blank.

**First employees**: three paths, all on the same screen — (1) **Add manually** (name, email, phone, start date, job title, department, gross salary, first-line manager), (2) **Import CSV** with a downloadable template, (3) **Load sample data** (5 fictional employees marked `is_sample=True`, deletable in one click, excluded from payroll totals and statutory schedules). Sample data is the fastest path to a populated dashboard, but it must be visibly and reversibly fake — in a payroll product, phantom employees are a trust liability.

CSV template — exact headers, one row per employee, no merged cells, UTF-8 with BOM so Excel on Windows opens it cleanly:

```csv
staff_id,first_name,last_name,other_names,email,phone,start_date,job_title,department,employment_type,gross_monthly,basic,housing,transport,other_allowances,bank_name,bank_account_number,pension_rsa_pin,pfa_name,nhf_opt_in,tax_state,rent_paid_annual
EMP001,Ada,Obi,,ada@acme.ng,+2348012345678,2026-01-06,Accountant,Finance,full_time,450000,250000,100000,50000,50000,GTBank,0123456789,123456789012,Premium Pensions,false,Lagos,1200000
```

Validation rules worth shipping: `basic+housing+transport ≤ gross_monthly`; warn (don't block) if `gross < ₦70,000` with the minimum-wage note; `start_date` in the future allowed (creates a pending employee); duplicate email/phone flagged; `tax_state` must be one of the 36 + FCT; `rent_paid_annual` populates rent relief — and asking for it in the import is a genuine differentiator, because under NTA 2025 employees lose tax savings if nobody asks (relief must be claimed with evidence) — [Pryme](https://www.mypryme.com/blog/personal-income-tax-rates-reliefs-nigeria-2026).

**Invite admins**: role model should be payroll-shaped, not generic CRUD — Owner, Payroll Admin (run payroll, no bank details), Approver (approve, cannot edit), Finance (journals, no payroll), Viewer/Auditor, Employee self-service. Separation of duties (maker/checker on payroll and on bank-detail changes) is table stakes after the Bento allegations.

### Gaps
- No official NRS/PenCom schema for a "company registration" payload; the field list above is assembled from invoice requirements (NTA s.153), CAC response shapes, and statutory filing needs.
- NHIA rate sourcing is weak (two secondary sources, and the NHIA Act 2022 implementation is uneven). Do not hard-code 10%/5% without a "confirm" note.
- No evidence found on how many employees a typical Paroll-sized Nigerian SMB has, or on how often multi-state payroll actually occurs — so "PAYE state is per-employee" is a legal requirement, not a measured pain point.
- Rent relief requires documentary evidence (tenancy agreement/receipt) that Paroll cannot verify; whether storing an employee's self-declared rent creates a data-protection exposure is unaddressed in anything I found.

---

## First-run experience: time-to-value, empty states, dry run, import, WhatsApp support

### Takeaway
The activation event for a Nigerian payroll buyer is not "signed up" — it is **"saw my own staff's net pay, correctly, for this month"**. Everything before that is friction. Ship a **dry-run payroll with their real imported employees and a watermarked sample payslip within 10 minutes of signup**, and treat WhatsApp as the primary support channel with a named human, not a bot.

### Cited Findings
- Every 10-minute delay to first value costs ~8% of conversion; activation, not trial length, is the lever — [Customer.io](https://customer.io/learn/product-led-growth/free-trial-length) (citing Userpilot TTV benchmark)
- Payroll vendors differentiate on exactly this: SeamlessHR markets "documents the 2026 rules clearly in its help centre, with a 'Tax Reform 2025' tax mode" and a payroll-run workflow with approval chains and audit trail — [WadataHR](https://www.wadatahr.com/best-payroll-software-nigeria)
- Zoho's payroll product gates "start my free trial" on a signup that requires no demo — evidence that even enterprise-grade payroll can be self-served — [Zoho Payroll pricing](https://www.zoho.com/payroll/pricing.html)
- WhatsApp is the dominant business channel in Nigeria and outperforms email/SMS for recovery messaging: a Day-3 WhatsApp pre-notice lifted first-charge success ~15%, and WhatsApp reminders with one-tap payment links convert 2–3× better than email — [Kolonell, Aug 2026](https://kolonell.com/en/blog/recurring-subscription-billing-momo-nigeria-2026) *(vendor-adjacent single source; directionally consistent with how Nigerian vendors sell — SeamlessHR, PaidHR, Bento all publish phone numbers, not forms — [SeamlessHR contact](https://seamlesshr.com/pricing), [PaidHR](https://www.paidhr.com/pricing))*
- Competitors put a **phone number in the footer**, e.g. PaidHR `+234 707 116 2732` — [PaidHR](https://www.paidhr.com/pricing)

### Inferences

**The 10-minute activation path** (target, measured as `first_dry_run_at - signup_at`):
1. Signup → tenant provisioned → **sample-free** workspace with a 4-item checklist: Import staff · Set pay date · Check statutory · Run payroll.
2. Import (or 5 sample employees) → the progress bar jumps to 60%.
3. Pay structure defaults pre-filled from the import (Basic/Housing/Transport split) → 80%.
4. **"Preview payroll"** button is always enabled once ≥1 employee exists; it computes PAYE/pension/NHF/NSITF/ITF live and shows a summary card: gross, deductions, net, employer cost.
5. Primary CTA after preview: **"Run this payroll (dry run)"** → generates watermarked payslips (`SAMPLE — NOT A VALID PAYSLIP`), a bank-schedule preview, and a journal preview. No emails to employees, no journal posting, reversible in one click.

**Empty-state copy that does work.** Never "No data yet". Each empty state names the next action and the payoff: "No employees yet — import your staff list from Excel and we'll calculate this month's PAYE for you. [Download template] [Add manually]". Include the CSV template link in *every* employee-related empty state; most Nigerian SMEs have exactly one artefact: an Excel payroll sheet.

**Guided payroll dry run as a first-class object**, not a modal: `PayrollRun(status="dry_run")` with the same calculation engine as production, `is_preview=True` flag, excluded from statutory schedules and from the seat count. Allow unlimited dry runs during trial and keep them for 90 days. This is the single feature that converts a spreadsheet user, because it lets them compare Paroll's net pay against the sheet they already trust *before* committing.

**Sample payslip** must look like a Nigerian payslip: company name + RC + address, employee name/staff ID/department/bank, pay period, earnings lines (Basic, Housing, Transport, Other), deductions lines (PAYE, pension 8%, NHF, loan), employer contributions shown separately (pension 10%, NSITF 1%), **YTD columns**, net pay in words ("Sixty-Five Thousand, Two Hundred and Forty Naira Only"), and a footer with the statutory remittance note. Employees judge payroll software by the payslip PDF; a bad payslip PDF loses the account even if the maths is right.

**In-app tour**: skip it. Driver.js-style tours are ignored by users who are already task-focused, and on a 3G connection they cost seconds you don't have. Replace with (a) the checklist, (b) one contextual tooltip on the PAYE-state field, (c) a persistent "?" that opens WhatsApp with a pre-filled message and the tenant ID.

**WhatsApp support expectations.** Nigerian SMB buyers expect to reach a person, fast, on WhatsApp, during business hours, and they expect the same person to remember their company. Practical setup on a single VPS: a `wa.me/234...?text=` deep link with `?text=Hi Paroll, I'm {company} ({tenant_id})` prefilled (so the agent has context without asking), a WhatsApp Business number with saved quick replies for the 10 most common questions (PAYE state, PFA code, CSV import error, bank resolve failure, payslip not received, trial expiry), and a hard SLA published on the site: **"WhatsApp replies within 30 minutes, 9am–6pm WAT, Mon–Fri"**. Do not publish 24/7. Do not use a chatbot for payroll questions; a wrong answer about PAYE is a compliance incident.

**Onboarding emails**: see the table in the previous section. Keep them short, one action each, plain text (Nigerian mobile email clients mangle HTML), and always include the WhatsApp link.

### Gaps
- No published data on Nigerian users' tolerance for in-app tours, or on WhatsApp vs email support preference for B2B SaaS specifically (the WhatsApp evidence I found is e-commerce/subscription-billing oriented).
- No benchmark for time-to-first-payroll in Nigerian payroll SaaS. The 10-minute target is derived from the global TTV→conversion relationship, not measured locally.
- I found no source on how Nigerian SMBs actually migrate from Excel (template shape, common column names, whether they hold staff data in one sheet or several). The CSV schema above is a reasonable synthesis, not an observed artefact.

---

## Trust and conversion on the homepage: what a Nigerian buyer needs to see

### Takeaway
Nigerian buyers convert on **verifiable localness and reachability**, not on feature grids: a published NGN price, a CAC RC number in the footer, an NDPC registration statement, a phone/WhatsApp number, and a page that loads on a ₦1,500 2GB bundle. Data-location claims must be true and specific — "your data stays in Nigeria" is a claim you can only make if the VPS actually is in Lagos, and a false one is worse than silence.

### Cited Findings

**Data protection: what you must actually be able to claim**
- NDPC registration is mandatory for a "data controller/processor of major importance": anyone with a filing system who **processes personal data of >200 data subjects in 6 months**, or is in a listed sector (financial, health, education, e-commerce, etc.) — [NDPC Guidance Notice (PDF)](https://ndpc.gov.ng/wp-content/uploads/2025/07/Updated-Guidance-Notice-on-Registtration-2024.pdf); [Launchpad summary, 7 Nov 2026](https://launchpad.ng/resources/ndpa-data-protection-startups-nigeria)
- Fees: **₦10,000 (Ordinary-High, 200–1,000 data subjects), ₦100,000 (Extra-High, 1,000–5,000), ₦250,000 (Ultra-High, >5,000 or named sectors incl. fintech/payment gateways)**; OHL renews annually; UHL/EHL register once and file a **Compliance Audit Return by 31 March each year through a licensed DPCO** — [NDPC Guidance Notice](https://ndpc.gov.ng/wp-content/uploads/2025/07/Updated-Guidance-Notice-on-Registtration-2024.pdf); [Izini](https://www.izini.ng/ndpc-registration)
- A DPO must be designated (NDPA s.32); UHL controllers also pay **₦5,000/year per data processor engaged** — [TheRadar, 6 Dec 2026](https://theradar.ng/tech/holding-data-on-more-than-200-customers-can-mean-a-naira10000-ndpc-registration-for-your-business)
- **A payroll SaaS crosses 200 data subjects almost immediately** (30 client companies × 8 employees = 240), so Paroll is a DCPMI in month one, at minimum OHL (₦10k), plausibly UHL (₦250k) because it is a "processor of sensitive data… for commercial purposes" and adjacent to financial services — [Launchpad](https://launchpad.ng/resources/ndpa-data-protection-startups-nigeria)
- NDPA obligations that surface in marketing copy: lawful basis, retention disclosure **before collection** (s.27(b),(e)), erasure (s.34), GAID Art 49(3) — where no legal limit applies, processing must end **no later than 6 calendar months after the original purpose was completed** — [ICLG Nigeria 2026](https://iclg.com/practice-areas/data-protection-laws-and-regulations/nigeria)
- Cross-border: GAID treats "operating in Nigeria" as including targeting Nigerian data subjects; transfers need a lawful transfer mechanism and disclosure of "the country to which the controller intends to transfer personal data" at registration (NDPA s.44(2)) — [ICLG](https://iclg.com/practice-areas/data-protection-laws-and-regulations/nigeria); [Launchpad](https://launchpad.ng/resources/ndpa-data-protection-startups-nigeria)

**Page weight and data cost in Nigeria (the low-bandwidth case)**
- Entry-level monthly bundles sit at **₦1,500 for 2GB** on MTN/Airtel/Glo; **₦1,000/GB** on small plans, **₦190–₦450/GB** on large ones — [TheRadar, 22 Nov 2026](https://theradar.ng/tech/what-a-month-of-data-costs-on-mtn-airtel-glo-and-t2-now-what-the-2025-hike-changed); [Vtyield index, Oct 2026](https://vtyield.com/blog/nigeria-data-price-index-october-2026-cost-per-gb)
- Average MTN subscriber used **~15.3GB/month in 2026** and spent **~₦5,200/month** on data (up from ~11.3GB and ~₦2,800 in 2024); per-GB prices rose ~27% — [Dataphyte, 18 Nov 2026](https://www.dataphyte.com/issue/pocket-science/2026/11/nigerians-use-more-data-pay-more-but-still-question-service-quality)
- NCC approved tariff increases of **up to 50%** in January 2025 — [Techpeza](https://techpeza.com/mtn-vs-airtel-vs-glo-data-plans)
- Nigeria's instant-payment rail is mature (NIP rated the only "mature inclusivity" system in Africa) but **55% of surveyed MSME users still use cash for about half their transactions**, and >half had experienced payment problems — [NIBSS/AfricaNenda SIIPS 2026](https://nibss-plc.com.ng/africas-instant-payment-transactions-hit-1-8trn-in-2025-as-nigeria-leads-report)
- Payment-fraud context buyers will ask about: NIBSS reports **₦25.85bn lost to digital payment fraud in 2025** (down 51% YoY), dominated by social engineering and SIM-swap — [TechCabal, 12 Nov 2026](https://techcabal.com/2026/11/12/nigerias-tap-to-pay-adoption-stalls)

### Inferences

**Above-the-fold, in this order:**
1. **H1 that names the job and the jurisdiction**: "Payroll, HR and accounting for Nigerian companies — PAYE, pension and NHF calculated correctly under the 2026 tax law." Naming the Nigeria Tax Act 2025 is the single strongest credibility signal available right now, because every competitor is still patching it (SeamlessHR ships it as an opt-in "mode") — [WadataHR](https://www.wadatahr.com/best-payroll-software-nigeria).
2. **The price, in naira, with VAT shown.** "From ₦9,500/month for up to 10 staff (+7.5% VAT)". Quote-only competitors cannot answer this; it is your differentiator and it filters out prospects who will never pay.
3. **"Start free — no card required. 14 days."** plus a secondary "See a sample payslip" (a real PDF, not a screenshot).
4. **One WhatsApp button and one phone number**, in the header, not just the footer.

**Trust block, with things that can be checked:**
- **Vendor CAC RC number** in the footer (e.g. "Paroll Technologies Ltd, RC 1234567") — verifiable on the CAC public search; a Nigerian buyer's first fraud check.
- **NDPC registration status**, phrased precisely: "Registered with the Nigeria Data Protection Commission as a data processor of major importance (registration no. …)". If not yet registered, say "NDPC registration in progress" — do not claim it. Fee is ₦10k; register before launch, because a false claim is an enforcement risk and a real claim is a sales asset.
- **Data location, specifically**: "Hosted on servers in {Lagos | Frankfurt}, with encrypted backups in {…}". If the single VPS is abroad, disclose it and state the transfer basis (NDPA s.44 requires disclosing destination countries anyway). Never imply Nigerian hosting if it is Hetzner/DigitalOcean EU.
- **Security facts a small team can honestly state**: TLS 1.3, encryption at rest, per-tenant database isolation (**this is a genuine, checkable architectural claim that shared-schema competitors cannot make**), daily backups with a stated restore test, role-based access with maker/checker on payroll, audit log. Avoid "bank-grade security" and unsubstantiated "99.9% uptime" — one outage makes it a lie.
- **Named human**: founder photo + name + WhatsApp, or a support lead. Nigerian SMBs buy from people.
- **Customer logos only if you have permission and they are recognisable**; otherwise use 2–3 short attributable quotes with company name and role. Fabricated logos are common in this market and buyers know it; one real logo beats six stock ones.
- **Not**: ISO 27001 (unless certified), SOC 2 (same), "GDPR compliant" (irrelevant and implies you don't know NDPA), awards you didn't win.

**Low-bandwidth build budget** (the numbers above give a hard constraint): a visit that pulls 3MB costs the user ₦600–₦2,250 at small-bundle rates. At 2GB/₦1,500 (₦750/GB), **1MB ≈ ₦0.75**. Budget:
- HTML+CSS critical path **≤ 60KB gzipped**; entire first load **≤ 300KB**; LCP **≤ 2.0s on Slow 4G**.
- **System font stack only** (`-apple-system, "Segoe UI", Roboto, Arial`). A single variable webfont is 80–200KB and blocks first paint; Nigerian SMEs do not notice fonts, they notice a 6-second blank screen.
- **No hero video, no carousel, no JS framework.** Server-rendered HTML + ~10KB of vanilla JS. Marketing pages should be Django templates (you already have Django) or static files served by Caddy — not a React bundle.
- **Images**: WebP/AVIF, explicit width/height, `loading="lazy"`, and a hard cap of 2 images above the fold (one screenshot, one logo strip). Screenshots of the actual product, compressed to ≤80KB each.
- **No third-party scripts** on the critical path: no Google Fonts, no GA4 tag manager, no Intercom widget (150KB+). Use server-side analytics (nginx/Caddy log parsing or a tiny first-party `/e` pixel) and self-host any chat as a `wa.me` link. This also removes a third-party data-processor from your NDPA registration.
- Caddy config that gets you most of the way (brotli/zstd, immutable caching, no etags on hashed assets):

```caddy
example.ng {
    encode zstd br gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains; preload"
        X-Content-Type-Options "nosniff"
        Referrer-Policy "strict-origin-when-cross-origin"
        -Server
    }
    @static path /static/* /media/public/*
    header @static Cache-Control "public, max-age=31536000, immutable"
    @html path / /pricing /signup
    header @html Cache-Control "public, max-age=60, stale-while-revalidate=300"
    reverse_proxy web:8000
}
```

- **`.ng` domain + a `.com` redirect.** The `.ng` signals local accountability (and is what an accountant will check); the `.com` catches people who type it. Buy both, 301 one way.
- **Payment logos**: Visa, Mastercard, Verve, and "Pay with bank transfer / USSD" — Verve matters (it is the local scheme and Paystack supports it), and the transfer/USSD line matters more than any card logo for a ₦28,000 subscription.
- **Page-speed honesty**: Nigerian mobile networks vary by state and by hour. Test on a throttled 3G profile with 400ms RTT and 400kbps, not on fibre in Lagos.

### Gaps
- No Nigerian-specific study found on which homepage trust signals actually move SMB conversion (CAC number, NDPC badge, logos). The ordering above is inference from competitor practice plus general B2B trust research, not local A/B data.
- Whether the NDPC publishes a **public register** that a buyer could check: TheRadar reports the public register page "showed no entries when checked" (6 Dec 2026) — [TheRadar](https://theradar.ng/tech/holding-data-on-more-than-200-customers-can-mean-a-naira10000-ndpc-registration-for-your-business). So an NDPC badge is currently weak proof; a CAC number is stronger.
- No data on typical load time or page weight of Nigerian SaaS marketing sites, or on mobile conversion rates by page speed in Nigeria. The 300KB/2.0s budget is derived from data cost and general web-perf guidance.
- I could not verify whether Paroll's VPS location (unknown to me) permits a "data stored in Nigeria" claim; if it is offshore, cross-border transfer disclosure obligations under NDPA/GAID need a lawyer's read.

---

## Offboarding: self-serve export, deletion, retention, and how to make exit easy without losing revenue

### Takeaway
Make exit a **one-click, complete, machine-readable export** and then sell a **compliance archive** instead of trying to hold data hostage. Nigerian payroll data has a 6-year retention duty that belongs to the *employer*, not to Paroll — so the ethical (and legally safer) design is: full export always, hard delete only after a written instruction plus a cooling-off period, and a paid read-only archive for employers who need the records but not the software.

### Cited Findings

**Retention duties that bind the customer (and therefore shape your deletion policy)**
- **Nigeria Tax Administration Act 2025 s.31: books and records sufficient to determine tax liability, in English, for not less than 6 years after the year of assessment.** The Labour Act s.75 requires wage/conditions records for 3 years, so **six years governs payroll** — [Pryme, 19 Oct 2026](https://www.mypryme.com/blog/payroll-records-to-keep-nigeria)
- Penalty for failing Labour Act records is trivial (fine up to ₦200) but "missing records make it much harder to defend a wage claim" — [Pryme](https://www.mypryme.com/blog/payroll-records-to-keep-nigeria)
- PenCom expects contribution schedules and remittance evidence to be retained at least as long as tax records (needed for compliance certificates and disputes) — [Pryme](https://www.mypryme.com/blog/payroll-records-to-keep-nigeria)
- Payroll record set to archive: monthly payroll registers, payslips, PAYE schedules + remittance receipts, annual employer return + acknowledgement, pension/NHF/NSITF/ITF schedules + receipts — **at least 6 years** — [CentelHR, 11 Dec 2026](https://www.centelhr.com/blog/payroll-records-retention-and-year-end-archiving/)
- NDPA side: retention must not exceed what the lawful basis needs (s.24(1)(d)); erasure on request (s.34(1)(d)); **GAID Art 49(3): where data is kept for a defined period and no limitation period is set by law, processing must end not later than 6 calendar months after the original purpose completed** — [ICLG Nigeria 2026](https://iclg.com/practice-areas/data-protection-laws-and-regulations/nigeria)
- Where no law or contract governs, the NDPR Implementation Framework's fallback is **3 years after last active use of a digital platform / 6 years after the last transaction in a contractual agreement** — [S.P.A. Ajibade & Co](https://spaajibade.com/record-retention-compliance-for-business-organisations)
- Practical employer guidance already circulating: "employee files for six years after the person leaves, then delete them safely" and **archive former employees' data restricted to the people who need it** rather than leaving it in day-to-day systems — [CentelHR](https://www.centelhr.com/blog/payroll-records-retention-and-year-end-archiving/); [Flux ERP](http://www.flux-erp.app/blog/financial-record-keeping-nigeria)
- Former-employee data: the end of employment changes the lawful basis for continued processing — retention "for lawful archival purposes is different from continuing to deploy the person's name in active commercial transactions" — [Marturion Legal, 30 Jul 2026](https://marturionlegal.net/employee-data-protection-nigeria-ndpa-gaid-employers)

**Refunds on exit**
- Paystack refunds: 1-year window, 3–10 working days to the customer, **fees non-refundable** — [Paystack](https://support.paystack.com/en/articles/2127106). So a mid-term cancellation refund costs you the processing fee and the gateway's time, not just the pro-rata amount — state a **no-refund, access-to-period-end** policy in the ToS and honour it, which is also what reduces chargebacks.

### Inferences

**Export bundle — one button, one ZIP, everything:**
```
paroll-export-{company_slug}-{YYYYMMDD}.zip
├── README.txt                  # field dictionary + row counts + generated_at + checksum
├── company.json                # legal name, RC, Tax ID, address, settings, statutory config
├── employees.csv               # one row/employee, all fields incl. bank, RSA PIN, tax_state
├── employment_history.csv      # start/end, job title, department, salary revisions
├── payroll_runs.csv            # period, status, gross, deductions, net, employer cost
├── payslips/{YYYY-MM}/{staff_id}.pdf
├── paye_schedules/{YYYY-MM}-{state}.csv
├── pension_schedules/{YYYY-MM}-{pfa}.csv
├── nhf_nsitf_itf_schedules/{YYYY}-{scheme}.csv
├── journals.csv                # date, ref, account_code, debit, credit, narration
├── chart_of_accounts.csv
├── invoices.csv                # customer invoices + paroll subscription invoices
├── inventory.csv               # items, movements, valuation
├── attachments/                # receipts, contracts (original files)
└── audit_log.csv               # who did what, when
```
Format rules: **CSV UTF-8 with BOM** (Excel on Windows), ISO-8601 dates, amounts as plain decimals with no thousands separators and no currency symbol (import-safe), one header row, no merged cells, and a `README.txt` that states each file's columns and row count. PDFs only where a PDF is the artefact of record (payslips, invoices). Offer JSON too, for the customer's next vendor — this is the single cheapest churn-reduction feature, because buyers who know they can leave are more willing to start.

**Async, resumable, and honest about size.** Generate in Celery, write to a tenant-scoped temp prefix, email a signed URL valid 7 days, show progress in-app. A 5-year-old 150-employee tenant is ~9,000 payslip PDFs — cap PDF generation with a "payslips only for the last 24 months, older as a CSV index" option, or the job will run for an hour on one VPS and block the worker queue. Put exports on a **separate Celery queue** with a concurrency of 1 so a big export cannot starve payroll.

**Deletion flow (and why it is deliberately slow):**
1. Owner requests deletion in-app → immediate `status=cancelling`, access to period end.
2. At period end: `status=export_only` for **30 days** — login, download, nothing else. Email at day 1, 7, 25.
3. Day 30: require a **typed confirmation** ("DELETE {company name}") plus re-auth. This is the cooling-off that prevents the "I cancelled in anger on the 28th" disaster.
4. On confirm: stop the tenant DB (`pg_terminate_backend` + `DROP DATABASE` after a final verified logical dump), delete Redis namespace, delete media prefix, revoke all sessions, keep only an **immutable compliance stub** (company name, RC, Tax ID, subscription history, invoice PDFs) for tax/accounting of *your own* revenue — 6 years.
5. Confirm deletion in writing with a timestamped certificate.

But **do not drop the payroll data at step 4 if the customer still has a 6-year duty.** Legal tension, explicit: the employer must keep payroll records 6 years; if Paroll deletes on day 30, the employer may be non-compliant through no fault of its own unless it exported. Resolve it in the contract: (a) the customer warrants it has exported before deletion, (b) Paroll offers the **Compliance Archive** — read-only, no login for employees, downloadable on demand, **₦2,000/month or ₦36,000 for 5 years prepaid**, (c) if the customer declines the archive, Paroll deletes and the customer accepts the retention risk in writing. This converts a legal hazard into a small recurring revenue line and an ethical default.

**Retention schedule to publish (and to encode):**

| Data | Retention | Trigger |
|---|---|---|
| Active tenant payroll records | while subscribed | — |
| Cancelled, archive purchased | up to 6 years after year of assessment | cancellation |
| Cancelled, no archive | delete 30 days after export window, on written instruction | cancellation |
| Backups containing deleted tenant | rolling 35 days, then aged out | deletion |
| Leads / trial that never converted | 12 months after last activity, then delete | inactivity |
| Unsuccessful job applicants (customer's data) | customer-controlled; default 6 months | — |
| Paroll's own billing/invoice records | 6 years | issuance |
| Server/access logs with IPs | 90 days | — |

**Making exit easy without losing revenue** — the only levers that work:
- Export is free and complete (removes the "hostage" objection and the chargeback).
- Pause instead of cancel: **up to 3 months per year, ₦0**, data intact, no payroll runs. Nigerian SMBs are seasonal (schools, hospitality, construction); a pause keeps the account and the data, and a paused customer who returns costs nothing to re-onboard.
- Downgrade path: on cancellation intent, offer Starter at ₦9,500 with 10 seats before offering the exit. Pre-fill the button with their actual new price.
- Exit interview with **reason codes** that map to product work: too expensive / missing feature / accountant uses something else / closed the business / bad support / data concerns. Log to a table, review monthly.
- Win-back at day 60 and day 180 with "your {year} payroll records are still here" — the archive is the reason to reply.

### Gaps
- No Nigerian case law or NDPC enforcement decision found on **how long a payroll SaaS processor may retain a cancelled tenant's employee data**, nor on whether the processor or the controller bears the retention duty post-termination. This is the sharpest unresolved legal question in the offboarding design; the archive-with-contractual-warranty approach is a mitigation, not a settled answer.
- No guidance found on whether NDPC expects a **data processing agreement** with each tenant (it plainly does under NDPA s.29-style processor terms, but I did not locate a citable NDPC template or mandatory clause list).
- No Nigerian benchmark for churn/win-back rates in payroll SaaS, so the pause/archive revenue assumptions are unvalidated.
- I found no source on whether Nigerian accountants expect a specific export format (e.g. Sage/QuickBooks import schema) — the journal CSV above is generic double-entry, not a validated import target.

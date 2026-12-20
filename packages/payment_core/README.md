# PaymentCore

Create hosted checkout requests and store verified payment and subscription events in SQLite or PostgreSQL.

```python
from payment_core import Order

order = Order("tenant_a", "order_42", "cus_example", "price_example", "subscription")
assert order.mode == "subscription"
```

Implement `Gateway` for another provider or install the `stripe` extra. Pass a test-mode StripeClient, webhook signing secret and trusted HTTPS return URLs to `StripeGateway`. Derive orders, customers and price IDs on the server. Use a unique order reference for every purchase. `await gateway.checkout(order)` returns the hosted URL.

Initialize `Billing(db, gateway)` using `await billing.initialize()` on a fresh database. Pass the original request bytes and Stripe-Signature header to `await billing.webhook(body, signature)`. Supported events include Checkout completion, expiry, async success or failure, and subscription creation, update or deletion. The state table keeps a projection per tenant, kind and resource. It ignores duplicate event IDs and older event timestamps. Same-second updates follow delivery order. Reconcile current provider state before granting entitlements. Use `cancel_at_period_end` after caller authorization. The host owns tax, refunds, invoices, retention and dispute policy.

See Stripe’s [Checkout reference](https://docs.stripe.com/api/checkout/sessions/create?lang=python) and [signature verification guide](https://docs.stripe.com/webhooks/signature).

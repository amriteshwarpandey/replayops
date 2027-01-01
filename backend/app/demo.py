"""A recorded shop: gateway, orders, payments and a worker, on a good day and on a bad one."""

import random
from datetime import datetime, timedelta

PAYMENT_CLOCK_AHEAD_MS = 420  # the payment host has a wrong clock, which the analysis corrects


class Shop:
    def __init__(self, start: datetime, seed: int = 1):
        self.start, self.rng, self.events = start, random.Random(seed), []

    def _add(self, at: float, duration: float, service: str, kind: str, name: str, **extra) -> str:
        event_id = f"{self.rng.getrandbits(64):016x}"
        skew = PAYMENT_CLOCK_AHEAD_MS if service == "payments" else 0
        self.events.append(
            {
                "id": event_id, "ts": (self.start + timedelta(milliseconds=at + skew)).isoformat(),
                "duration_ms": round(duration, 1), "service": service, "kind": kind, "name": name,
                "status": "error" if extra.get("error") else "ok", "error": None, "resource": None, "parent_id": None,
                "message_id": None, "side_effect": False, "attributes": {},
            } | extra
        )  # fmt: skip
        return event_id

    def order(self, at: float, *, redis_down: bool = False, provider_ms: float | None = None) -> None:
        """One checkout. The payment call gives up after 800 ms."""
        r, trace = self.rng, f"{self.rng.getrandbits(128):032x}"
        provider = provider_ms or r.uniform(120, 260)
        timed_out = provider > 780
        cache_ms = 50.0 if redis_down else r.uniform(1, 3)
        call_start = at + 14 + cache_ms
        call_ms = 800.0 if timed_out else provider + 22
        after = call_start + call_ms
        total = after - at + (6 if timed_out else 38)
        user = {
            "http.route": "/checkout",
            "user.email": "asha@example.com",
            "http.status_code": 504 if timed_out else 201,
        }
        root = self._add(at, total, "gateway", "request", "POST /checkout", trace_id=trace, attributes=user,
                         error="504 from orders" if timed_out else None)  # fmt: skip
        call = self._add(at + 2, total - 4, "gateway", "call", "orders.create", trace_id=trace, parent_id=root,
                         resource="orders-api", error="HTTP 504" if timed_out else None)  # fmt: skip
        order = self._add(at + 5, total - 10, "orders", "request", "POST /orders", trace_id=trace, parent_id=call,
                          error="PaymentTimeout: payment did not answer" if timed_out else None)  # fmt: skip
        self._add(at + 8, cache_ms, "orders", "cache", "GET cart", trace_id=trace, parent_id=order, resource="redis",
                  error="ConnectionError: redis:6379 refused" if redis_down else None)  # fmt: skip
        pay = self._add(call_start, call_ms, "orders", "call", "payments.charge", trace_id=trace, parent_id=order,
                        resource="payments-api", error="ReadTimeout: timed out after 800 ms" if timed_out else None)  # fmt: skip
        handler = self._add(
            call_start + 6,
            provider + 10,
            "payments",
            "request",
            "POST /charges",
            trace_id=trace,
            parent_id=pay,
        )
        self._add(call_start + 11, provider, "payments", "call", "card-provider.charge", trace_id=trace, parent_id=handler,
                  resource="card-provider", side_effect=True, attributes={"amount": r.randint(199, 4999), "card_number": "4242424242424242"})  # fmt: skip
        if timed_out:
            return
        self._add(
            after + 3,
            r.uniform(5, 12),
            "orders",
            "db",
            "INSERT orders",
            trace_id=trace,
            parent_id=order,
            resource="postgres:orders",
        )
        message = f"m-{r.getrandbits(48):012x}"
        self._add(
            after + 18,
            3,
            "orders",
            "publish",
            "order.confirmed",
            trace_id=trace,
            parent_id=order,
            message_id=message,
        )
        job_at, job_trace = after + r.uniform(150, 600), f"{r.getrandbits(128):032x}"
        job = self._add(job_at, 62 if redis_down else r.uniform(90, 160), "worker", "job", "send_confirmation", trace_id=job_trace,
                        message_id=message, error="ConnectionError: redis:6379 refused" if redis_down else None)  # fmt: skip
        self._add(job_at + 4, 50 if redis_down else 2, "worker", "cache", "GET email template", trace_id=job_trace, parent_id=job,
                  resource="redis", error="ConnectionError: redis:6379 refused" if redis_down else None)  # fmt: skip
        if not redis_down:
            self._add(job_at + 10, r.uniform(60, 110), "worker", "call", "email.send", trace_id=job_trace, parent_id=job,
                      resource="email-provider", side_effect=True)  # fmt: skip

    def quiet(self, seconds: float, at: float = 0, every: float = 2.5) -> "Shop":
        moment = at
        while moment < at + seconds:
            self.order(moment * 1000)
            moment += self.rng.uniform(0.6, 1.4) * every
        return self

    def payment_slowdown(self, at: float, seconds: float = 20) -> "Shop":
        """The card provider takes 1.4 to 2.1 s. Customers get errors, yet their cards are charged."""
        moment = at
        while moment < at + seconds:
            self.order(moment * 1000, provider_ms=self.rng.uniform(1400, 2100))
            moment += self.rng.uniform(1, 2)
        return self

    def redis_outage(self, at: float, seconds: float = 14) -> "Shop":
        """Checkout copes without its cache, the confirmation job does not."""
        moment = at
        while moment < at + seconds:
            self.order(moment * 1000, redis_down=True)
            moment += self.rng.uniform(0.8, 1.6)
        return self

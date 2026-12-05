"""
Locust load-test file for the Aptos Pricing Engine.

Usage (against a running nginx on port 80 with 500 seeded rules):
    # Seed first:  python harness/seed_rules.py --host http://localhost:80
    locust -f locustfile.py --headless -u 200 -r 20 --run-time 360s \
           --host http://localhost:80

Scenarios:
  - QuoteUser  — POST /api/v1/quotes  (read-only, no DB write)
  - OrderUser  — POST /api/v1/orders  (commit-mode, writes quote row)

Cart size: 30 lines (per performance requirement).
"""
from __future__ import annotations
import random
from locust import HttpUser, task, between

_PRODUCTS = ["SHIRT", "PANTS", "CAP", "BELT", "SHOES", "JACKET", "BAG",
             "WATCH", "SCARF", "GLOVE", "COAT", "DRESS", "JEANS", "BOOT",
             "HAT", "SOCK", "TIE", "SUIT", "SKIRT", "VEST"]
_CATEGORIES = ["APP", "ACC", "FOOT", "OUT", "FORM"]


def _random_lines(n: int = 30) -> list[dict]:
    return [
        {
            "line_id": f"L{i+1}",
            "product_id": random.choice(_PRODUCTS),
            "category_id": random.choice(_CATEGORIES),
            "quantity": random.randint(1, 3),
            "unit_price_minor": random.randint(500, 5000),
        }
        for i in range(n)
    ]


def _quote_payload(customer_id: str) -> dict:
    return {
        "customer_id": customer_id,
        "lines": _random_lines(30),
    }


class QuoteUser(HttpUser):
    """Simulates a shopper requesting a price quote (no side effects)."""
    wait_time = between(0.05, 0.2)
    weight = 3

    @task
    def post_quote(self):
        self.client.post(
            "/api/v1/quotes",
            json=_quote_payload(f"C{random.randint(1, 1000)}"),
            name="/api/v1/quotes",
        )

    @task(1)
    def health(self):
        self.client.get("/api/v1/health", name="/api/v1/health")


class OrderUser(HttpUser):
    """Simulates a shopper completing an order (writes quote row, reserves claims)."""
    wait_time = between(0.1, 0.5)
    weight = 1

    def on_start(self):
        self.customer_id = f"C{random.randint(10000, 99999)}"
        self._last_quote_id = None

    @task(5)
    def post_order(self):
        resp = self.client.post(
            "/api/v1/orders",
            json=_quote_payload(self.customer_id),
            name="/api/v1/orders",
        )
        if resp.status_code == 201:
            self._last_quote_id = resp.json().get("quote_id")

    @task(2)
    def get_quote(self):
        if self._last_quote_id:
            self.client.get(
                f"/api/v1/quotes/{self._last_quote_id}",
                name="/api/v1/quotes/{id}",
            )

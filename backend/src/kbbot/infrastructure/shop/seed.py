"""The demo shop database: schema plus reproducible fake data (a Bangladeshi online shop).

Text-to-SQL (Prompt 8) queries this database **read-only**; this module is the only writer.

* Every table has ``tenant_id``: one file holds every tenant's shop and the SQL validator
  injects the tenant filter. Integer ids are unique across tenants, so joins on ids never mix
  tenants; ``order_number`` (``ORD-100001``...) is unique per tenant only, on purpose, so
  tenant isolation is testable with the same order number in two shops.
* Money is in BDT (whole taka). Times are ``YYYY-MM-DD HH:MM:SS`` text, local time, so the
  SQLite date functions work.
* Each order follows one timeline (placed → processing → shipped → delivered, or cancelled)
  and its status is whatever that timeline says at ``now``: a delivered order always has a
  ``delivered_at`` in the past, a return always follows a delivery.
* The same ``seed`` and ``today`` give the same rows.

Faker drives the randomness (dates, e-mail names, tracking codes); names, cities, couriers
and products come from Bangladeshi lists below, because Faker's English locales produce
American names and its ``bn_BD`` locale Bangla-script ones (hard to query in English).
"""

from __future__ import annotations

import bisect
import os
import random
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from faker import Faker

TABLES = (
    "categories",
    "products",
    "customers",
    "orders",
    "order_items",
    "payments",
    "shipments",
    "returns",
)

ORDER_STATUSES = ("pending", "processing", "shipped", "delivered", "cancelled", "returned")
PAYMENT_METHODS = ("cash_on_delivery", "bkash", "nagad", "card", "bank_transfer")
PAYMENT_STATUSES = ("pending", "paid", "failed", "refunded", "cancelled")
SHIPMENT_STATUSES = ("in_transit", "delivered")
RETURN_STATUSES = ("requested", "approved", "refunded", "rejected")

SCHEMA = """
CREATE TABLE categories (
    id          INTEGER PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    name        TEXT NOT NULL,
    description TEXT
);

CREATE TABLE products (
    id             INTEGER PRIMARY KEY,
    tenant_id      TEXT NOT NULL,
    category_id    INTEGER NOT NULL REFERENCES categories(id),
    sku            TEXT NOT NULL,
    name           TEXT NOT NULL,
    brand          TEXT NOT NULL,
    price          REAL NOT NULL,            -- current selling price, BDT
    stock_quantity INTEGER NOT NULL,         -- units in the warehouse now
    is_active      INTEGER NOT NULL,         -- 1 = listed in the shop, 0 = delisted
    created_at     TEXT NOT NULL
);

CREATE TABLE customers (
    id         INTEGER PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    name       TEXT NOT NULL,
    email      TEXT NOT NULL,
    phone      TEXT NOT NULL,                -- +8801XXXXXXXXX
    city       TEXT NOT NULL,
    address    TEXT NOT NULL,
    created_at TEXT NOT NULL                 -- when the account was registered
);

CREATE TABLE orders (
    id               INTEGER PRIMARY KEY,
    tenant_id        TEXT NOT NULL,
    order_number     TEXT NOT NULL,          -- shown to customers, e.g. ORD-100042
    customer_id      INTEGER NOT NULL REFERENCES customers(id),
    -- status: pending|processing|shipped|delivered|cancelled|returned
    status           TEXT NOT NULL,
    order_date       TEXT NOT NULL,          -- when the order was placed
    subtotal         REAL NOT NULL,          -- sum of order_items.line_total, BDT
    discount         REAL NOT NULL,          -- promo discount, BDT
    shipping_fee     REAL NOT NULL,          -- BDT; 60 inside Dhaka, 120 outside, 0 from 5000
    total            REAL NOT NULL,          -- subtotal - discount + shipping_fee, BDT
    shipping_city    TEXT NOT NULL,
    shipping_address TEXT NOT NULL,
    cancelled_at     TEXT
);

CREATE TABLE order_items (
    id         INTEGER PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity   INTEGER NOT NULL,
    unit_price REAL NOT NULL,                -- price paid per unit, BDT
    line_total REAL NOT NULL                 -- quantity * unit_price, BDT
);

CREATE TABLE payments (
    id        INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    order_id  INTEGER NOT NULL REFERENCES orders(id),
    method    TEXT NOT NULL,                 -- cash_on_delivery|bkash|nagad|card|bank_transfer
    status    TEXT NOT NULL,                 -- pending|paid|failed|refunded|cancelled
    amount    REAL NOT NULL,                 -- BDT
    paid_at   TEXT                           -- NULL until paid
);

CREATE TABLE shipments (
    id              INTEGER PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    courier         TEXT NOT NULL,
    tracking_number TEXT NOT NULL,
    status          TEXT NOT NULL,           -- in_transit|delivered
    shipped_at      TEXT NOT NULL,
    delivered_at    TEXT                     -- NULL while in transit
);

CREATE TABLE returns (
    id            INTEGER PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    order_item_id INTEGER NOT NULL REFERENCES order_items(id),
    reason        TEXT NOT NULL,
    status        TEXT NOT NULL,             -- requested|approved|refunded|rejected
    refund_amount REAL,                      -- BDT; NULL unless approved or refunded
    requested_at  TEXT NOT NULL,
    resolved_at   TEXT                       -- NULL while requested
);

CREATE INDEX ix_categories_tenant ON categories (tenant_id);
CREATE INDEX ix_products_tenant ON products (tenant_id, category_id);
CREATE UNIQUE INDEX uq_products_tenant_sku ON products (tenant_id, sku);
CREATE INDEX ix_customers_tenant ON customers (tenant_id, city);
CREATE INDEX ix_orders_tenant_date ON orders (tenant_id, order_date);
CREATE INDEX ix_orders_tenant_status ON orders (tenant_id, status);
CREATE INDEX ix_orders_customer ON orders (customer_id);
CREATE UNIQUE INDEX uq_orders_tenant_number ON orders (tenant_id, order_number);
CREATE INDEX ix_order_items_tenant ON order_items (tenant_id, product_id);
CREATE INDEX ix_order_items_order ON order_items (order_id);
CREATE INDEX ix_payments_tenant ON payments (tenant_id, method);
CREATE INDEX ix_payments_order ON payments (order_id);
CREATE INDEX ix_shipments_tenant ON shipments (tenant_id, courier);
CREATE INDEX ix_shipments_order ON shipments (order_id);
CREATE INDEX ix_returns_tenant ON returns (tenant_id, status);
CREATE INDEX ix_returns_order ON returns (order_id);
"""


@dataclass(frozen=True, slots=True)
class Volumes:
    """How much data one tenant gets."""

    customers: int
    products: int
    orders: int

    def __post_init__(self) -> None:
        if min(self.customers, self.products, self.orders) <= 0:
            raise ValueError("volumes must be > 0")


DEMO_VOLUMES = Volumes(customers=500, products=200, orders=3000)
SMALL_VOLUMES = Volumes(customers=20, products=15, orders=60)
DEFAULT_TENANTS: Mapping[str, Volumes] = {"demo": DEMO_VOLUMES, "acme": SMALL_VOLUMES}

# --------------------------------------------------------------------------- reference data

FIRST_NAMES = (
    "Abdul", "Arif", "Ayesha", "Farhana", "Fatema", "Habib", "Imran", "Jannatul", "Kamal",
    "Mahmud", "Mehedi", "Mithila", "Nadia", "Nafisa", "Nusrat", "Rafiq", "Rahim", "Rakib",
    "Rasel", "Rubina", "Sabbir", "Sadia", "Shakil", "Shamima", "Sharmin", "Sumaiya", "Tahmid",
    "Tanvir", "Tasnim", "Zahid",
)  # fmt: skip
LAST_NAMES = (
    "Ahmed", "Akter", "Alam", "Begum", "Biswas", "Chowdhury", "Das", "Hasan", "Hossain",
    "Islam", "Karim", "Khan", "Mahmud", "Miah", "Rahman", "Roy", "Saha", "Sarker", "Sheikh",
    "Uddin",
)  # fmt: skip
# (city, weight, areas): Dhaka dominates online orders.
CITIES: tuple[tuple[str, int, tuple[str, ...]], ...] = (
    ("Dhaka", 45, ("Dhanmondi", "Gulshan", "Mirpur", "Uttara", "Mohammadpur", "Banani")),
    ("Chattogram", 14, ("Agrabad", "Nasirabad", "Halishahar", "Panchlaish")),
    ("Gazipur", 6, ("Tongi", "Joydebpur", "Board Bazar")),
    ("Narayanganj", 5, ("Chashara", "Fatullah", "Siddhirganj")),
    ("Sylhet", 6, ("Zindabazar", "Amberkhana", "Uposhohor")),
    ("Khulna", 5, ("Sonadanga", "Boyra", "Khalishpur")),
    ("Rajshahi", 5, ("Shaheb Bazar", "Uposhohor", "Kazla")),
    ("Cumilla", 4, ("Kandirpar", "Tomsom Bridge")),
    ("Barishal", 3, ("Sadar Road", "Nathullabad")),
    ("Rangpur", 3, ("Jahaj Company More", "Dhap")),
    ("Mymensingh", 4, ("Ganginarpar", "Charpara")),
)
EMAIL_DOMAINS = ("gmail.com", "gmail.com", "gmail.com", "yahoo.com", "outlook.com")
COURIERS = (("Pathao", 30), ("RedX", 25), ("Steadfast", 25), ("Sundarban Courier", 10))
PAYMENT_WEIGHTS = (45, 30, 10, 12, 3)  # same order as PAYMENT_METHODS
RETURN_REASONS = (
    ("Damaged on arrival", 25),
    ("Wrong size", 20),
    ("Wrong item delivered", 15),
    ("Not as described", 20),
    ("Changed my mind", 12),
    ("Late delivery", 8),
)

# category -> (description, brands, items); item = (name, min price, max price, variants)
Item = tuple[str, int, int, tuple[str, ...]]
CATALOG: dict[str, tuple[str, tuple[str, ...], tuple[Item, ...]]] = {
    "Mobile Phones": (
        "Smartphones, feature phones and accessories",
        ("Samsung", "Xiaomi", "Realme", "Walton", "Symphony"),
        (
            ("Smartphone", 9000, 65000, ("64GB", "128GB", "256GB")),
            ("Feature Phone", 1200, 3000, ("Black", "Blue")),
            ("Power Bank", 1200, 3500, ("10000mAh", "20000mAh")),
            ("Earbuds", 1500, 6000, ("Black", "White")),
        ),
    ),
    "Computers": (
        "Laptops, monitors and peripherals",
        ("HP", "Lenovo", "Asus", "Walton", "Dell"),
        (
            ("Laptop", 45000, 150000, ("8GB/256GB", "16GB/512GB")),
            ("Monitor", 9000, 35000, ('22"', '24"', '27"')),
            ("Keyboard", 600, 4500, ("Wired", "Wireless")),
            ("Mouse", 350, 2500, ("Wired", "Wireless")),
        ),
    ),
    "Home Appliances": (
        "Kitchen and household appliances",
        ("Walton", "Miyako", "Vision", "Jamuna", "Singer"),
        (
            ("Rice Cooker", 2200, 6500, ("1.8L", "2.8L")),
            ("Blender", 2500, 7000, ("750W", "1000W")),
            ("Refrigerator", 28000, 95000, ("240L", "320L", "400L")),
            ("Ceiling Fan", 2800, 6500, ('48"', '56"')),
            ("Electric Kettle", 900, 2500, ("1.5L", "1.8L")),
        ),
    ),
    "Fashion": (
        "Clothing and footwear",
        ("Aarong", "Yellow", "Ecstasy", "Sailor", "Richman"),
        (
            ("Panjabi", 1500, 6500, ("M", "L", "XL")),
            ("Saree", 2500, 15000, ("Cotton", "Silk", "Jamdani")),
            ("Kurti", 900, 3500, ("S", "M", "L")),
            ("Polo Shirt", 800, 2500, ("M", "L", "XL")),
            ("Sneakers", 2500, 8000, ("41", "42", "43")),
        ),
    ),
    "Beauty & Personal Care": (
        "Skin care, hair care and body care",
        ("Lux", "Ponds", "Garnier", "Nivea", "Dove"),
        (
            ("Face Wash", 250, 900, ("100ml", "150ml")),
            ("Moisturizer", 400, 1800, ("50ml", "100ml")),
            ("Body Lotion", 350, 1200, ("200ml", "400ml")),
            ("Shampoo", 300, 950, ("180ml", "340ml")),
        ),
    ),
    "Groceries": (
        "Rice, oil, lentils and other daily essentials",
        ("Pran", "ACI", "Teer", "Radhuni", "Fresh"),
        (
            ("Miniket Rice", 380, 950, ("5kg", "10kg")),
            ("Soybean Oil", 850, 1000, ("5L",)),
            ("Red Lentils", 120, 160, ("1kg", "2kg")),
            ("Tea", 180, 600, ("200g", "400g")),
            ("Spice Mix", 60, 180, ("Biryani", "Beef Curry", "Chicken Curry")),
        ),
    ),
    "Books & Stationery": (
        "Books, notebooks and office supplies",
        ("Matador", "Deli", "Faber-Castell", "Casio", "Nova"),
        (
            ("Notebook", 80, 350, ("A5", "A4")),
            ("Ball Pen Pack", 60, 250, ("10 pcs", "20 pcs")),
            ("Geometry Box", 150, 600, ("Standard", "Premium")),
            ("Scientific Calculator", 900, 2500, ("Standard",)),
        ),
    ),
    "Sports & Outdoors": (
        "Cricket, football and fitness gear",
        ("Gray-Nicolls", "SS", "Nivia", "Yonex", "Cosco"),
        (
            ("Cricket Bat", 2500, 12000, ("English Willow", "Kashmir Willow")),
            ("Football", 900, 3500, ("Size 4", "Size 5")),
            ("Badminton Racket", 1200, 6000, ("Light", "Standard")),
            ("Yoga Mat", 700, 2200, ("6mm", "8mm")),
        ),
    ),
}

# --------------------------------------------------------------------------- generation

_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_DAY = timedelta(days=1)


def _ts(value: datetime) -> str:
    return value.strftime(_TIME_FORMAT)


def _round_price(value: float) -> float:
    step = 50 if value >= 5000 else 10
    return float(max(step, round(value / step) * step))


@dataclass(slots=True)
class _Ids:
    """Integer ids shared by all tenants, so they are unique across tenants."""

    next: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TABLES, 1))

    def take(self, table: str) -> int:
        value = self.next[table]
        self.next[table] = value + 1
        return value


@dataclass(slots=True)
class _Rows:
    tables: dict[str, list[tuple[Any, ...]]] = field(
        default_factory=lambda: {t: [] for t in TABLES}
    )

    def add(self, table: str, row: tuple[Any, ...]) -> None:
        self.tables[table].append(row)


@dataclass(frozen=True, slots=True)
class _Product:
    id: int
    price: float
    category: str


@dataclass(frozen=True, slots=True)
class _Customer:
    id: int
    city: str
    address: str
    created: datetime


class _TenantShop:
    """Generates one tenant's rows."""

    def __init__(
        self, tenant: str, volumes: Volumes, *, seed: int, now: datetime, months: int, ids: _Ids
    ) -> None:
        self.tenant = tenant
        self.volumes = volumes
        self.now = now
        self.start = now - timedelta(days=round(months * 30.4375))
        self.ids = ids
        self.fake = Faker("en_US")
        self.fake.seed_instance(f"{seed}:{tenant}")
        self.rng: random.Random = self.fake.random
        self.rows = _Rows()

    # ------------------------------------------------------------------ catalog

    def build(self) -> _Rows:
        products = self._products(self._categories())
        customers = self._customers()
        self._orders(products, customers)
        return self.rows

    def _categories(self) -> dict[str, int]:
        ids = {}
        for name, (description, _, _) in CATALOG.items():
            ids[name] = self.ids.take("categories")
            self.rows.add("categories", (ids[name], self.tenant, name, description))
        return ids

    def _products(self, categories: dict[str, int]) -> list[_Product]:
        combos = [
            (category, brand, item, variant)
            for category, (_, brands, items) in CATALOG.items()
            for brand in brands
            for item in items
            for variant in item[3]
        ]
        if self.volumes.products > len(combos):
            raise ValueError(f"at most {len(combos)} products are available")
        products = []
        for n, (category, brand, item, variant) in enumerate(
            self.rng.sample(combos, self.volumes.products), start=1
        ):
            name, low, high, variants = item
            step_up = 1 + 0.18 * variants.index(variant)  # bigger variants cost more
            price = _round_price(self.rng.uniform(low, high) * step_up)
            product_id = self.ids.take("products")
            created = self.start - timedelta(days=self.rng.randint(1, 400))
            stock = 0 if self.rng.random() < 0.06 else self.rng.randint(1, 250)
            active = 0 if self.rng.random() < 0.04 else 1
            self.rows.add(
                "products",
                (
                    product_id,
                    self.tenant,
                    categories[category],
                    f"{category[:3].upper()}-{n:04d}",
                    f"{brand} {name} {variant}",
                    brand,
                    price,
                    stock,
                    active,
                    _ts(created),
                ),
            )
            products.append(_Product(product_id, price, category))
        return products

    # ------------------------------------------------------------------ customers

    def _customers(self) -> list[_Customer]:
        cities = [c[0] for c in CITIES]
        weights = [c[1] for c in CITIES]
        areas = {c[0]: c[2] for c in CITIES}
        span = int((self.now - self.start).total_seconds()) + 365 * 86400
        customers = []
        for n in range(self.volumes.customers):
            first, last = self.rng.choice(FIRST_NAMES), self.rng.choice(LAST_NAMES)
            city = self.rng.choices(cities, weights)[0]
            address = (
                f"House {self.rng.randint(1, 120)}, Road {self.rng.randint(1, 30)}, "
                f"{self.rng.choice(areas[city])}"
            )
            created = self.start - timedelta(days=365) + timedelta(seconds=self.rng.randrange(span))
            customer_id = self.ids.take("customers")
            handle = f"{first}.{last}{n + 1}".lower()
            phone = f"+8801{self.rng.choice('3456789')}{self.rng.randrange(10**8):08d}"
            self.rows.add(
                "customers",
                (
                    customer_id,
                    self.tenant,
                    f"{first} {last}",
                    f"{handle}@{self.rng.choice(EMAIL_DOMAINS)}",
                    phone,
                    city,
                    address,
                    _ts(created),
                ),
            )
            customers.append(_Customer(customer_id, city, address, created))
        customers.sort(key=lambda c: c.created)
        return customers

    # ------------------------------------------------------------------ orders

    def _order_times(self) -> list[datetime]:
        """Placement times: growing over the window, evenings busier than mornings."""
        span = (self.now - self.start).total_seconds()
        hours = list(range(24))
        hour_weights = [1 if h < 8 else 3 if h < 18 else 5 for h in hours]
        times: list[datetime] = []
        while len(times) < self.volumes.orders:
            share = self.rng.random()
            if self.rng.random() > (1 + 0.6 * share) / 1.6:  # newer months get more orders
                continue
            day = self.start + timedelta(seconds=share * span)
            hour = self.rng.choices(hours, hour_weights)[0]
            placed = datetime.combine(day.date(), time(hour, self.rng.randrange(60)))
            if self.start <= placed < self.now - timedelta(minutes=5):
                times.append(placed.replace(second=self.rng.randrange(60)))
        return sorted(times)

    def _orders(self, products: Sequence[_Product], customers: Sequence[_Customer]) -> None:
        loyalty = [self.rng.expovariate(1.0) for _ in customers]  # repeat buyers
        # Best sellers: random appeal, damped by price (rice sells more often than fridges).
        popularity = [self.rng.lognormvariate(0, 1) * (1000 / p.price) ** 0.7 for p in products]
        joined = [c.created for c in customers]
        for n, placed in enumerate(self._order_times()):
            # Only customers registered before the order; fall back to the oldest account.
            eligible = max(1, bisect.bisect_right(joined, placed))
            customer = self.rng.choices(customers[:eligible], loyalty[:eligible])[0]
            self._order(f"ORD-{100001 + n}", placed, customer, products, popularity)

    def _order(
        self,
        number: str,
        placed: datetime,
        customer: _Customer,
        products: Sequence[_Product],
        popularity: Sequence[float],
    ) -> None:
        order_id = self.ids.take("orders")
        count = min(len(products), self.rng.choices((1, 2, 3, 4), (55, 28, 12, 5))[0])
        chosen: dict[int, _Product] = {}
        while len(chosen) < count:
            product = self.rng.choices(products, popularity)[0]
            chosen[product.id] = product
        items = []
        for product in chosen.values():
            quantity = self.rng.choice((1, 1, 2, 3)) if product.category == "Groceries" else 1
            if self.rng.random() < 0.08:
                quantity += 1
            item_id = self.ids.take("order_items")
            line_total = product.price * quantity
            items.append((item_id, line_total))
            self.rows.add(
                "order_items",
                (item_id, self.tenant, order_id, product.id, quantity, product.price, line_total),
            )

        subtotal = sum(total for _, total in items)
        promo = self.rng.random() < 0.2
        discount = _round_price(subtotal * self.rng.uniform(0.05, 0.15)) if promo else 0.0
        discount = min(discount, subtotal)
        fee = 0.0 if subtotal >= 5000 else 60.0 if customer.city == "Dhaka" else 120.0
        total = subtotal - discount + fee
        method = self.rng.choices(PAYMENT_METHODS, PAYMENT_WEIGHTS)[0]

        status, cancelled_at = self._timeline(order_id, placed, customer, method, items, total)
        self.rows.add(
            "orders",
            (
                order_id,
                self.tenant,
                number,
                customer.id,
                status,
                _ts(placed),
                subtotal,
                discount,
                fee,
                total,
                customer.city,
                customer.address,
                _ts(cancelled_at) if cancelled_at else None,
            ),
        )

    def _timeline(
        self,
        order_id: int,
        placed: datetime,
        customer: _Customer,
        method: str,
        items: Sequence[tuple[int, float]],
        total: float,
    ) -> tuple[str, datetime | None]:
        """Shipment, payment and return rows; returns the order status and cancel time."""
        prepaid = method != "cash_on_delivery"
        paid_at = (
            min(placed + timedelta(minutes=self.rng.randint(1, 30)), self.now) if prepaid else None
        )
        payment: tuple[str, datetime | None]
        if self.rng.random() < 0.08:  # cancelled before shipping
            cancelled = min(placed + timedelta(hours=self.rng.uniform(0.5, 30)), self.now)
            if not prepaid:
                payment = ("cancelled", None)
            elif self.rng.random() < 0.4:
                payment = ("failed", None)
            else:
                payment = ("refunded", paid_at)
            self._payment(order_id, method, payment, total)
            return "cancelled", cancelled

        processing = placed + timedelta(hours=self.rng.uniform(0.5, 6))
        shipped = processing + timedelta(hours=self.rng.uniform(4, 48))
        in_dhaka = customer.city == "Dhaka"
        transit_days = self.rng.uniform(0.5, 2) if in_dhaka else self.rng.uniform(2, 5)
        delivered = shipped + timedelta(days=transit_days)

        if self.now < processing:
            status = "pending"
        elif self.now < shipped:
            status = "processing"
        elif self.now < delivered:
            status = "shipped"
        else:
            status = "delivered"

        if status in ("shipped", "delivered"):
            courier = self.rng.choices([c[0] for c in COURIERS], [c[1] for c in COURIERS])[0]
            self.rows.add(
                "shipments",
                (
                    self.ids.take("shipments"),
                    self.tenant,
                    order_id,
                    courier,
                    self.fake.bothify("??##########").upper(),
                    "delivered" if status == "delivered" else "in_transit",
                    _ts(shipped),
                    _ts(delivered) if status == "delivered" else None,
                ),
            )

        if prepaid:
            payment = ("paid", paid_at)
        elif status == "delivered":
            payment = ("paid", delivered)
        else:
            payment = ("pending", None)
        self._payment(order_id, method, payment, total)

        if status == "delivered" and self.rng.random() < 0.07:
            status = self._return(order_id, delivered, items)
        return status, None

    def _payment(
        self, order_id: int, method: str, payment: tuple[str, datetime | None], total: float
    ) -> None:
        status, paid_at = payment
        self.rows.add(
            "payments",
            (
                self.ids.take("payments"),
                self.tenant,
                order_id,
                method,
                status,
                total,
                _ts(paid_at) if paid_at else None,
            ),
        )

    def _return(
        self, order_id: int, delivered: datetime, items: Sequence[tuple[int, float]]
    ) -> str:
        """A return request for one item; the order is "returned" once the return is accepted."""
        requested = delivered + timedelta(days=self.rng.uniform(0.5, 6))
        if requested >= self.now:
            return "delivered"
        item_id, line_total = self.rng.choice(items)
        reason = self.rng.choices([r[0] for r in RETURN_REASONS], [r[1] for r in RETURN_REASONS])[0]
        resolved = requested + timedelta(days=self.rng.uniform(1, 5))
        if resolved >= self.now:
            status, refund, resolved_at = "requested", None, None
        else:
            status = self.rng.choices(("refunded", "approved", "rejected"), (70, 10, 20))[0]
            refund = None if status == "rejected" else line_total
            resolved_at = resolved
        self.rows.add(
            "returns",
            (
                self.ids.take("returns"),
                self.tenant,
                order_id,
                item_id,
                reason,
                status,
                refund,
                _ts(requested),
                _ts(resolved_at) if resolved_at else None,
            ),
        )
        return "returned" if status in ("approved", "refunded") else "delivered"


# --------------------------------------------------------------------------- public API


def seed_shop_database(
    path: Path,
    *,
    tenants: Mapping[str, Volumes] = DEFAULT_TENANTS,
    seed: int = 42,
    today: date | None = None,
    months: int = 18,
    overwrite: bool = False,
) -> dict[str, dict[str, int]]:
    """Create the shop database at ``path``; return row counts per tenant and table.

    The file is built next to ``path`` and moved into place at the end, so a failed run
    never leaves a half-written database. ``today`` (default: the current date) anchors the
    18-month order history; "now" is 18:00 on that day.
    """
    if not tenants:
        raise ValueError("at least one tenant is needed")
    if months <= 0:
        raise ValueError("months must be > 0")
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} already exists")
    now = datetime.combine(today or date.today(), time(18, 0))
    path.parent.mkdir(parents=True, exist_ok=True)
    building = path.with_name(f"{path.name}.building")
    building.unlink(missing_ok=True)

    ids = _Ids()
    connection = sqlite3.connect(building)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA)
        for tenant, volumes in tenants.items():
            rows = _TenantShop(tenant, volumes, seed=seed, now=now, months=months, ids=ids).build()
            for table in TABLES:
                if rows.tables[table]:
                    width = len(rows.tables[table][0])
                    marks = ", ".join("?" * width)
                    connection.executemany(
                        f"INSERT INTO {table} VALUES ({marks})",  # noqa: S608 - fixed names
                        rows.tables[table],
                    )
        connection.commit()
        counts = row_counts(connection)
    except BaseException:
        connection.close()
        building.unlink(missing_ok=True)
        raise
    connection.close()
    try:
        os.replace(building, path)  # fails on Windows while another process has the file open
    except OSError:
        building.unlink(missing_ok=True)
        raise
    return counts


def row_counts(connection: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """Rows per tenant and table."""
    counts: dict[str, dict[str, int]] = {}
    for table in TABLES:
        query = f"SELECT tenant_id, count(*) FROM {table} GROUP BY tenant_id"  # noqa: S608
        for tenant, count in connection.execute(query):
            counts.setdefault(tenant, dict.fromkeys(TABLES, 0))[table] = count
    return counts


def readonly_uri(path: Path) -> str:
    """``file:`` URI that opens ``path`` read-only.

    ``as_uri`` percent-encodes the path: a raw ``#`` or ``?`` in a folder name would
    otherwise end the file name and open a different file.
    """
    return f"{path.resolve().as_uri()}?mode=ro"


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open the shop database read-only (``mode=ro``): writes fail with ``OperationalError``."""
    if not path.exists():
        raise FileNotFoundError(path)
    connection = sqlite3.connect(readonly_uri(path), uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection

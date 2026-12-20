"""Hand-written Text-to-SQL examples for the demo shop schema (see :mod:`.seed`).

They are loaded as approved ``SQLExample`` rows by ``scripts/load_sql_examples.py`` and shown
to the SQL model as few-shot examples. Rules they follow, because the model copies them:

* SQLite only: dates are ``'YYYY-MM-DD HH:MM:SS'`` text, compared with ``date('now', ...)``.
* No ``tenant_id``: the validator adds the tenant filter to every table (Prompt 8.5).
* Revenue leaves out cancelled and returned orders.
* No personal data in the output (names, e-mails, phones, addresses): the bot may be talking
  to a customer.
* Relative periods are whole past months or the last N days, never "this month", which is
  empty on the 1st.
"""

from __future__ import annotations

from typing import NamedTuple


class ShopExample(NamedTuple):
    key: str  # stable name: the example's id is derived from it
    question: str
    sql: str


SHOP_EXAMPLES: tuple[ShopExample, ...] = (
    ShopExample(
        "orders_by_status_last_month",
        "How many orders were placed last month, by status?",
        """SELECT status, COUNT(*) AS orders
FROM orders
WHERE order_date >= date('now', 'start of month', '-1 month')
  AND order_date < date('now', 'start of month')
GROUP BY status
ORDER BY orders DESC""",
    ),
    ShopExample(
        "delivered_last_month",
        "How many orders were delivered last month?",
        """SELECT COUNT(*) AS delivered_orders
FROM shipments
WHERE status = 'delivered'
  AND delivered_at >= date('now', 'start of month', '-1 month')
  AND delivered_at < date('now', 'start of month')""",
    ),
    ShopExample(
        "monthly_revenue_12_months",
        "Show monthly revenue for the last 12 months.",
        """SELECT strftime('%Y-%m', order_date) AS month,
       COUNT(*) AS orders,
       ROUND(SUM(total), 2) AS revenue_bdt
FROM orders
WHERE order_date >= date('now', 'start of month', '-11 months')
  AND status NOT IN ('cancelled', 'returned')
GROUP BY month
ORDER BY month""",
    ),
    ShopExample(
        "top_products_90_days",
        "What are the 10 best-selling products in the last 90 days?",
        """SELECT p.name, p.brand,
       SUM(oi.quantity) AS units_sold,
       ROUND(SUM(oi.line_total), 2) AS revenue_bdt
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
JOIN products AS p ON p.id = oi.product_id
WHERE o.order_date >= date('now', '-90 days')
  AND o.status NOT IN ('cancelled', 'returned')
GROUP BY p.id, p.name, p.brand
ORDER BY units_sold DESC
LIMIT 10""",
    ),
    ShopExample(
        "revenue_by_category_6_months",
        "Which categories brought in the most revenue over the last 6 months?",
        """SELECT c.name AS category, ROUND(SUM(oi.line_total), 2) AS revenue_bdt
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
JOIN products AS p ON p.id = oi.product_id
JOIN categories AS c ON c.id = p.category_id
WHERE o.order_date >= date('now', '-6 months')
  AND o.status NOT IN ('cancelled', 'returned')
GROUP BY c.id, c.name
ORDER BY revenue_bdt DESC""",
    ),
    ShopExample(
        "average_order_value_by_city",
        "What is the average order value in each city?",
        """SELECT shipping_city AS city,
       COUNT(*) AS orders,
       ROUND(AVG(total), 2) AS avg_order_value_bdt
FROM orders
WHERE status NOT IN ('cancelled', 'returned')
GROUP BY shipping_city
ORDER BY orders DESC""",
    ),
    ShopExample(
        "order_status_lookup",
        "What is the status of order ORD-100010?",
        """SELECT o.order_number, o.status, o.order_date, o.total AS total_bdt,
       s.courier, s.status AS shipment_status, s.shipped_at, s.delivered_at
FROM orders AS o
LEFT JOIN shipments AS s ON s.order_id = o.id
WHERE o.order_number = 'ORD-100010'""",
    ),
    ShopExample(
        "orders_waiting_to_ship",
        "How many orders are still waiting to be shipped?",
        """SELECT COUNT(*) AS waiting_orders
FROM orders
WHERE status IN ('pending', 'processing')""",
    ),
    ShopExample(
        "payment_methods_last_month",
        "Which payment methods did customers use last month?",
        """SELECT p.method, COUNT(*) AS payments, ROUND(SUM(p.amount), 2) AS amount_bdt
FROM payments AS p
JOIN orders AS o ON o.id = p.order_id
WHERE o.order_date >= date('now', 'start of month', '-1 month')
  AND o.order_date < date('now', 'start of month')
GROUP BY p.method
ORDER BY payments DESC""",
    ),
    ShopExample(
        "return_rate_by_category",
        "What is the return rate for each category?",
        """SELECT c.name AS category,
       COUNT(DISTINCT oi.id) AS items_sold,
       COUNT(DISTINCT r.order_item_id) AS items_returned,
       ROUND(100.0 * COUNT(DISTINCT r.order_item_id) / COUNT(DISTINCT oi.id), 1)
           AS return_rate_pct
FROM order_items AS oi
JOIN products AS p ON p.id = oi.product_id
JOIN categories AS c ON c.id = p.category_id
LEFT JOIN returns AS r ON r.order_item_id = oi.id
GROUP BY c.id, c.name
ORDER BY return_rate_pct DESC""",
    ),
    ShopExample(
        "return_reasons",
        "What are the most common reasons for returns?",
        """SELECT reason, COUNT(*) AS returns
FROM returns
GROUP BY reason
ORDER BY returns DESC""",
    ),
    ShopExample(
        "refunds_last_month",
        "How much money was refunded last month?",
        """SELECT COUNT(*) AS refunds, ROUND(COALESCE(SUM(refund_amount), 0), 2) AS refunded_bdt
FROM returns
WHERE status = 'refunded'
  AND resolved_at >= date('now', 'start of month', '-1 month')
  AND resolved_at < date('now', 'start of month')""",
    ),
    ShopExample(
        "repeat_customers",
        "How many customers have ordered more than once?",
        """SELECT COUNT(*) AS repeat_customers
FROM (
    SELECT customer_id
    FROM orders
    WHERE status <> 'cancelled'
    GROUP BY customer_id
    HAVING COUNT(*) > 1
)""",
    ),
    ShopExample(
        "new_customers_per_month",
        "How many new customers signed up each month over the last 6 months?",
        """SELECT strftime('%Y-%m', created_at) AS month, COUNT(*) AS new_customers
FROM customers
WHERE created_at >= date('now', 'start of month', '-5 months')
GROUP BY month
ORDER BY month""",
    ),
    ShopExample(
        "lowest_stock_products",
        "Which listed products have the lowest stock?",
        """SELECT sku, name, brand, stock_quantity
FROM products
WHERE is_active = 1
ORDER BY stock_quantity ASC, name
LIMIT 10""",
    ),
    ShopExample(
        "courier_delivery_time",
        "What is the average delivery time of each courier?",
        """SELECT courier,
       COUNT(*) AS deliveries,
       ROUND(AVG(julianday(delivered_at) - julianday(shipped_at)), 1) AS avg_days
FROM shipments
WHERE status = 'delivered'
GROUP BY courier
ORDER BY avg_days""",
    ),
    ShopExample(
        "revenue_growth_month_over_month",
        "How did revenue change month over month in the last 6 months?",
        """WITH monthly AS (
    SELECT strftime('%Y-%m', order_date) AS month, SUM(total) AS revenue
    FROM orders
    WHERE order_date >= date('now', 'start of month', '-6 months')
      AND order_date < date('now', 'start of month')
      AND status NOT IN ('cancelled', 'returned')
    GROUP BY month
)
SELECT month,
       ROUND(revenue, 2) AS revenue_bdt,
       ROUND(100.0 * (revenue - LAG(revenue) OVER (ORDER BY month))
             / LAG(revenue) OVER (ORDER BY month), 1) AS growth_pct
FROM monthly
ORDER BY month""",
    ),
    ShopExample(
        "bn_sales_last_7_days",
        "গত ৭ দিনে মোট কত টাকার বিক্রি হয়েছে?",
        """SELECT COUNT(*) AS orders, ROUND(COALESCE(SUM(total), 0), 2) AS revenue_bdt
FROM orders
WHERE order_date >= date('now', '-7 days')
  AND status NOT IN ('cancelled', 'returned')""",
    ),
    ShopExample(
        "bn_top_categories_by_units",
        "কোন ক্যাটাগরির পণ্য সবচেয়ে বেশি বিক্রি হয়েছে?",
        """SELECT c.name AS category, SUM(oi.quantity) AS units_sold
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
JOIN products AS p ON p.id = oi.product_id
JOIN categories AS c ON c.id = p.category_id
WHERE o.status NOT IN ('cancelled', 'returned')
GROUP BY c.id, c.name
ORDER BY units_sold DESC
LIMIT 5""",
    ),
    ShopExample(
        "bn_customers_in_dhaka",
        "ঢাকায় আমাদের কতজন গ্রাহক আছে?",
        """SELECT COUNT(*) AS customers
FROM customers
WHERE city = 'Dhaka'""",
    ),
)

-- Example template — replace with production ClickHouse schema
-- Metric: blended_cac (ClickHouse SQL Dialect)
-- Formula: total_paid_ad_spend_usd / total_new_customers

WITH daily_spend AS (
    SELECT
        report_date,
        sum(spend_usd) AS total_spend_usd
    FROM marts.mart_ad_spend_daily
    WHERE report_date >= today() - 30
    GROUP BY report_date
),
daily_customers AS (
    SELECT
        order_date AS report_date,
        sum(new_customers) AS total_new_customers
    FROM marts.mart_orders_cohorts
    WHERE order_date >= today() - 30
    GROUP BY order_date
)
SELECT
    coalesce(s.report_date, c.report_date) AS report_date,
    coalesce(s.total_spend_usd, 0.0) AS total_spend_usd,
    coalesce(c.total_new_customers, 0) AS total_new_customers,
    if(
        coalesce(c.total_new_customers, 0) = 0,
        0.0,
        coalesce(s.total_spend_usd, 0.0) / coalesce(c.total_new_customers, 0)
    ) AS blended_cac_usd
FROM daily_spend AS s
FULL OUTER JOIN daily_customers AS c
    ON s.report_date = c.report_date
ORDER BY report_date DESC;

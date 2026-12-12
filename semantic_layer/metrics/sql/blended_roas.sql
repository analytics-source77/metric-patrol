-- Example template — replace with production ClickHouse schema
-- Metric: blended_roas (ClickHouse SQL Dialect)
-- Formula: total_net_revenue_usd / total_paid_ad_spend_usd

WITH daily_spend AS (
    SELECT
        report_date,
        sum(spend_usd) AS total_spend_usd
    FROM marts.mart_ad_spend_daily
    WHERE report_date >= today() - 30
    GROUP BY report_date
),
daily_revenue AS (
    SELECT
        order_date AS report_date,
        sum(net_revenue_usd) AS total_net_revenue_usd
    FROM marts.mart_orders_cohorts
    WHERE order_date >= today() - 30
    GROUP BY order_date
)
SELECT
    coalesce(s.report_date, r.report_date) AS report_date,
    coalesce(s.total_spend_usd, 0.0) AS total_spend_usd,
    coalesce(r.total_net_revenue_usd, 0.0) AS total_net_revenue_usd,
    if(
        coalesce(s.total_spend_usd, 0.0) = 0,
        0.0,
        coalesce(r.total_net_revenue_usd, 0.0) / coalesce(s.total_spend_usd, 0.0)
    ) AS blended_roas
FROM daily_spend AS s
FULL OUTER JOIN daily_revenue AS r
    ON s.report_date = r.report_date
ORDER BY report_date DESC;

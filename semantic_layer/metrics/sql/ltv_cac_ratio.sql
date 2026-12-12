-- Example template — replace with production ClickHouse schema
-- Metric: ltv_cac_ratio (ClickHouse SQL Dialect)
-- Formula: weighted_realized_ltv_12m_usd / blended_cac_usd

WITH cohort_spend AS (
    SELECT
        toStartOfMonth(report_date) AS cohort_month,
        sum(spend_usd) AS total_spend_usd
    FROM marts.mart_ad_spend_daily
    WHERE report_date >= addMonths(toStartOfMonth(today()), -12)
    GROUP BY cohort_month
),
cohort_ltv AS (
    SELECT
        cohort_month,
        sum(new_customers) AS cohort_new_customers,
        if(
            sum(new_customers) = 0,
            0.0,
            sum(realized_ltv_12m_usd * new_customers) / sum(new_customers)
        ) AS weighted_realized_ltv_12m_usd
    FROM marts.mart_orders_cohorts
    WHERE cohort_month >= addMonths(toStartOfMonth(today()), -12)
    GROUP BY cohort_month
)
SELECT
    l.cohort_month AS cohort_month,
    l.cohort_new_customers AS cohort_new_customers,
    coalesce(s.total_spend_usd, 0.0) AS total_spend_usd,
    l.weighted_realized_ltv_12m_usd AS weighted_realized_ltv_12m_usd,
    if(
        l.cohort_new_customers = 0,
        0.0,
        coalesce(s.total_spend_usd, 0.0) / l.cohort_new_customers
    ) AS blended_cac_usd,
    if(
        if(
            l.cohort_new_customers = 0,
            0.0,
            coalesce(s.total_spend_usd, 0.0) / l.cohort_new_customers
        ) = 0,
        0.0,
        l.weighted_realized_ltv_12m_usd
            / if(
                l.cohort_new_customers = 0,
                0.0,
                coalesce(s.total_spend_usd, 0.0) / l.cohort_new_customers
            )
    ) AS ltv_cac_ratio
FROM cohort_ltv AS l
LEFT JOIN cohort_spend AS s
    ON l.cohort_month = s.cohort_month
ORDER BY cohort_month DESC;

WITH today_prices AS (
    SELECT item, account_name,
           CAST(REPLACE(REPLACE(SPLIT_PART(REPLACE(final_sku_price, '$', ''), '/', 1), ',', ''), ' ', '') AS NUMERIC) as val
    FROM hhp_retail_com
    WHERE DATE(crawl_strdatetime::timestamp) = %s
    AND final_sku_price IS NOT NULL
    AND final_sku_price LIKE '$%%'
    AND final_sku_price !~ '[a-zA-Z]'
    AND REPLACE(REPLACE(SPLIT_PART(REPLACE(final_sku_price, '$', ''), '/', 1), ',', ''), ' ', '') ~ '^[0-9.]+$'
),
hist_prices AS (
    SELECT item, account_name,
           CAST(REPLACE(REPLACE(SPLIT_PART(REPLACE(final_sku_price, '$', ''), '/', 1), ',', ''), ' ', '') AS NUMERIC) as val
    FROM hhp_retail_com
    WHERE EXISTS (SELECT 1 FROM today_prices t WHERE t.item = hhp_retail_com.item AND t.account_name = hhp_retail_com.account_name)
    AND DATE(crawl_strdatetime::timestamp) >= %s::date - INTERVAL '7 days'
    AND DATE(crawl_strdatetime::timestamp) <= %s
    AND final_sku_price IS NOT NULL
    AND final_sku_price LIKE '$%%'
    AND final_sku_price !~ '[a-zA-Z]'
    AND REPLACE(REPLACE(SPLIT_PART(REPLACE(final_sku_price, '$', ''), '/', 1), ',', ''), ' ', '') ~ '^[0-9.]+$'
),
medians AS (
    SELECT item, account_name,
           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY val) as median_val
    FROM hist_prices
    WHERE val > 0
    GROUP BY item, account_name
)
SELECT DISTINCT t.item, m.median_val
FROM today_prices t
JOIN medians m ON t.item = m.item AND t.account_name = m.account_name
WHERE t.val > 0 AND m.median_val > 0
AND ABS(t.val - m.median_val) / m.median_val > 0.5

-- Apply after deploying the SEA TV Amazon history implementation.
-- This adds only the SEA TV rule and preserves all existing rule IDs.
DO $$
BEGIN

UPDATE public.monitoring_validation_rules
SET detail_name = 'Amazon 최근 10일 이력 기준 리뷰본문 누락',
    date_column = 'crawl_datetime', product_line = 'tv',
    field1 = 'detailed_review_content',
    field2 = 'star_rating|count_of_star_ratings|count_of_reviews',
    validation_type = 'amazon_review_body_history',
    error_message = '최근 10일 내 리뷰본문이 있었으나 현재 누락되었거나, 과거 수집 이력 없이 별점·평가/리뷰 수만 있습니다.',
    select_fields = 'issue_type|star_rating|count_of_star_ratings|count_of_reviews|detailed_review_content|previous_source_date',
    query = 'Application-enforced Amazon history rule; copy query generated at runtime.',
    sort_order = 200, is_active = TRUE
WHERE rule_type = 'crossfield' AND section_code = 'tv_retail'
  AND table_name = 'tv_retail_com' AND detail_code = 'tv_amazon_review_body_history'
  AND LOWER(BTRIM(retailer)) = 'amazon';

INSERT INTO public.monitoring_validation_rules (
    rule_type, section_code, section_name, detail_code, detail_name,
    table_name, date_column, product_line, retailer, field1, field2,
    validation_type, error_message, select_fields, query, sort_order,
    is_active, created_at, created_id
)
SELECT 'crossfield', 'tv_retail', 'TV', 'tv_amazon_review_body_history',
    'Amazon 최근 10일 이력 기준 리뷰본문 누락', 'tv_retail_com', 'crawl_datetime', 'tv',
    'Amazon', 'detailed_review_content', 'star_rating|count_of_star_ratings|count_of_reviews',
    'amazon_review_body_history',
    '최근 10일 내 리뷰본문이 있었으나 현재 누락되었거나, 과거 수집 이력 없이 별점·평가/리뷰 수만 있습니다.',
    'issue_type|star_rating|count_of_star_ratings|count_of_reviews|detailed_review_content|previous_source_date',
    'Application-enforced Amazon history rule; copy query generated at runtime.',
    200, TRUE, NOW(), 'seed_sea_amazon_review_body_history'
WHERE NOT EXISTS (
    SELECT 1 FROM public.monitoring_validation_rules
    WHERE rule_type = 'crossfield' AND section_code = 'tv_retail'
      AND table_name = 'tv_retail_com' AND detail_code = 'tv_amazon_review_body_history'
      AND LOWER(BTRIM(retailer)) = 'amazon'
);

    IF (SELECT COUNT(*) FROM public.monitoring_validation_rules
        WHERE rule_type = 'crossfield' AND section_code = 'tv_retail'
          AND table_name = 'tv_retail_com' AND detail_code = 'tv_amazon_review_body_history'
          AND LOWER(BTRIM(retailer)) = 'amazon' AND is_active IS TRUE) <> 1 THEN
        RAISE EXCEPTION 'Expected one active SEA Amazon history rule';
    END IF;
END $$;

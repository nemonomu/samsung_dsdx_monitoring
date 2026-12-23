-- 코드 배포 후 운영 모니터링 DB에서 실행합니다. 기존 이력 규칙의 ID와 정상 처리 내역을 유지합니다.
-- SEA TV, SEG TV/REF, SIEL TV/REF/LDY Amazon 전용입니다. 원본 수집 데이터는 변경하지 않습니다.
DO $amazon$
DECLARE
    src record;
    check_spec record;
    rule_code text;
    sections text[] := '{}';
    body_fields constant text := 'star_rating|count_of_star_ratings|detailed_review_content';
BEGIN
    -- 기존 10일 규칙을 기준으로 정확한 테이블, 제품군과 날짜 컬럼을 사용합니다.
    FOR src IN
        SELECT r.*
        FROM public.monitoring_validation_rules r
        JOIN (VALUES
            ('tv',       'tv_retail',       'tv_retail_com'),
            ('seg_tv',   'seg_tv_retail',   'dx_seg.dx_seg_tv_retail_com'),
            ('seg_ref',  'seg_ref_retail',  'dx_seg.dx_seg_ref_retail_com'),
            ('siel_tv',  'siel_tv_retail',  'dx_siel.dx_siel_tv_retail_com'),
            ('siel_ref', 'siel_ref_retail', 'dx_siel.dx_siel_ref_retail_com'),
            ('siel_ldy', 'siel_ldy_retail', 'dx_siel.dx_siel_ldy_retail_com')
        ) AS scope(product_line, section_code, table_name)
          ON r.section_code = scope.section_code AND r.table_name = scope.table_name
         AND r.product_line = scope.product_line
         AND r.detail_code = scope.product_line || '_amazon_review_body_history'
        WHERE r.rule_type = 'crossfield' AND r.is_active
          AND r.validation_type = 'amazon_review_body_history'
          AND lower(btrim(r.retailer)) = 'amazon'
        ORDER BY r.id FOR UPDATE OF r
    LOOP
        IF src.section_code = ANY(sections) THEN
            RAISE EXCEPTION 'Duplicate active Amazon history rule in %', src.section_code;
        END IF;
        sections := array_append(sections, src.section_code::text);
        UPDATE public.monitoring_validation_rules
        SET field2 = 'star_rating|count_of_star_ratings',
            select_fields = 'issue_type|' || body_fields || '|previous_source_date',
            error_message = '최근 10일 내 본문이 있었거나 수집 이력 없이 별점과 별점 수가 있는데 리뷰본문이 없습니다.'
        WHERE id = src.id;

        FOR check_spec IN
            SELECT * FROM (VALUES
                ('amazon_review_body_missing', 'Amazon 별점 수 5건 이상 리뷰본문 누락',
                 '별점이 0보다 크고 별점 수가 5건 이상인데 리뷰본문이 없습니다.', 201),
                ('amazon_review_body_unexpected', 'Amazon 리뷰 없음 상태에서 리뷰본문 존재',
                 '별점이 No customer reviews 또는 0이거나 별점 수가 0인데 리뷰본문이 있습니다.', 202)
            ) AS checks(rule_key, title, message, sort_order)
        LOOP
            rule_code := src.product_line || '_' || check_spec.rule_key;
            UPDATE public.monitoring_validation_rules
            SET detail_name = check_spec.title, field1 = 'detailed_review_content',
                field2 = 'star_rating|count_of_star_ratings', select_fields = body_fields,
                validation_type = check_spec.rule_key, error_message = check_spec.message,
                sort_order = check_spec.sort_order, is_active = TRUE,
                query = 'Application-enforced Amazon review body rule.'
            WHERE rule_type = 'crossfield' AND section_code = src.section_code
              AND table_name = src.table_name AND detail_code = rule_code
              AND lower(btrim(retailer)) = 'amazon';

            IF NOT FOUND THEN
                INSERT INTO public.monitoring_validation_rules (
                    rule_type, section_code, section_name, detail_code, detail_name,
                    table_name, date_column, product_line, retailer, field1, field2,
                    validation_type, error_message, select_fields, query, sort_order,
                    is_active, created_at, created_id
                ) VALUES (
                    'crossfield', src.section_code, src.section_name, rule_code, check_spec.title,
                    src.table_name, src.date_column, src.product_line, 'Amazon',
                    'detailed_review_content', 'star_rating|count_of_star_ratings',
                    check_spec.rule_key, check_spec.message, body_fields,
                    'Application-enforced Amazon review body rule.', check_spec.sort_order,
                    TRUE, NOW(), 'seed_amazon_review_body_checks'
                );
            END IF;
            IF (SELECT count(*) FROM public.monitoring_validation_rules
                WHERE rule_type = 'crossfield' AND section_code = src.section_code
                  AND table_name = src.table_name AND lower(btrim(retailer)) = 'amazon'
                  AND validation_type = check_spec.rule_key AND is_active) <> 1 THEN
                RAISE EXCEPTION 'Duplicate or missing Amazon rule %', rule_code;
            END IF;
        END LOOP;
    END LOOP;
    IF cardinality(sections) <> 6 THEN
        RAISE EXCEPTION 'Expected 6 active Amazon history rules, found %', cardinality(sections);
    END IF;
END;
$amazon$;

-- 정상 등록 시 6개 제품군에 각각 2개씩 총 12행입니다.
SELECT id, section_code, detail_name, select_fields, is_active
FROM public.monitoring_validation_rules
WHERE rule_type = 'crossfield' AND lower(btrim(retailer)) = 'amazon' AND is_active
  AND validation_type IN ('amazon_review_body_missing', 'amazon_review_body_unexpected')
  AND section_code IN ('tv_retail', 'seg_tv_retail', 'seg_ref_retail',
                       'siel_tv_retail', 'siel_ref_retail', 'siel_ldy_retail')
ORDER BY section_code, sort_order;

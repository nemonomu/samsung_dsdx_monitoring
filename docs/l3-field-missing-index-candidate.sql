-- L3 TV 필드 누락의 정상 처리 건수 조회용 후보. 운영 적용 전 DBA 승인이 필요하다.
-- 대상 스키마, 컬럼 타입, 동등 인덱스 유무를 확인한 뒤 트랜잭션 밖에서 실행한다.
-- 같은 정의를 PostgreSQL 16.11 격리 DB에서 일반 CREATE INDEX로 검증했다.
CREATE INDEX CONCURRENTLY dx_l3_field_missing_normal_lookup_idx
    ON public.monitoring_corrections (table_name, crawl_date, retailer, column_name, item)
    WHERE layer = 3 AND correction_type = 'field_missing' AND status = 'normal';

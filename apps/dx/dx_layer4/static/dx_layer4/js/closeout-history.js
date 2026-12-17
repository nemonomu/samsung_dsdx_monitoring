(function () {
    'use strict';
    const labels = {
        memo_updated: '마감 메모 수정', completed: '2차 완료', completion_cancelled: '2차 완료 취소',
        cancelled: '마감 취소', registered: '이슈 등록', edited: '이슈 수정',
        action_added: '조치 추가', resolved: '이슈 해결', reopened: '이슈 재개', deleted: '이슈 삭제',
    };
    const fields = {
        title: '제목', issue_date: '일시', symptom: '현상', cause: '원인', action: '조치',
        resolution_memo: '해결 사유', resolution_status: '상태',
    };
    const retailers = {
        retail:'SEA', seda_retail:'SEDA', siel_retail:'SIEL', seg_retail:'SEG',
        sem_retail:'SEM', tse_retail:'TSE', seib_retail:'SEIB', seuk_retail:'SEUK',
    };
    const states = {
        OK:['정상','ok'], ERROR:['조회 실패','critical'], CRITICAL:['이상','critical'],
        VOLUME_LOW:['이상','critical'], NULL:['미수집','critical'], WARNING:['주의','warning'],
        REVIEW:['확인 필요','warning'], VOLUME_HIGH:['확인 필요','warning'], VOLUME_REVIEW:['확인 필요','warning'],
        PENDING:['대기 중','neutral'], UNASSESSED:['미판정','neutral'],
    };
    const status = key => states[key] || [key || '—','neutral'];
    const value = (key, text) => key === 'resolution_status'
        ? (text === 'resolved' ? '해결' : '미해결') : (text ?? '');

    function show(events) {
        if (!events?.length) return '';
        const esc = value => L4.escapeHtml(String(value ?? ''));
        const showValue = text => `<span class="l4-history-text">${esc(text || '—')}</span>`;
        return `<details class="l4-history"><summary>변경 이력 ${events.length}건</summary><ol>${events.map(event => {
            const before = event.before || {}, after = event.after || {};
            let body = event.reason ? `<p>${showValue(event.reason)}</p>` : '';
            if (event.action === 'memo_updated') {
                body += `<p>이전 메모 ${showValue(before.memo)}</p><p>저장한 메모 ${showValue(after.memo)}</p>`;
            } else if (event.action === 'completion_cancelled' || event.action === 'cancelled') {
                const state = before.check || {};
                body += `<p>취소 당시 ${esc(state.confirm_step)}차 · 예상 ${esc(state.expected_count)} · 실제 ${esc(state.actual_count)}</p>`;
                if (before.details?.length) {
                    body += `<details><summary>당시 상세 ${before.details.length}행</summary><ul>${before.details.map(row =>
                        `<li>${esc([row.category, row.retailer, row.time_slot, row.item_name].filter(Boolean).join(' · '))}
                        · 예상 ${esc(row.expected_count)} · 실제 ${esc(row.actual_count)} · ${esc(status(row.status)[0])}</li>`).join('')}</ul></details>`;
                }
                if (before.keywords?.length) {
                    body += `<details><summary>당시 부족 키워드 ${before.keywords.length}건</summary><ul>${before.keywords.map(row =>
                        `<li>${esc([row.category, row.product_name, row.event_name, row.event_date].filter(Boolean).join(' · '))}</li>`).join('')}</ul></details>`;
                }
            } else if (Object.hasOwn(after, 'resolution_status')) {
                for (const [key, label] of Object.entries(fields)) {
                    const previous = value(key, before[key]);
                    const current = value(key, after[key]);
                    if (event.action === 'registered' && current) {
                        body += `<p>${label} ${showValue(current)}</p>`;
                    } else if (Object.hasOwn(before, key) && previous !== current) {
                        body += `<p>${label} 이전 ${showValue(previous)}<br>변경 ${showValue(current)}</p>`;
                    }
                }
            }
            const at = new Date(event.at).toLocaleString('ko-KR', {timeZone:'Asia/Seoul'});
            return `<li><strong>${esc(labels[event.action] || event.action)}</strong><small>
                    ${esc([event.actor, at].filter(Boolean).join(' · '))}</small>${body}</li>`;
        }).join('')}</ol></details>`;
    }

    function sectionName(key) {
        return retailers[key] ? retailers[key] + ' 리테일' : L4.CHECK_SECTION_NAMES[key] || key;
    }

    function badge(key) {
        const [label, tone] = status(key);
        return `<span class="badge badge-${tone}">${L4.escapeHtml(label)}</span>`;
    }

    window.CloseoutHistory = {show, sectionName, badge};
})();

(function () {
    'use strict';
    const api = '/dx/layer1/api/column-manual-guides/';
    const esc = window.ColumnComparison.esc;
    const status = document.getElementById('cca-manual-status');
    let guides = {}, state = 'loading', manualError = false, redraw;

    async function load() {
        state = 'loading';
        redraw();
        try {
            const response = await fetch(api, {credentials: 'same-origin'});
            if (response.redirected || !response.headers.get('Content-Type')?.includes('application/json')) {
                throw new Error('로그인 상태를 확인하고 다시 시도하세요.');
            }
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || '매뉴얼 연결을 확인하지 못했습니다.');
            guides = data.guides;
            manualError = data.manual_error;
            state = 'ready';
            status.textContent = manualError ? '매뉴얼 연결을 확인하지 못했습니다. 다시 시도해주세요.' : '';
        } catch (error) {
            state = 'error';
            status.textContent = error.message;
        }
        redraw();
    }

    function cell(row) {
        if (state === 'loading') return '<td>매뉴얼 확인 중…</td>';
        const key = [row.country, row.product, row.retailer.toLowerCase().replace(/[^a-z0-9]/g, ''),
            row.column === '전체 미수집' ? '' : row.column].join('|');
        const guide = guides[key];
        if (guide?.startsWith('/dx/documents/manual/?')) {
            return `<td><a class="ccs-link" href="${esc(guide)}" target="_blank" rel="noopener noreferrer">매뉴얼 열기 ↗</a></td>`;
        }
        return state === 'error' || manualError
            ? '<td><button type="button" class="ccs-link" data-manual-retry>매뉴얼 다시 조회</button></td>'
            : '<td><span class="cs-muted">가이드 미등록</span></td>';
    }

    function init(render) {
        redraw = render;
        document.getElementById('cca-body').addEventListener('click', event => {
            if (event.target.closest('[data-manual-retry]')) void load();
        });
        void load();
    }

    window.ColumnManualGuides = {cell, init};
})();

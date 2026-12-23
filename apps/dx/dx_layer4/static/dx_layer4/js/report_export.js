/* Serialise only the static daily report. Never export the live page or document editor HTML. */
window.DXDailyFile = (function () {
    'use strict';

    const allowed = new Set(['DIV', 'SPAN', 'H2', 'H3', 'H4', 'P', 'B', 'STRONG', 'BR', 'A',
        'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'DETAILS', 'SUMMARY', 'SMALL', 'CODE']);
    const day = /^dr-day-(\d{4}-\d{2}-\d{2})$/;

    function read(content) {
        const template = document.createElement('template');
        template.innerHTML = content;
        const root = template.content.querySelector('div.dx-daily');
        const date = root && day.exec(root.id)?.[1];
        if (!date || !['summary', 'detail', 'compare'].every(id => root.querySelector('#dr-' + id))) return null;
        return {root, date};
    }

    function build(content) {
        const report = read(content);
        if (!report) throw new Error('발송용 집계 정보가 없는 보고서입니다.');
        const {root, date} = report;
        root.querySelectorAll('.dr-internal').forEach(node => node.remove());
        for (const node of [root, ...root.querySelectorAll('*')]) {
            if (!allowed.has(node.tagName) || node.namespaceURI !== 'http://www.w3.org/1999/xhtml') {
                node.remove();
                continue;
            }
            for (const {name, value} of [...node.attributes]) {
                if (name === 'class' && /^(?:(?:dx-daily|dr-[a-z-]+)\s*)+$/.test(value)) continue;
                if (name === 'id' && /^dr-[\w-]+$/.test(value)) continue;
                if (name === 'href' && node.tagName === 'A' && /^#dr-[\w-]+$/.test(value)) continue;
                if (name === 'colspan' && /^[56]$/.test(value)) continue;
                if (name === 'open' && node.tagName === 'DETAILS' && node.classList.contains('dr-column-review-group')) continue;
                node.removeAttribute(name);
            }
        }
        const css = document.getElementById('dxDailyStyle').textContent;
        const html = '<!doctype html><html lang="ko"><head><meta charset="utf-8">' +
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">' +
            '<meta name="viewport" content="width=device-width, initial-scale=1">' +
            '<meta name="format-detection" content="telephone=no"><title>' + date + ' DX 검수 보고서</title>' +
            '<style>body{background:#f3f5fa;margin:0 auto;max-width:760px;padding:16px 10px}' +
            '@media(max-width:540px){body{padding:6px}}.dx-daily [id]{scroll-margin-top:8px}' +
            css + '</style></head><body>' + root.outerHTML + '</body></html>';
        return {date, html};
    }

    function download(content) {
        try {
            const {date, html} = build(content);
            const link = document.createElement('a');
            const url = URL.createObjectURL(new Blob([html], {type: 'text/html;charset=utf-8'}));
            link.href = url;
            link.download = date + '_DX_일일검수보고서.html';
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 30000);
        } catch (error) {
            showToast('HTML 다운로드 실패 · ' + error.message, 'error');
        }
    }

    return {download, supports: content => !!read(content)};
})();

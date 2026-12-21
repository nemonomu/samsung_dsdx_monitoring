/* Screen filters never mutate the saved document or the offline file. */
(function () {
    'use strict';
    const {snapshot, sorted, countryName, products, esc} = window.DXDailyContent;
    const categoryId = '20260207-0002';
    const $ = id => document.getElementById(id);
    const menu = () => $('dailyMenu');
    function showPage(page) {
        for (const node of $('report-detail').querySelectorAll('.dr-page')) node.hidden = node.id !== 'dr-' + page;
        for (const btn of menu().querySelectorAll('button')) btn.setAttribute('aria-pressed', btn.dataset.page === page);
        $('dailyFilters').hidden = page !== 'detail';
    }

    function setupNavigation(report) {
        const region = $('dailyRegion'), product = $('dailyProduct'), shop = $('dailyShop'), search = $('dailySearch');
        const buttons = $('dailyTypes');
        const root = $('report-detail');
        const allShops = sorted(report.shops);
        function options(select, header, key, format) {
            const values = [...new Set(allShops.map(g => g[key]))].sort();
            select.innerHTML = '<option value="">' + header + '</option>' +
                values.map(v => '<option value="' + esc(v) + '">' + format(v) + '</option>').join('');
        }
        options(region, '전체 법인', 'region', k => countryName(k) + ' ' + k);
        options(product, '제품군', 'product', k => esc(products[k] || k));
        options(shop, '전체 판매처', 'shop', esc);
        const typesList = [{type: '', label: '전체'}, ...report.sections];
        buttons.innerHTML = typesList.map(t => '<button type="button" data-type="' + t.type + '">' +
            t.label + '<b></b></button>').join('');
        let selected = '';
        const groupsByNode = new Map();
        const data = report.sections.map(s => ({
            ...s, node: $('dr-' + s.type),
            regions: sorted(s.regions).map(r => ({
                region: r.region, node: $('dr-' + s.type + '-' + r.region),
                groups: sorted(r.groups).map(g => {
                    const node = $('dr-g' + g.id);
                    groupsByNode.set(node, g);
                    const fields = sorted(g.fields);
                    return {g, node, lines: [...node.querySelectorAll('tbody tr:not(.dr-reason)')].map((tr, i) => ({
                        tr, field: fields[i], reason: tr.nextElementSibling?.classList.contains('dr-reason') ? tr.nextElementSibling : null
                    }))};
                })
            }))
        }));
        function render() {
            const q = search.value.trim().toLowerCase();
            const hasFilter = !!(region.value || product.value || shop.value || q);
            const counts = {'': 0};
            for (const section of data) {
                let subtotal = 0;
                for (const part of section.regions) {
                    let regionCount = 0;
                    for (const {node, g, lines} of part.groups) {
                        const match = (!region.value || g.region === region.value) && (!product.value || g.product === product.value) &&
                            (!shop.value || g.shop === shop.value);
                        let n = 0;
                        for (const {tr, field, reason} of lines) {
                            const visible = match && (!q || (g.rule + ' ' + field.field).toLowerCase().includes(q));
                            tr.hidden = !visible;
                            if (reason) reason.hidden = !visible;
                            if (visible) n += field.total;
                        }
                        node.hidden = !n;
                        node.querySelector('h4').textContent = g.region + ' · ' + g.shop + ' ' + g.product + '　' + n + '건';
                        regionCount += n;
                    }
                    part.node.hidden = !regionCount;
                    const label = part.node.querySelector('.dr-region');
                    label.textContent = countryName(part.region) + ' · ' + part.region + '　' + regionCount + '건';
                    subtotal += regionCount;
                }
                section.node.hidden = selected ? section.type !== selected : !subtotal;
                section.node.querySelector('h3').textContent = section.label + '　' + subtotal + '건';
                counts[section.type] = subtotal;
                counts[''] += subtotal;
            }
            for (const btn of buttons.children) {
                btn.setAttribute('aria-pressed', btn.dataset.type === selected);
                btn.querySelector('b').textContent = counts[btn.dataset.type];
            }
            $('dailyMatches').textContent = counts[selected] ? '조회 결과 ' + counts[selected] + '건' :
                hasFilter ? '일치하는 기록이 없습니다. 필터를 초기화해 주세요.' : '처리 기록이 없습니다.';
        }
        function reset(type = '', code = '', seller = null) {
            selected = type;
            region.value = code;
            product.value = seller?.product || '';
            shop.value = seller?.shop || '';
            search.value = '';
            render();
        }
        buttons.onclick = e => {
            const btn = e.target.closest('button');
            if (btn) { selected = btn.dataset.type; render(); }
        };
        for (const el of [region, product, shop, search]) el.oninput = render;
        $('dailyReset').onclick = () => reset();
        menu().onclick = e => {
            const btn = e.target.closest('button');
            if (btn) showPage(btn.dataset.page);
        };
        root.onclick = e => {
            const link = e.target.closest('a[href^="#dr-"]');
            if (!link) return;
            const id = link.getAttribute('href').slice(1);
            const target = $(id);
            if (!target || !root.contains(target)) return;
            e.preventDefault();
            const page = target.closest('.dr-page').id.slice(3);
            showPage(page);
            if (page === 'detail') {
                const group = target.closest('.dr-shop');
                const type = target.closest('.dr-type')?.id.slice(3) || '';
                const code = target.closest('.dr-market')?.id.split('-').pop() || '';
                reset(type, code, groupsByNode.get(group));
                if (group || id === 'dr-observations') {
                    target.scrollIntoView({block: 'start'});
                    return;
                }
            }
            $('dailyWorkspace').scrollIntoView({block: 'start'});
        };
        reset();
        showPage('summary');
    }

    let reportCache = null;
    let request = null;
    let saving = false;

    function controls() {
        $('saveReportBtn').disabled = saving || !reportCache;
        $('downloadReportBtn').disabled = !reportCache;
    }

    function currentReport() {
        if (reportCache && reportCache.date === getSelectedDate()) return reportCache;
        showToast('선택한 날짜의 보고서를 조회한 후 이용해 주세요.', 'warning');
        return null;
    }

    window.downloadDailyReport = function () {
        const current = currentReport();
        if (current) window.DXDailyFile.download(current.content);
    };

    window.saveReportToDocument = async function () {
        if (saving) return;
        const current = currentReport();
        if (!current) return;
        saving = true;
        controls();
        $('reportStatus').textContent = current.date + ' 검수보고서를 DOCUMENT에 저장 중…';
        try {
            const response = await fetch('/api/dx/documents/create/', {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken()},
                body: JSON.stringify({
                    category_id: categoryId, title: current.date + ' DX 검수 보고서',
                    content: current.content, crawl_date: current.date
                })
            });
            const res = await response.json();
            if (!response.ok || !res.success || !res.document_id) {
                throw new Error(res.error || '보고서가 저장되지 않았습니다.');
            }
            const message = current.date + ' · DOCUMENT 검수보고서 저장 완료';
            if (current === reportCache) $('reportStatus').textContent = message;
            showToast(message, 'success');
        } catch (error) {
            const message = current.date + ' 저장 실패 · ' + error.message;
            if (current === reportCache) $('reportStatus').textContent = message;
            showToast(message, 'error');
        } finally {
            saving = false;
            controls();
        }
    };

    function state(message, retry = false) {
        const panel = document.createElement('div');
        panel.className = 'l4-empty-state';
        panel.setAttribute('role', retry ? 'alert' : 'status');
        const p = document.createElement('p');
        p.textContent = message;
        panel.appendChild(p);
        if (retry) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'app-btn app-btn-sm';
            button.textContent = '다시 조회';
            button.onclick = loadReport;
            panel.appendChild(button);
        }
        $('report-detail').replaceChildren(panel);
    }

    let lastDate = '';
    async function loadReport() {
        const date = getSelectedDate();
        if (!date || request?.date === date) return;
        request?.controller.abort();
        const next = {date, controller: new AbortController()};
        request = next;
        reportCache = null;
        controls();
        menu().hidden = $('dailyFilters').hidden = true;
        $('reportStatus').textContent = '';
        state(date + ' 보고서 조회 중…');
        try {
            const url = '/dx/layer4/api/report/?view=daily&date=' + encodeURIComponent(date);
            const response = await fetch(url + (date === lastDate ? '&refresh=1' : ''), {signal: next.controller.signal});
            const data = await response.json().catch(() => null);
            if (request !== next) return;
            if (!response.ok || !data?.success) {
                state((data?.error || '보고서를 불러오지 못했습니다.') + (response.ok ? '' : ' (HTTP ' + response.status + ')'), true);
                return;
            }
            if (!/^\d{4}-\d{2}-\d{2}$/.test(data.date) || data.date !== date) {
                state('요청한 검수일과 보고서 날짜가 다릅니다.', true);
                return;
            }
            const daily = snapshot(data);
            lastDate = date;
            if (!daily) {
                state('해당 날짜에 검수 기록이 없습니다.');
                return;
            }
            $('report-detail').innerHTML = daily.content;
            $('dailyDate').textContent = date + ' 보고서';
            setupNavigation(daily.report);
            reportCache = daily;
            menu().hidden = false;
            $('reportStatus').textContent = '전체 검수 결과 기준 · 다운로드 파일에는 내부 메모와 업무 링크가 포함되지 않습니다.';
        } catch (error) {
            if (request !== next) return;
            console.error(error);
            state('보고서를 불러오지 못했습니다.', true);
        } finally {
            if (request === next) {
                request = null;
                controls();
            }
        }
    }
    L4._sectionHandler.report = loadReport;
})();

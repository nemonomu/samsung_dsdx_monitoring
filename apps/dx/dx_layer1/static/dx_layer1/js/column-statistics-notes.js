(function () {
    'use strict';
    const dialog = document.getElementById('ccs-note-dialog');
    const form = document.getElementById('ccs-note-form');
    const input = document.getElementById('ccs-note-text');
    const save = document.getElementById('ccs-note-save');
    const close = document.getElementById('ccs-note-cancel');
    const notice = document.getElementById('ccs-note-error');
    const history = document.getElementById('ccs-note-history');
    const legacy = document.getElementById('ccs-note-legacy');
    const assign = document.getElementById('ccs-note-assign');
    const endpoint = '/dx/layer1/api/column-statistics/notes/';
    const time = new Intl.DateTimeFormat('ko-KR', {
        timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short',
    });
    let active;
    let summaries = new WeakMap();
    let saving = false;

    function scopeOf({country, product, retailer, comparison_date}) {
        return {country, product, retailer, source_date: comparison_date};
    }

    async function request(url, options) {
        const response = await fetch(url, options);
        if (response.redirected) throw new Error('로그인 후 다시 시도해주세요.');
        if (!response.headers.get('Content-Type')?.includes('application/json')) {
            throw new Error('메모 요청을 처리하지 못했습니다. 다시 시도해주세요.');
        }
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || '메모 요청을 처리하지 못했습니다.');
        return data;
    }

    function updateControls() {
        save.disabled = !active?.data || saving || !input.value.trim();
        close.disabled = saving;
        input.readOnly = saving;
        assign.disabled = saving;
    }

    function legacyTime(note) {
        const created = `작성 ${time.format(new Date(note.created_at))}`;
        return note.revision > 1 ? `${created} · 수정 ${time.format(new Date(note.updated_at))}` : created;
    }

    function showHistory(editor) {
        const entries = editor.data.notes.get(editor.column) || [];
        history.replaceChildren();
        if (entries.length) {
            const list = document.createElement('ol');
            for (const note of entries) {
                const row = document.createElement('li');
                const meta = document.createElement('small');
                meta.textContent = note.legacy_id
                    ? `기존 비고 · ${legacyTime(note)}`
                    : `${note.created_by} · ${time.format(new Date(note.created_at))}`;
                const body = document.createElement('p');
                body.textContent = note.text;
                row.append(meta, body);
                list.append(row);
            }
            history.append(list);
        } else {
            history.textContent = '이 데이터일에 저장된 메모가 없습니다.';
        }
        const previous = editor.data.unassigned.get(editor.column);
        legacy.hidden = !previous;
        if (previous) {
            document.getElementById('ccs-note-legacy-title').textContent =
                previous.has_excerpt ? '기존 원문 보기' : '날짜 미확인 원문 보기';
            document.getElementById('ccs-note-legacy-meta').textContent = legacyTime(previous);
            document.getElementById('ccs-note-legacy-text').textContent = previous.text;
            assign.hidden = previous.has_excerpt;
            assign.textContent = `${editor.scope.source_date}에 연결`;
        }
    }

    function noteKey(scope, column, day = scope.source_date) {
        const retailer = scope.retailer.toLowerCase().replace(/[^a-z0-9]/g, '');
        return JSON.stringify([scope.country, scope.product, retailer, column, day]);
    }

    function renderCell(cell, scope, column, state) {
        const count = state.counts.get(noteKey(scope, column)) || 0;
        const button = cell.querySelector('.ccs-note-cell') || document.createElement('button');
        button.type = 'button';
        button.className = 'ccs-note-cell';
        button.setAttribute('aria-haspopup', 'dialog');
        const label = count ? `메모 ${count}건 · 보기 / 추가` : '메모 추가';
        button.textContent = label + (state.counts.has(noteKey(scope, column, null)) ? ' · 기존 비고 있음' : '');
        button.setAttribute('aria-label', `${column}의 ${scope.source_date} ${button.textContent}`);
        button.onclick = () => open(button, scope, column, cell, state);
        if (button.parentNode !== cell) cell.replaceChildren(button);
    }

    function renderTable(tbody, cells, filters) {
        if (!cells.length) return;
        const query = new URLSearchParams({summary: '1', ...filters}).toString();
        let state = summaries.get(tbody);
        if (state?.query !== query) {
            state = {query};
            summaries.set(tbody, state);
            request(endpoint + '?' + query).then(({counts}) => {
                state.counts = new Map(counts.map(entry => [JSON.stringify(entry.slice(0, -1)), entry.at(-1)]));
            }).catch(() => {
                state.failed = true;
            }).finally(() => {
                if (summaries.get(tbody) === state) state.paint();
            });
        }
        state.paint = () => {
            for (const {cell, row, column} of cells) {
                if (!cell.isConnected) continue;
                if (!row.comparison_date) {
                    cell.textContent = '—';
                } else if (state.counts) {
                    renderCell(cell, {...scopeOf(row), inspection_date: row.inspection_date}, column, state);
                } else if (state.failed) {
                    const retry = document.createElement('button');
                    retry.type = 'button';
                    retry.className = 'ccs-link';
                    retry.textContent = '메모 다시 조회';
                    retry.onclick = () => {summaries.delete(tbody); renderTable(tbody, cells, filters);};
                    cell.replaceChildren(retry);
                } else {
                    cell.textContent = '메모 확인 중…';
                }
            }
        };
        state.paint();
    }

    function render(tbody, data) {
        const {country, product, retailer, comparison_date} = data;
        renderTable(tbody, [...tbody.querySelectorAll('[data-note-column]')].map(cell => ({
            cell, row: data, column: cell.dataset.noteColumn,
        })), {country, product, retailer, start_date: comparison_date, end_date: comparison_date});
    }

    function renderAlerts(tbody, rows, filters) {
        renderTable(tbody, rows.flatMap((row, index) => {
            const cell = tbody.rows[index]?.querySelector('[data-note-row]');
            return cell ? [{cell, row, column: row.column}] : [];
        }), {...filters, inspection_range: '1'});
    }

    function updateSummary(editor) {
        const {scope, column, data, state} = editor;
        state.counts.set(noteKey(scope, column), data.notes.get(column)?.length || 0);
        const archive = noteKey(scope, column, null);
        if (data.unassigned.has(column)) state.counts.set(archive, 1);
        else state.counts.delete(archive);
        state.paint();
    }

    async function open(button, scope, column, cell, state) {
        if (dialog.open) return;
        const {inspection_date, ...identity} = scope;
        const query = new URLSearchParams(identity).toString();
        const editor = {button, cell, scope, column, identity, state};
        active = editor;
        document.getElementById('ccs-note-title').textContent = `${column} 메모`;
        const target = [scope.country, scope.product, scope.retailer].join(' · ');
        document.getElementById('ccs-note-scope').textContent =
            `${target}\n판정 데이터일 ${scope.source_date} · 검수일 ${inspection_date}`;
        history.textContent = '메모를 불러오는 중입니다.';
        legacy.hidden = notice.hidden = true;
        legacy.open = false;
        input.value = '';
        updateControls();
        dialog.showModal();
        try {
            const payload = await request(endpoint + '?' + query);
            editor.data = {
                notes: new Map(Object.entries(payload.notes)),
                unassigned: new Map(Object.entries(payload.unassigned)),
            };
            if (active === editor && dialog.open) {
                showHistory(editor);
                updateSummary(editor);
                updateControls();
            }
        } catch (error) {
            if (active !== editor || !dialog.open) return;
            history.textContent = '';
            notice.textContent = error.message;
            notice.hidden = false;
        }
    }

    async function write(values) {
        const editor = active;
        if (!editor?.data || saving) return;
        saving = true;
        notice.hidden = true;
        updateControls();
        try {
            const added = await request(endpoint, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value},
                body: JSON.stringify({...editor.identity, column: editor.column, ...values}),
            });
            const entries = editor.data.notes.get(editor.column) || [];
            if (values.legacy_id) {
                editor.data.notes.set(editor.column, [...entries, added.note]);
                editor.data.unassigned.delete(editor.column);
            } else {
                editor.data.notes.set(editor.column, [added.note, ...entries]);
                input.value = '';
                editor.submission = null;
            }
            showHistory(editor);
            updateSummary(editor);
        } catch (error) {
            notice.textContent = error.message;
            notice.hidden = false;
        } finally {
            saving = false;
            updateControls();
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        if (save.disabled) return;
        const text = input.value.trim();
        if (active.submission?.text !== text) {
            const uuid = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                byte => byte.toString(16).padStart(2, '0')).join('');
            active.submission = {text, request_id: uuid.replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-')};
        }
        void write(active.submission);
    });
    assign.addEventListener('click', () => {
        const note = active?.data?.unassigned.get(active.column);
        if (note) void write({legacy_id: note.legacy_id, revision: note.revision});
    });
    input.addEventListener('input', updateControls);
    close.addEventListener('click', () => dialog.close());
    dialog.addEventListener('cancel', event => {
        if (saving) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        (active?.cell?.querySelector('button') || active?.button)?.focus();
        active = null;
    });

    window.ColumnStatisticsNotes = {
        render, renderAlerts, reset: () => {summaries = new WeakMap();},
    };
})();

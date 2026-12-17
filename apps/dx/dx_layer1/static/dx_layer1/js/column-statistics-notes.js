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
    const requests = new Map();
    let active;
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

    function load(query, fresh = false) {
        if (fresh || !requests.has(query)) {
            const pending = request(endpoint + '?' + query).then(data => ({
                notes: new Map(Object.entries(data.notes)),
                unassigned: new Map(Object.entries(data.unassigned)),
            }));
            requests.set(query, pending);
            pending.catch(() => {
                if (requests.get(query) === pending) requests.delete(query);
            });
        }
        return requests.get(query);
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

    function renderCell(cell, scope, column, data) {
        const entries = data.notes.get(column) || [];
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'ccs-note-cell';
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-label', `${column}의 ${scope.source_date} 메모`);
        if (entries.length) {
            const preview = document.createElement('span');
            preview.className = 'ccs-note-text';
            preview.textContent = entries[0].text;
            button.append(preview);
        }
        const label = document.createElement('small');
        const count = entries.length ? `메모 ${entries.length}건 · 보기 / 추가` : '메모 추가';
        label.textContent = count + (data.unassigned.has(column) ? ' · 기존 비고 있음' : '');
        button.append(label);
        button.onclick = () => open(button, scope, column, cell);
        cell.replaceChildren(button);
    }

    function render(tbody, data) {
        const cells = tbody.querySelectorAll('[data-note-column]');
        if (!cells.length) return;
        const scope = {...scopeOf(data), inspection_date: data.inspection_date};
        const query = new URLSearchParams(scopeOf(data)).toString();
        load(query).then(payload => {
            for (const cell of cells) {
                if (cell.isConnected) renderCell(cell, scope, cell.dataset.noteColumn, payload);
            }
        }).catch(() => {
            for (const cell of cells) {
                if (!cell.isConnected) continue;
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'ccs-link';
                button.textContent = '메모 다시 조회';
                button.onclick = () => render(tbody, data);
                cell.replaceChildren(button);
            }
        });
    }

    async function open(button, scope, column, cell) {
        if (dialog.open) return;
        const {inspection_date, ...identity} = scope;
        const query = new URLSearchParams(identity).toString();
        const editor = {button, cell, scope, column, query, identity};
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
            editor.data = await load(query, true);
            if (active === editor && dialog.open) {
                showHistory(editor);
                if (cell?.isConnected) renderCell(cell, scope, column, editor.data);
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
            requests.delete(editor.query);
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
            if (editor.cell?.isConnected) renderCell(editor.cell, editor.scope, editor.column, editor.data);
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
        render, reset: () => requests.clear(),
        open: (button, row) => open(button, {...scopeOf(row), inspection_date: row.inspection_date}, row.column),
    };
})();

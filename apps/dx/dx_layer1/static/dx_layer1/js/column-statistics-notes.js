(function () {
    'use strict';
    const dialog = document.getElementById('ccs-note-dialog');
    const form = document.getElementById('ccs-note-form');
    const input = document.getElementById('ccs-note-text');
    const save = document.getElementById('ccs-note-save');
    const close = document.getElementById('ccs-note-cancel');
    const editCancel = document.getElementById('ccs-note-edit-cancel');
    const composeLabel = document.getElementById('ccs-note-compose-label');
    const existingPhotos = document.getElementById('ccs-note-existing-photos');
    const paste = document.getElementById('ccs-note-paste');
    const notice = document.getElementById('ccs-note-error');
    const history = document.getElementById('ccs-note-history');
    const views = document.getElementById('ccs-note-views');
    const dayView = document.getElementById('ccs-note-day-view');
    const archiveView = document.getElementById('ccs-note-archive-view');
    const compose = document.getElementById('ccs-note-compose');
    const archive = document.getElementById('ccs-note-archive-panel');
    const archiveList = document.getElementById('ccs-note-archive-list');
    const original = document.getElementById('ccs-note-original');
    const originalToggle = document.getElementById('ccs-note-original-toggle');
    const assign = document.getElementById('ccs-note-assign');
    const decisions = document.getElementById('ccs-note-decisions');
    const attachments = document.getElementById('ccs-note-attachments');
    const review = document.getElementById('ccs-note-review');
    const reviewStatus = document.getElementById('ccs-note-review-status');
    const reviewActions = document.getElementById('ccs-note-review-actions');
    const endpoint = '/dx/layer1/api/column-statistics/notes/';
    const reviewEndpoint = '/dx/layer1/api/column-review/';
    const reviewLabels = {confirm: '정상 확인', hold: '보류', cancel: '정상 확인 취소'};
    const time = new Intl.DateTimeFormat('ko-KR', {
        timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short',
    });
    const calendar = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Seoul', dateStyle: 'short'});
    const dateHeading = /^[ \t]*(?:[★☆•*#-][ \t]*)*((?:\d{4}[ \t]*[.\/년-][ \t]*)?(?:1[0-2]|0?[1-9])(?:[ \t]*월[ \t]*\d{1,2}[ \t]*일|[ \t]*[.\/-][ \t]*\d{1,2}일?))(?![\d./-])/gm;
    let active;
    let summaries = new WeakMap();
    let saving = false;
    let pendingImages = [];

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
        editCancel.disabled = saving;
        history.querySelectorAll('.ccs-note-entry-actions button').forEach(button => {button.disabled = saving;});
        reviewActions.querySelectorAll('button').forEach(button => {button.disabled = saving;});
    }

    function legacyTime(note) {
        const created = `작성 ${time.format(new Date(note.created_at))}`;
        return note.revision > 1 ? `${created} · 수정 ${time.format(new Date(note.updated_at))}` : created;
    }

    function archiveSections(note) {
        const index = note.excerpt_text ? note.text.indexOf(note.excerpt_text) : -1;
        const text = index < 0 ? note.text : note.text.slice(0, index) + '\n' +
            note.text.slice(index + note.excerpt_text.length);
        const matches = [...text.matchAll(dateHeading)];
        const [year, month, day] = calendar.format(new Date(note.updated_at)).split('-').map(Number);
        const sections = matches.map((match, i) => {
            const label = match[1];
            const numbers = label.match(/\d+/g).map(Number);
            const [m, d] = numbers.slice(-2);
            // Borrow the year only for ordering the labels that have no year in the original.
            const sortYear = numbers.length === 3 ? numbers[0] : year - Number(m * 100 + d > month * 100 + day);
            return {
                label, order: sortYear * 10000 + m * 100 + d, index: i,
                body: text.slice(match.index + match[0].length, matches[i + 1]?.index).trim(),
            };
        });
        sections.sort((a, b) => b.order - a.order || b.index - a.index);
        const intro = text.slice(0, matches[0]?.index).trim();
        if (intro) sections.push({label: '', body: intro});
        return sections;
    }

    function showOriginal(show) {
        original.hidden = !show;
        archiveList.hidden = show;
        originalToggle.setAttribute('aria-pressed', String(show));
        originalToggle.textContent = show ? '날짜별로 보기' : '원문 전체 보기';
        archive.parentElement.scrollTop = 0;
    }

    function selectView(view) {
        const isArchive = view === 'archive';
        history.hidden = compose.hidden = save.hidden = isArchive;
        archive.hidden = !isArchive;
        editCancel.hidden = isArchive || !active?.editing;
        review.hidden = isArchive || Boolean(active?.editing) || !active?.scope.inspection_date;
        dayView.setAttribute('aria-pressed', String(!isArchive));
        archiveView.setAttribute('aria-pressed', String(isArchive));
        history.parentElement.scrollTop = 0;
    }

    function editMemo(note) {
        if (saving || !active || active.editing === note) return;
        const draft = input.value.trim();
        const hasDraft = active.editing ? draft !== active.editing.text : draft || pendingImages.length;
        if (hasDraft && !window.confirm('아직 저장하지 않은 내용을 닫고 이 메모를 수정할까요?')) return;
        releaseImages();
        active.submission = null;
        active.editing = note;
        input.value = note.text;
        composeLabel.textContent = '메모 수정';
        save.textContent = '수정 저장';
        paste.hidden = true;
        existingPhotos.replaceChildren();
        appendImages(existingPhotos, note.images);
        notice.hidden = true;
        selectView('day');
        updateControls();
        input.focus();
    }

    function resetEditor() {
        if (active) {
            active.editing = null;
            active.submission = null;
        }
        input.value = '';
        composeLabel.textContent = '이 날짜에 메모 추가';
        save.textContent = '메모 추가';
        paste.hidden = false;
        existingPhotos.replaceChildren();
        releaseImages();
    }

    function memoKey(note, action) {
        return {action, memo_key: note.memo_key, memo_revision: note.memo_revision || 0};
    }

    function noteActions(note) {
        const actions = document.createElement('span');
        actions.className = 'ccs-note-entry-actions';
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'ccs-note-text-button';
        edit.textContent = '수정';
        edit.onclick = () => editMemo(note);
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'ccs-note-text-button';
        remove.setAttribute('data-memo-delete', '');
        remove.textContent = '삭제';
        remove.onclick = () => {
            if (!saving && window.confirm('이 메모를 삭제할까요?')) void write(memoKey(note, 'delete'));
        };
        actions.append(edit, remove);
        return actions;
    }

    function appendImages(parent, entries) {
        const images = document.createElement('div');
        images.className = 'column-review-images';
        for (const {url} of entries || []) {
            if (!/^\/dx\/layer1\/api\/column-review\/images\/\d+\/$/.test(url)) continue;
            const link = document.createElement('a');
            link.href = url;
            link.target = '_blank';
            link.rel = 'noopener';
            const image = document.createElement('img');
            image.src = url;
            image.alt = '첨부 사진';
            image.loading = 'lazy';
            link.append(image, '첨부 보기');
            images.append(link);
        }
        if (images.children.length) parent.append(images);
    }

    function historyEntry(entry, action, metrics) {
        const card = document.createElement('details');
        const title = document.createElement('summary');
        const label = document.createElement('strong');
        label.textContent = `${entry.source_date} · ${action}`;
        const stamp = document.createElement('small');
        stamp.textContent = [time.format(new Date(entry.at || entry.created_at)),
            entry.username || entry.created_by].filter(Boolean).join(' · ');
        title.append(label, stamp);
        const counts = document.createElement('p');
        counts.textContent = metrics;
        const body = document.createElement('p');
        body.textContent = entry.memo || entry.text || '';
        card.append(title, counts);
        if (body.textContent) card.append(body);
        appendImages(card, entry.images);
        return card;
    }

    function showDecisions(editor) {
        const {labels, number} = window.ColumnComparison;
        const historicalCounts = entry => {
            const ratio = entry.current == null || !entry.baseline ? '—' :
                (100 * entry.current / entry.baseline).toLocaleString('ko-KR', {maximumFractionDigits: 2}) + '%';
            const count = value => value == null ? '—' : number(value) + '건';
            return entry.current == null ? '당시 건수 기록 없음' :
                `기준 건수 ${count(entry.baseline)} · 비교일 건수 ${count(entry.current)} · 기준 대비 ${ratio}`;
        };
        const entries = editor.data.decisions.map(entry => {
            const verdict = labels[entry.status] || '판정 기록 없음';
            const batches = entry.batch_ids?.length ? ' · 배치 ' + entry.batch_ids.join(', ') : '';
            return {entry, label: `${reviewLabels[entry.action] || entry.action} · 자동 판정 ${verdict}`,
                details: historicalCounts(entry) + batches};
        });
        entries.push(...editor.data.earlierNotes.map(entry => ({
            entry,
            label: entry.status ? `메모 · 최초 탐지 ${labels[entry.status] || entry.status}` : '메모',
            details: historicalCounts(entry),
        })));
        const items = entries.sort((a, b) => b.entry.source_date.localeCompare(a.entry.source_date) ||
            Date.parse(b.entry.at || b.entry.created_at) - Date.parse(a.entry.at || a.entry.created_at))
            .map(({entry, label, details}) => historyEntry(entry, label, details));
        decisions.replaceChildren(...items);
        if (!items.length && !editor.data.unassigned.has(editor.column)) {
            decisions.textContent = '이전 기록이 없습니다.';
        }
    }

    function showHistory(editor) {
        const entries = editor.data.notes.get(editor.column) || [];
        history.replaceChildren();
        if (entries.length) {
            const list = document.createElement('ol');
            const recentFirst = [...entries].sort((a, b) =>
                Date.parse(b.updated_at || b.created_at) - Date.parse(a.updated_at || a.created_at));
            for (const note of recentFirst) {
                const row = document.createElement('li');
                const meta = document.createElement('small');
                const author = note.created_by === '기존 비고 발췌' ? '' : note.created_by;
                meta.textContent = note.legacy_id ? legacyTime(note) :
                    [time.format(new Date(note.created_at)), author].filter(Boolean).join(' · ');
                if (note.edited_at) meta.textContent += ` · 수정 ${time.format(new Date(note.edited_at))}`;
                const header = document.createElement('div');
                header.className = 'ccs-note-entry-header';
                header.append(meta);
                if (note.memo_key) header.append(noteActions(note));
                const body = document.createElement('p');
                body.textContent = note.text;
                row.append(header, body);
                appendImages(row, note.images);
                list.append(row);
            }
            history.append(list);
        } else {
            history.textContent = '이 날짜에 작성한 메모가 없습니다.';
        }
        const previous = editor.data.unassigned.get(editor.column);
        views.hidden = false;
        originalToggle.hidden = !previous;
        archiveList.replaceChildren();
        original.hidden = true;
        showDecisions(editor);
        if (previous) {
            const rows = archiveSections(previous).map(({label, body}) => {
                const row = document.createElement('li');
                if (label) {
                    const heading = document.createElement('strong');
                    heading.textContent = label;
                    row.append(heading);
                }
                const text = document.createElement('p');
                text.textContent = body;
                row.append(text);
                return row;
            });
            if (!rows.length) {
                const row = document.createElement('li');
                row.textContent = '보관 원문에서 전체 내용을 확인할 수 있습니다.';
                rows.push(row);
            }
            archiveList.replaceChildren(...rows);
            document.getElementById('ccs-note-legacy-meta').textContent = legacyTime(previous);
            document.getElementById('ccs-note-legacy-text').textContent = previous.text;
            assign.hidden = previous.has_excerpt;
            assign.textContent = `원문을 ${editor.scope.source_date} 메모로 연결`;
            showOriginal(false);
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
        button.textContent = count ? `메모 ${count}건 보기` : '메모 보기';
        button.setAttribute('aria-label', `${column}의 ${scope.source_date} ${button.textContent}`);
        button.onclick = () => open(button, scope, column, cell, state, 'day');
        if (button.parentNode !== cell) cell.replaceChildren(button);
        cell.querySelector('.ccs-note-archive-trigger')?.remove();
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

    async function readHistory(editor) {
        const query = new URLSearchParams({...editor.identity, column: editor.column});
        const payload = await request(endpoint + '?' + query);
        editor.data = {
            notes: new Map(Object.entries(payload.notes)),
            unassigned: new Map(Object.entries(payload.unassigned)),
            decisions: payload.decisions || [],
            earlierNotes: payload.earlier_notes || [],
        };
    }

    async function open(button, scope, column, cell, state, view) {
        if (dialog.open) return;
        const {inspection_date, ...identity} = scope;
        const editor = {button, cell, scope, column, identity, state};
        active = editor;
        document.getElementById('ccs-note-title').textContent = `${column} 메모`;
        const target = [scope.country, scope.product, scope.retailer].join(' · ');
        document.getElementById('ccs-note-scope').textContent =
            `${target}\n판정 데이터일 ${scope.source_date} · 검수일 ${inspection_date}`;
        history.textContent = '메모를 불러오는 중입니다.';
        views.hidden = notice.hidden = true;
        review.open = false;
        reviewActions.hidden = true;
        reviewStatus.textContent = '';
        selectView('day');
        resetEditor();
        updateControls();
        dialog.showModal();
        try {
            await readHistory(editor);
            if (active === editor && dialog.open) {
                showHistory(editor);
                if (view === 'archive' && !views.hidden) {
                    selectView('archive');
                    archiveView.focus();
                }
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

    function csrf() {
        return form.querySelector('[name=csrfmiddlewaretoken]').value;
    }

    function releaseImages() {
        pendingImages.forEach(({url}) => URL.revokeObjectURL(url));
        pendingImages = [];
        attachments.replaceChildren();
    }

    function showAttachments() {
        attachments.replaceChildren(...pendingImages.map(({url}, index) => {
            const figure = document.createElement('figure');
            const image = document.createElement('img');
            image.src = url;
            image.alt = `첨부 이미지 ${index + 1}`;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = '제거';
            remove.onclick = () => {
                if (saving) return;
                URL.revokeObjectURL(pendingImages.splice(index, 1)[0].url);
                active.submission = null;
                showAttachments();
                document.getElementById('ccs-note-paste').focus();
            };
            figure.append(image, remove);
            return figure;
        }));
    }

    dialog.addEventListener('paste', event => {
        if (saving || compose.hidden || !active || active.editing || review.contains(event.target)) return;
        const files = Array.from(event.clipboardData?.files || []);
        if (!files.length) return;
        event.preventDefault();
        const all = [...pendingImages.map(item => item.file), ...files];
        const allowed = ['image/png', 'image/jpeg', 'image/webp'];
        notice.hidden = false;
        if (all.some(file => !allowed.includes(file.type))) {
            notice.textContent = 'PNG·JPG·WEBP 이미지를 첨부하세요.';
            return;
        }
        if (all.length > 5 || all.some(file => file.size > 5 * 1024**2)
                || all.reduce((sum, file) => sum + file.size, 0) > 15 * 1024**2) {
            notice.textContent = '이미지는 최대 5장, 한 장 5MB, 합계 15MB까지 첨부할 수 있습니다.';
            return;
        }
        notice.hidden = true;
        active.submission = null;
        pendingImages.push(...files.map(file => ({file, url: URL.createObjectURL(file)})));
        showAttachments();
    });

    async function write(values) {
        const editor = active;
        if (!editor?.data || saving) return;
        saving = true;
        notice.hidden = true;
        updateControls();
        try {
            const payload = {...editor.identity, column: editor.column, ...values};
            const headers = {'X-CSRFToken': csrf()};
            let body;
            if (!values.action && !values.legacy_id && pendingImages.length) {
                body = new FormData();
                Object.entries(payload).forEach(([key, value]) => body.append(key, value));
                pendingImages.forEach(({file}) => body.append('images', file, file.name || 'capture.png'));
            } else {
                headers['Content-Type'] = 'application/json';
                body = JSON.stringify(payload);
            }
            const added = await request(endpoint, {
                method: 'POST', headers, body,
            });
            const entries = editor.data.notes.get(editor.column) || [];
            if (values.action) {
                const remaining = values.action === 'delete' ?
                    entries.filter(note => note.memo_key !== values.memo_key) :
                    entries.map(note => note.memo_key === values.memo_key ? {...note, text: values.text,
                        memo_revision: values.memo_revision + 1} : note);
                editor.data.notes.set(editor.column, remaining);
                if (editor.editing?.memo_key === values.memo_key) resetEditor();
            } else if (values.legacy_id) {
                editor.data.notes.set(editor.column, [...entries, added.note]);
                editor.data.unassigned.delete(editor.column);
            } else {
                editor.data.notes.set(editor.column, [added.note, ...entries]);
                input.value = '';
                editor.submission = null;
                releaseImages();
            }
            try {
                await readHistory(editor);
            } catch {
                notice.textContent = '메모가 저장되었습니다. 전체 기록은 메모 창을 다시 열어 확인해주세요.';
                notice.hidden = false;
            }
            showHistory(editor);
            selectView('day');
            updateSummary(editor);
        } catch (error) {
            notice.textContent = error.message;
            notice.hidden = false;
        } finally {
            saving = false;
            updateControls();
        }
    }

    function showReview(editor) {
        const {comparison, review: decision} = editor.review;
        const previous = decision.history.at(-1)?.action;
        reviewStatus.textContent = decision.active ? '현재 정상 확인' :
            previous === 'hold' ? '보류 · 자동 판정 유지' : '자동 판정 · ' + window.ColumnComparison.labels[comparison.status];
        const canReview = ['abnormal', 'review'].includes(comparison.status);
        reviewActions.hidden = !canReview && !decision.active;
        reviewActions.querySelectorAll('[data-review-action]').forEach(button => {
            button.hidden = button.dataset.reviewAction === 'cancel' ? !decision.active : decision.active;
        });
    }

    review.addEventListener('toggle', async () => {
        const editor = active;
        if (!editor || !dialog.open || !review.open) return;
        if (editor.review) {showReview(editor); return;}
        if (editor.loadingReview) return;
        editor.loadingReview = true;
        reviewActions.hidden = true;
        reviewStatus.textContent = '현재 판정을 불러오는 중입니다.';
        const query = new URLSearchParams({...editor.scope, column: editor.column});
        try {
            editor.review = await request(reviewEndpoint + '?' + query);
            if (active === editor && dialog.open) showReview(editor);
        } catch (error) {
            if (active === editor) reviewStatus.textContent = error.message;
        } finally {
            editor.loadingReview = false;
        }
    });

    reviewActions.addEventListener('click', async event => {
        const action = event.target.closest('[data-review-action]')?.dataset.reviewAction;
        const editor = active;
        if (!action || !editor?.data || editor.editing || !editor.review || saving) return;
        const memo = input.value.trim();
        if (action === 'cancel' && !memo) {
            reviewStatus.textContent = '위 메모 입력칸에 정상 확인 취소 사유를 입력하세요.';
            input.focus();
            return;
        }
        saving = true;
        updateControls();
        try {
            const {target, token} = editor.review;
            const body = new FormData();
            Object.entries({...target, token, action, memo, memo_in_notes: '1'})
                .forEach(([key, value]) => body.append(key, value));
            pendingImages.forEach(({file}) => body.append('images', file, file.name || 'capture.png'));
            const result = await request(reviewEndpoint, {
                method: 'POST', headers: {'X-CSRFToken': csrf()}, body,
            });
            editor.review = {...editor.review, ...result};
            input.value = '';
            editor.submission = null;
            releaseImages();
            window.ColumnAlertCache?.invalidate(target, target.inspection_date);
            document.dispatchEvent(new CustomEvent('column-review-saved', {detail: {target, comparison: result.comparison}}));
            showReview(editor);
            try {
                await readHistory(editor);
                showHistory(editor);
                updateSummary(editor);
            } catch (error) {
                reviewStatus.textContent += ' · 기록 조회 실패. 메모 창을 다시 열어주세요.';
            }
        } catch (error) {
            reviewStatus.textContent = error.message;
            editor.review = null;
            reviewActions.hidden = true;
        } finally {
            saving = false;
            updateControls();
        }
    });

    form.addEventListener('submit', event => {
        event.preventDefault();
        if (save.disabled) return;
        const text = input.value.trim();
        if (active.editing) {
            void write({...memoKey(active.editing, 'edit'), text});
            return;
        }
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
    editCancel.addEventListener('click', () => {
        resetEditor();
        selectView('day');
        updateControls();
        input.focus();
    });
    dayView.addEventListener('click', () => selectView('day'));
    archiveView.addEventListener('click', () => selectView('archive'));
    originalToggle.addEventListener('click', () => showOriginal(original.hidden));
    close.addEventListener('click', () => dialog.close());
    dialog.addEventListener('cancel', event => {
        if (saving) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        const opener = active?.button?.isConnected ? active.button : active?.cell?.querySelector('button');
        opener?.focus();
        releaseImages();
        active = null;
    });

    window.ColumnStatisticsNotes = {
        render, renderAlerts, reset: () => {summaries = new WeakMap();},
    };
})();

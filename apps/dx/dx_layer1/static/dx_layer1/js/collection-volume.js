// Re-evaluate live MAIN/BSR counts against saved historical bases.
(function () {
    const countries = {retail: 'SEA', seda_retail: 'SEDA', siel_retail: 'SIEL', seg_retail: 'SEG', sem_retail: 'SEM', tse_retail: 'TSE', seib_retail: 'SEIB', seuk_retail:'SEUK'};
    const pending = ['PENDING', 'COLLECTING', 'ANALYZING', 'VERIFYING', 'INSUFFICIENT', 'POLICY_PENDING'];
    function metrics(row, country) {
        if (row._volumeCounts) return row._volumeCounts;
        const items = Object.fromEntries((row.items || []).map(item => [item.name, Number(item.count || 0)]));
        const totalKey = ['raw_count', 'actual', 'count', 'total'].find(key => row[key] != null);
        return {main: Number(row.main_count == null ? items['Main Rank'] || 0 : row.main_count),
            bsr: Number(row.bsr_count == null ? items['BSR Rank'] || 0 : row.bsr_count),
            total: Number((['SEM', 'TSE'].includes(country) || row.bsr_applicable === false) && row.actual != null ? row.actual : totalKey ? row[totalKey] : 0)};
    }
    function restore(item) {
        delete item._reviewAutomatic;
        if (!Object.prototype.hasOwnProperty.call(item, '_volumeBaseStatus')) item._volumeBaseStatus = item.status;
        item.status = item._volumeBaseStatus;
        if (Object.prototype.hasOwnProperty.call(item, '_volumeBasePhase')) item.collection_phase = item._volumeBasePhase;
        delete item._volumeCounts;
        delete item._volumeBatchId;
        delete item.volume_alerts;
        delete item.verification_reason;
        delete item.bsr_baseline_rule;
    }
    function operatingRows(rows) {
        // Preview rows stay visible without holding back operating retailers.
        // Keep explicit errors visible, including errors on preview sources.
        const operating = rows.filter(row => (!row.preview_mode && !row.exclude_from_total) || row.status === 'ERROR');
        return operating.length ? operating : rows;
    }
    function worst(rows, fallback = 'VERIFYING') {
        rows = operatingRows(rows);
        const priority = {OK: 0, PENDING: 1, COLLECTING: 2, ANALYZING: 2, VERIFYING: 3, INSUFFICIENT: 3, POLICY_PENDING: 3,
            UNASSESSED: 3, REVIEW: 4, VOLUME_HIGH: 4, VOLUME_REVIEW: 4, WARNING: 5,
            VOLUME_LOW: 6, CRITICAL: 6, ERROR: 7};
        return rows.length ? rows.reduce((a, b) => (priority[a.status] || 0) >= (priority[b.status] || 0) ? a : b).status : fallback;
    }
    function windowComplete(check, slot, row) {
        if (row.collection_phase) return row.collection_phase === 'complete';
        if (check.phase && check.phase !== 'complete') return false;
        const original = item => Object.prototype.hasOwnProperty.call(item, '_volumeBaseStatus') ? item._volumeBaseStatus : item.status;
        return !pending.includes(original(row)) && !pending.includes(row.collection_status)
            && (check.phase === 'complete' || !pending.includes(original(slot)));
    }
    function received(row, country) {
        return Object.values(metrics(row, country)).some(value => value > 0)
            || Number(row.raw_count || row.actual_count || 0) > 0;
    }
    function collectedToday(check, slots, retailer, country) {
        return slots.some(slot => (slot.retailers || []).some(row =>
            row.retailer === retailer && windowComplete(check, slot, row)
            && row.status !== 'ERROR' && received(row, country)));
    }
    function compare(metric, current, rule) {
        if (!rule || !Number.isInteger(current) || current < 0 || !Number.isFinite(rule.baseline) || rule.baseline <= 0) return null;
        const fixed = metric === 'bsr' && rule.rule === 'fixed_100' && rule.baseline === 100;
        const medianRule = rule.rule === 'median_28d' || (metric === 'bsr' && rule.rule === 'median_first_5d');
        if (!fixed && (!medianRule || !Number.isFinite(rule.days) || rule.days < 5 || !Number.isFinite(rule.low_percent))) return null;
        const baseline = rule.baseline, change = (current - baseline) * 100;
        let status, reason;
        if (fixed ? (rule.exact ? current !== baseline : current < baseline) : change <= -baseline * rule.low_percent) {
            status = 'VOLUME_LOW';
            reason = fixed ? `BSR 기준 100개 / 수집 ${current}개 / 기준 불일치`
                : `${metric.toUpperCase()} ${rule.rule === 'median_first_5d' ? '최초 5일' : '과거'} 중앙값 ${baseline}개 / 수집 ${current}개 / ${rule.low_percent}% 이상 감소`;
        } else if (rule.review_percent != null && change <= -baseline * rule.review_percent) {
            status = 'VOLUME_REVIEW';
            reason = `${metric.toUpperCase()} 과거 중앙값 ${baseline}개 / 수집 ${current}개 / ${rule.review_percent}% 이상 감소 / 확인 필요`;
        } else if (rule.high_percent != null && change >= baseline * rule.high_percent) {
            status = metric === 'bsr' && rule.high_status === 'VOLUME_LOW' ? 'VOLUME_LOW' : 'VOLUME_HIGH';
            reason = `${metric.toUpperCase()} 과거 중앙값 ${baseline}개 / 수집 ${current}개 / ${rule.high_percent}% 이상 증가`
                + (status === 'VOLUME_HIGH' ? ' / 확인 필요' : '');
        }
        return {status: status || 'OK', alert: status ? {metric, baseline, actual: current,
            exact: !!rule.exact,
            percent: Math.round(change / baseline * 10) / 10, status, rule: rule.rule, reason,
            ...(metric === 'bsr' && status === 'VOLUME_LOW' && change > 0 && !fixed ? {direction:'increase'} : {})} : null};
    }
    function decorate(data, payload, selectedDate, seaSummaries, comparisonReady = true) {
        const snapshots = payload && payload.policy_version === 4 && payload.inspection_date === selectedDate ? payload.snapshots || [] : [];
        (data.checks || []).forEach(check => {
            const country = countries[check.check_type];
            if (!country) return;
            restore(check);
            if (country === 'SEUK' && selectedDate < check.active_from) return;
            const snapshot = snapshots.find(s => s.country === country && s.available);
            (check.categories || []).forEach(cat => {
                restore(cat);
                const product = String(cat.name || cat.category || '').toUpperCase();
                const slots = cat.time_slots || [{name: 'daily', retailers: cat.retailers || []}];
                slots.forEach((slot, slotIndex) => {
                    restore(slot);
                    (slot.retailers || []).forEach(row => {
                        restore(row);
                        const summary = country === 'SEA' && !check._liveCollection && seaSummaries && seaSummaries[product.toLowerCase()];
                        const displayedRetailer = summary && (summary.summary || []).find(r => r.retailer === row.retailer);
                        const displayedRows = displayedRetailer && displayedRetailer.rows || [];
                        const displayed = displayedRows.find(r => r.time_slot === slot.name) || displayedRows[slotIndex];
                        const datesMatch = (!check.inspection_date || check.inspection_date === selectedDate)
                            && (!cat.inspection_date || cat.inspection_date === selectedDate)
                            && (!displayed || (!(summary.inspection_date || summary.date) || (summary.inspection_date || summary.date) === selectedDate)
                                && (!cat.source_date || !summary.source_date || cat.source_date === summary.source_date));
                        if (displayed && datesMatch) {
                            row._volumeCounts = {main: Number(displayed.main), bsr: Number(displayed.bsr), total: Number(displayed.total)};
                            row._volumeBatchId = String(displayed.batch_id || displayedRetailer.batch_id || '');
                        }
                        const counts = metrics(row, country);
                        const saved = datesMatch && snapshot && (!cat.source_date || cat.source_date === snapshot.source_date)
                            && (!check.source_date || check.source_date === snapshot.source_date)
                            && (snapshot.rows || []).find(s => s.product === product && s.retailer === row.retailer && s.slot === (slot.name || 'daily'));
                        const complete = windowComplete(check, slot, row);
                        const startingObservation = datesMatch && row.observation_start === selectedDate;
                        const fixedObservation = datesMatch && Number(row.fixed_observation_day || 0);
                        row.observation_state = fixedObservation ? 'observing'
                            : saved?.observation_state || (startingObservation ? 'observing' : 'unknown');
                        row.observation_days = row.observation_state === 'observing'
                            ? (fixedObservation || Math.min(5, Number(saved?.observation_prior_days || 0)
                                + (collectedToday(check, slots, row.retailer, country) ? 1 : 0))) : null;
                        row.volume_alerts = [];
                        row.bsr_comparison_state = saved && saved.bsr_comparison_state;
                        row.bsr_baseline_rule = saved && saved.rules && saved.rules.bsr;
                        row.volume_comparison_state = 'unavailable';
                        row.verification_state = row.status === 'ERROR' ? 'error' : complete ? 'waiting' : received(row, country) ? 'waiting' : 'collecting';
                        if (row.status === 'ERROR') return;
                        if (row.instance_overdue || (row.collection_progress === 'CRITICAL' && !received(row, country))) {
                            row.status = 'CRITICAL';
                            row.collection_phase = 'complete';
                            row.verification_state = 'ready';
                            return;
                        }
                        if (row.preview_mode) {
                            row.status = received(row, country) ? 'OK' : 'PENDING';
                            row.observation_state = 'preview';
                            row.volume_comparison_state = 'preview';
                            row.verification_state = 'pending';
                            return;
                        }
                        if (typeof row.instance_deadline_passed === 'boolean') {
                            if (!Object.prototype.hasOwnProperty.call(row, '_volumeBasePhase')) row._volumeBasePhase = row.collection_phase;
                            if (!datesMatch) {
                                row.status = 'VERIFYING';
                                row.verification_state = 'waiting';
                                return;
                            }
                            const exactBsr = (country === 'SEA' && ((row.retailer === 'Costco' && product === 'REF') || (row.retailer === 'Bestbuy' && product === 'LDY_DRYER')))
                                || (country === 'SEUK' && row.retailer === 'Currys') || (country === 'SEG' && row.retailer === 'Expert');
                            const rules = saved?.observation_state === 'ready' ? saved.rules : null;
                            const historyAvailable = datesMatch && snapshot && (!cat.source_date || cat.source_date === snapshot.source_date)
                                && (!check.source_date || check.source_date === snapshot.source_date);
                            const main = compare('main', counts.main, rules?.main)
                                || (historyAvailable && Number.isInteger(counts.main) ? {status:counts.main === 300 ? 'OK' : 'VOLUME_LOW'} : null);
                            const bsr = row.bsr_applicable === false ? {status:'OK'} : compare('bsr', counts.bsr,
                                exactBsr ? {rule:'fixed_100', baseline:100, exact:true} : rules?.bsr)
                                || (historyAvailable && Number.isInteger(counts.bsr) ? {status:counts.bsr === 100 ? 'OK' : 'VOLUME_LOW'} : null);
                            const mismatch = row.bsr_applicable !== false && counts.main < counts.bsr;
                            const known = datesMatch && main && bsr;
                            const normal = known && received(row, country) && !mismatch && main.status === 'OK' && bsr.status === 'OK';
                            if (normal || row.instance_deadline_passed) {
                                row.volume_alerts = [main, bsr].filter(result => result && result.status !== 'OK').map((result) => {
                                    const metric = result === main ? 'main' : 'bsr';
                                    return {...result.alert, metric, status:'VOLUME_LOW', actual:counts[metric],
                                        reason:result.alert?.reason || `${metric.toUpperCase()} 기준 ${metric === 'main' ? 300 : 100}건 / 수집 ${counts[metric]}건`};
                                });
                                if (mismatch) row.volume_alerts.push({metric:'main', status:'VOLUME_LOW', rule:'main_lt_bsr',
                                    reason:`MAIN ${counts.main}건 / BSR ${counts.bsr}건 / MAIN이 BSR보다 적음`});
                                row.status = normal ? 'OK' : !received(row, country) ? 'CRITICAL' : mismatch || (known && !normal) ? 'VOLUME_LOW' : 'INSUFFICIENT';
                                row.collection_phase = 'complete';
                                row.verification_state = row.status === 'INSUFFICIENT' ? 'waiting' : 'ready';
                                if (row.status === 'INSUFFICIENT') row.verification_reason = '수집량 비교 기준을 확인할 수 없습니다.';
                                return;
                            }
                            row.status = row.collection_phase === 'pending' ? 'PENDING' : 'COLLECTING';
                            row.verification_state = received(row, country) ? 'waiting' : 'collecting';
                            return;
                        }
                        if (fixedObservation) {
                            row.status = received(row, country) ? 'OK' : 'PENDING';
                            row.volume_comparison_state = 'observing';
                            row.verification_state = received(row, country) ? 'ready' : 'pending';
                            return;
                        }
                        if (row.collection_progress) {
                            row.status = row.collection_progress;
                            row.verification_state = complete ? 'ready' : row.status === 'COLLECTING' ? 'collecting' : 'pending';
                            return;
                        }
                        if (!complete) {
                            row.status = check.phase === 'pending' || row.collection_phase === 'pending' ? 'PENDING' : 'COLLECTING';
                            return;
                        }
                        if (!comparisonReady) {
                            row.status = 'VERIFYING';
                            row.verification_reason = '수집량 판정을 불러오는 중입니다.';
                            return;
                        }
                        const rankMismatch = datesMatch && row.bsr_applicable !== false
                            && Number.isInteger(counts.main) && counts.main >= 0
                            && Number.isInteger(counts.bsr) && counts.main < counts.bsr
                            ? {metric: 'main', baseline: counts.bsr, actual: counts.main,
                                percent: Math.round((counts.main - counts.bsr) * 1000 / counts.bsr) / 10,
                                status: 'VOLUME_LOW', rule: 'main_lt_bsr',
                                reason: `MAIN ${counts.main}건 / BSR ${counts.bsr}건 / MAIN이 BSR보다 적음`} : null;
                        if (rankMismatch) row.volume_alerts.push(rankMismatch);
                        if (datesMatch && (!received(row, country) || (counts.main === 0 && !row.missing_by_raw_count))) {
                            row.status = 'CRITICAL';
                            row.verification_state = 'ready';
                            return;
                        }
                        const exactBsr = (country === 'SEA' && ((row.retailer === 'Costco' && product === 'REF') || (row.retailer === 'Bestbuy' && product === 'LDY_DRYER')))
                            || (country === 'SEUK' && row.retailer === 'Currys') || (country === 'SEG' && row.retailer === 'Expert');
                        const decisions = ['main', 'bsr'].map(metric => compare(metric, counts[metric],
                            metric === 'bsr' && exactBsr ? {rule: 'fixed_100', baseline: 100, exact: true}
                            : saved && saved.observation_state === 'ready' && saved.rules && saved.rules[metric]));
                        if (rankMismatch) decisions.push({status: 'VOLUME_LOW', alert: rankMismatch});
                        row.volume_alerts = decisions.filter(Boolean).map(decision => decision.alert).filter(Boolean);
                        const bsrPolicyPending = saved?.bsr_comparison_state === 'policy_pending';
                        const ready = decisions.every(Boolean);
                        row.volume_comparison_state = ready ? 'ready' : saved ? saved.observation_state === 'observing' ? 'observing' : 'insufficient' : 'unavailable';
                        // Observation is a history label, not a collection verdict.
                        // Use the current source verdict until its median is ready;
                        // a missing/mismatched snapshot still cannot prove normal.
                        const observing = row.observation_state === 'observing';
                        const observedStatus = row._volumeBaseStatus === 'OK' ? 'OK'
                            : ['CRITICAL', 'VOLUME_LOW'].includes(row._volumeBaseStatus) ? 'CRITICAL' : 'REVIEW';
                        row.status = worst(decisions.filter(Boolean).concat(ready ? []
                            : [{status: observing ? observedStatus : bsrPolicyPending ? 'POLICY_PENDING' : snapshot?.live ? 'INSUFFICIENT' : 'VERIFYING'}]));
                        row.verification_state = ready || observing ? 'ready' : 'waiting';
                        if (bsrPolicyPending) row.verification_reason = 'BSR 5일 관찰 완료 · 기준 결정 대기';
                        if (['VERIFYING', 'INSUFFICIENT'].includes(row.status)) {
                            row.verification_reason = !payload ? '수집량 판정을 불러오는 중입니다.'
                                : payload.load_state === 'error' ? '수집량 판정을 불러오지 못했습니다. 잠시 후 다시 조회해 주세요.'
                                : row.observation_state === 'observing' ? '신규 리테일러의 수집 이력을 관찰하고 있습니다.'
                                : snapshot && snapshot.live ? '비교 이력 부족: 이전 28일 중 비교 가능한 수집 이력이 최소 5일 필요합니다.'
                                : '현재 MAIN·BSR 건수를 비교할 유효한 과거 중앙값이 아직 준비되지 않았습니다.';
                        }
                    });
                    slot.status = worst(slot.retailers || [], slot.status === 'ERROR' ? 'ERROR' : 'VERIFYING');
                });
                cat.status = worst(slots, cat.status === 'ERROR' ? 'ERROR' : 'VERIFYING');
            });
            if (check.status !== 'ERROR') check.status = worst(check.categories || [], 'VERIFYING');
        });
        if (data.summary && !data.error) {
            const targets = (data.checks || []).filter(check => check.is_target_date);
            data.summary.passed = targets.filter(check => check.status === 'OK').length;
            data.summary.failed = targets.filter(check => ['CRITICAL', 'VOLUME_LOW', 'ERROR'].includes(check.status)).length;
            data.summary.total_completed = targets.filter(check => !pending.includes(check.status)).length;
            data.summary.status = targets.some(check => check.status === 'ERROR') ? 'ERROR'
                : data.summary.failed ? 'CRITICAL' : targets.some(check => check.status === 'REVIEW') ? 'REVIEW' : 'OK';
            data.summary.pass_rate = targets.length ? Math.round(data.summary.passed * 1000 / targets.length) / 10 : 0;
        }
        return data;
    }
    let loadGeneration = 0, activeController = null;
    async function load(day) {
        const generation = ++loadGeneration;
        if (activeController) activeController.abort();
        for (let attempt = 0; attempt < 3; attempt++) {
            if (attempt) await new Promise(resolve => setTimeout(resolve, attempt * 500));
            if (generation !== loadGeneration) return null;
            const controller = new AbortController();
            activeController = controller;
            const timeout = setTimeout(() => controller.abort(), 8000);
            try {
                const response = await fetch('/dx/layer1/api/collection-volume/?date=' + encodeURIComponent(day),
                    {signal: controller.signal, cache: 'no-store'});
                if (!response.ok) continue;
                const result = await response.json();
                if (generation !== loadGeneration) return null;
                if (result && result.policy_version === 4 && result.inspection_date === day && Array.isArray(result.snapshots)) return result;
            } catch (_) {
                if (generation !== loadGeneration) return null;
            } finally {
                clearTimeout(timeout);
                if (activeController === controller) activeController = null;
            }
        }
        return {inspection_date: day, policy_version: 4, snapshots: [], load_state: 'error'};
    }
    L1.collectionVolume = {load, decorate, metrics, operatingRows};
})();

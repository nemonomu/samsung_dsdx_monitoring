const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '..', 'apps', 'dx', 'dx_dashboard',
    'static', 'dx_dashboard', 'js', 'collection-overview.js'), 'utf8');

function node() {
    return {
        children: [], dataset: {}, textContent: '', classList: {add() {}},
        append(...children) { this.children.push(...children); },
        insertBefore(child, next) { this.children.splice(this.children.indexOf(next), 0, child); },
        prepend(child) { this.children.unshift(child); },
        querySelector() { return node(); },
        setAttribute() {},
        replaceChildren() { this.children = []; },
        get childElementCount() { return this.children.length; }
    };
}

async function render(failures, stallSem = false) {
    const overview = node();
    const markets = node();
    const message = node();
    overview.dataset = { statusUrl: '/existing', semTvStatusUrl: '/sem',
        carrefourTvStatusUrl: '/carrefour', carrefourDetailUrl: '/carrefour-detail', productIconUrl: '/icons/' };
    overview.querySelector = selector => ({
        '.dx-overview-message': message,
        '.dx-overview-markets': markets,
        time: {dateTime: '2026-11-27'}
    })[selector];
    const countries = {
        '/existing': [{country: 'SEA', source_date: '2026-11-27', retailers: [
            {retailer: 'Bestbuy', product: 'TV', status: 'uncollected'}
        ]}],
        '/sem': [{country: 'SEM', source_date: '2026-11-27', retailers: [
            {retailer: 'Walmart', product: 'TV', status: 'received'},
            {retailer: "Sam's Club", product: 'TV', status: 'uncollected'}
        ]}],
        '/carrefour': [{country: 'SEIB', source_date: '2026-11-27', retailers: [
            {retailer: 'Carrefour', product: 'TV', status: 'observed', status_reason: '실제 수집 5건'}
        ]}]
    };
    const loaded = vm.runInNewContext(script, {
        window: {renderCountryFlagLabel: name => name},
        document: {querySelector: () => overview, createElement: node},
        AbortSignal: {timeout: delay => {
            assert.equal(delay, 8000);
            return AbortSignal.timeout(10);
        }},
        fetch: async (url, options) => {
            if (url === '/sem' && stallSem) {
                assert.ok(options.signal);
                await new Promise((resolve, reject) => {
                    const timer = setTimeout(resolve, 100);
                    options.signal.addEventListener('abort', () => {
                        clearTimeout(timer);
                        reject(options.signal.reason);
                    }, {once: true});
                });
            }
            return {ok: !failures.includes(url), json: async () => ({countries: countries[url]})};
        }
    });
    if (stallSem) {
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(markets.children.length, 2);
        assert.notEqual(message.hidden, true);
    }
    await loaded;
    const sellers = markets.children.flatMap(section =>
        section.children[1].children.map(row => row.children[0].textContent));
    const carrefourLink = markets.children.flatMap(section => section.children[1].children)
        .find(row => row.children[0].textContent === 'Carrefour')?.children[0].href;
    return {sellers, message, carrefourLink};
}

async function main() {
    const both = await render([]);
    assert.deepEqual(both.sellers, ['Bestbuy', "Sam's Club", 'Carrefour']);
    assert.equal(both.carrefourLink, '/carrefour-detail');
    assert.equal(both.message.hidden, true);
    for (const [failed, seller] of [['/existing', "Sam's Club"], ['/sem', 'Bestbuy']]) {
        const partial = await render([failed]);
        assert.deepEqual(partial.sellers, [seller, 'Carrefour']);
        assert.equal(partial.message.hidden, false);
        assert.match(partial.message.textContent, /일부 수집 현황/);
    }
    const unavailable = await render(['/existing', '/sem', '/carrefour']);
    assert.deepEqual(unavailable.sellers, []);
    assert.match(unavailable.message.textContent, /수집 현황을 조회하지 못했습니다/);
    const stalled = await render([], true);
    assert.deepEqual(stalled.sellers, ['Bestbuy', 'Carrefour']);
    assert.match(stalled.message.textContent, /일부 수집 현황/);
}

main().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

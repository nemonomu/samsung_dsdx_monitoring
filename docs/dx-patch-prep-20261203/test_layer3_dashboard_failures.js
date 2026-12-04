const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const nodes = new Map();
const get = id => {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', innerHTML: '', querySelectorAll: () => []});
    return nodes.get(id);
};
const sandbox = {
    console, URLSearchParams,
    window: {LAYER3: {section: 'dashboard', phase2: true}, location: {search: ''}},
    document: {addEventListener() {}, getElementById: get},
    esc: value => String(value), escJs: value => String(value),
    renderCountryFlagLabel: value => String(value)
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('apps/dx/dx_layer3/static/dx_layer3/js/common.js', 'utf8'), sandbox);

const category = '카테고리별 특성';
const healthy = {category, name: '정상', checked: 0, failed: 0, status: 'OK'};
const failure = {category, name: '실패', checked: 0, failed: 0, status: 'ERROR', load_error: true};
function render(checks, pending = 0) {
    const data = {checks, pending_sections: pending};
    sandbox.refreshLayer3Summary(data);
    sandbox.renderData(data);
    const html = get('categories-container').innerHTML;
    const start = html.indexOf('<span>' + category + '</span>');
    const end = html.indexOf('<div class="category-content"', start);
    assert(start >= 0 && end > start, 'category and collapsed header exist');
    return {header: html.slice(start, end), summary: data.summary};
}

let result = render([healthy]);
assert.match(result.header, />OK</);
assert.doesNotMatch(result.header, /조회 실패|부분/);
assert.equal(get('total-checked').textContent, '0');
assert.equal(get('total-failed').textContent, '0');

result = render([failure]);
assert.match(result.header, /조회 실패/);
assert.doesNotMatch(result.header, />OK</);
assert.equal(get('total-checked').textContent, '-');
assert.equal(get('total-failed').textContent, '-');

result = render([{...healthy, checked: 10, failed: 2}, failure]);
assert.match(result.header, /조회 실패/);
assert.match(result.header, /부분/);
assert.match(result.header, />부분 10</);
assert.match(result.header, />부분 2</);
assert.equal(get('total-checked').textContent, '부분 10');
assert.equal(get('total-failed').textContent, '부분 2');

result = render([{...healthy, checked: 10, failed: 2}, {...failure, load_error: false, checked: 999, failed: 999}]);
assert.match(result.header, /조회 실패/);
assert.match(result.header, /부분/);
assert.equal(get('total-checked').textContent, '부분 10');
assert.equal(get('total-failed').textContent, '부분 2');
render([{...healthy, checked: 10, failed: 2}], 1);
assert.equal(get('total-checked').textContent, '부분 10');
const empty = {checks: [], pending_sections: 1};
sandbox.refreshLayer3Summary(empty);
sandbox.renderData(empty);
assert.equal(get('total-checked').textContent, '-');

const cross = '크로스 필드 검증';
const group = [{...healthy, category: cross, detail_code: 'sea_ldy', checked: 10, failed: 2},
    {...failure, category: cross, detail_code: 'sea_ref'}];
const data = {checks: group};
sandbox.refreshLayer3Summary(data);
sandbox.renderData(data);
const html = get('categories-container').innerHTML;
const start = html.indexOf('class="crossfield-region-header"');
const end = html.indexOf('</button>', start);
const groupHeader = html.slice(start, end);
assert.match(groupHeader, /aria-expanded="false"/);
assert.match(groupHeader, /조회 실패/);
assert.match(groupHeader, /부분 10/);
assert.match(groupHeader, /부분 2/);
console.log('L3 dashboard distinguishes zero, failed and partial results.');



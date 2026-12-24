const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

function walkthrough() {
    const source = name => fs.readFileSync(path.join(__dirname, '..', name), 'utf8');
    const html = source('templates/escrow_demo.html');
    const el = {};
    for (const [, id] of html.matchAll(/ id="([a-z]+)"/g)) {
        el[id] = {
            addEventListener(name, handler) { this[name] = handler; },
            rows: [],
            prepend(item) { this.rows.unshift(item.textContent); },
            replaceChildren() { this.rows = []; },
            dataset: {},
            getBoundingClientRect() { return { top: 80, bottom: 80 }; },
            showModal() { this.open = true; },
            close() { this.open = false; },
            focus() { el.focused = id; },
        };
    }
    const document = {
        getElementById: id => el[id],
        createElement(tag) { assert.equal(tag, 'li'); return {}; },
    };
    // The exercise must work with no network, cookies, account or browser storage.
    vm.runInNewContext(source('static/js/escrow-demo.js'), { document, window: { innerHeight: 768 } });
    return el;
}

test('community escrow preview keeps all three fee examples pending through release', () => {
    for (const [bps, fee, deposit] of [[25, 2.5, '1,002.5'], [50, 5, '1,005'], [100, 10, '1,010']]) {
        const page = walkthrough();
        assert.equal(page.role.textContent, 'Your role · Reviewer A');
        page.next.click();
        page.rate.value = String(bps);
        page.rate.change();
        page.next.click();
        assert.equal(page.role.textContent, 'Your role · Reviewer B');
        assert.equal(page.deposit.textContent, deposit + ' HNS');
        page.rate.value = '100';
        page.rate.change();
        assert.equal(page.fee.textContent, fee + ' HNS');
        for (const role of ['Reviewer B', 'Buyer', 'Provider', 'Seller', 'Provider', 'Buyer', 'Seller', 'Provider', 'Buyer']) {
            assert.equal(page.role.textContent, 'Your role · ' + role);
            assert.equal(page.earnings.textContent, 'Simulated earnings · 0 HNS');
            page.next.click();
        }
        assert.equal(page.earnings.textContent, 'Simulated earnings · ' + fee + ' HNS');
        assert.equal(page.record.rows.length, 11);
        assert.ok(page.pause.hidden);
        page.next.click();
        assert.equal(page.record.rows.length, 0);
        assert.equal(page.progress.value, 0);
    }
});

test('dispute requires acknowledgment and independent review before resuming the same step', () => {
    const page = walkthrough();
    for (let i = 0; i < 8; i++) page.next.click();
    const before = page.title.textContent;
    page.pause.click();
    assert.equal(page.title.textContent, 'Hold requested');
    page.next.click();
    assert.equal(page.role.textContent, 'Your role · Independent reviewer');
    assert.equal(page.title.textContent, 'Hold acknowledged');
    assert.equal(page.progress.value, 8);
    page.next.click();
    assert.equal(page.title.textContent, before);
    assert.equal(page.progress.value, 8);
    page.pause.click();
    page.reset.click();
    assert.equal(page.restart.open, true);
    page.keep.click();
    assert.equal(page.progress.value, 8);
    assert.equal(page.title.textContent, 'Hold requested');
    page.reset.click();
    page.confirmreset.click();
    assert.equal(page.restart.open, false);
    assert.equal(page.role.textContent, 'Your role · Reviewer A');
    assert.equal(page.earnings.textContent, 'Simulated earnings · 0 HNS');
});

test('missing payment can end on hold without a release or fee', () => {
    const page = walkthrough();
    for (let i = 0; i < 8; i++) page.next.click();
    assert.match(page.pause.textContent, /BTC missing/);
    page.pause.click();
    page.next.click();
    assert.equal(page.pause.textContent, 'Keep on hold');
    page.pause.click();
    assert.equal(page.title.textContent, 'Case stays on hold');
    assert.equal(page.progress.value, 8);
    assert.equal(page.earnings.textContent, 'Simulated earnings · 0 HNS');
    assert.equal(page.pause.hidden, true);
    assert.ok(!page.record.rows.includes('Release reported'));
    assert.equal(page.next.textContent, 'Try again');
    page.next.click();
    assert.equal(page.progress.value, 0);
});

test('fee preview and focus follow each role, and rates lock after the quote', () => {
    const page = walkthrough();
    page.next.click();
    assert.equal(page.focused, 'scene');
    page.rate.value = '25';
    page.rate.change();
    assert.equal(page.calculation.textContent, '1,000 HNS + 2.5 HNS = 1,002.5 HNS');
    page.next.click();
    assert.match(page.detail.textContent, /1,002.5 HNS/);
    assert.equal(page.quote.hidden, true);
    assert.equal(page.counter.textContent, 'Step 3 of 11');
});

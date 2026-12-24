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
            focus() {},
        };
    }
    const document = {
        getElementById: id => el[id],
        createElement(tag) { assert.equal(tag, 'li'); return {}; },
    };
    // The exercise must work with no network, cookies, account or browser storage.
    vm.runInNewContext(source('static/js/escrow-demo.js'), { document });
    return el;
}

test('community escrow preview keeps all three fee examples pending through release', () => {
    for (const [bps, fee, deposit] of [[25, 2.5, '1,002.5'], [50, 5, '1,005'], [100, 10, '1,010']]) {
        const page = walkthrough();
        assert.equal(page.role.textContent, 'Reviewer A');
        page.next.click();
        page.rate.value = String(bps);
        page.rate.change();
        page.next.click();
        assert.equal(page.role.textContent, 'Reviewer B');
        assert.equal(page.deposit.textContent, deposit + ' HNS');
        page.rate.value = '100';
        page.rate.change();
        assert.equal(page.fee.textContent, fee + ' HNS');
        for (const role of ['Reviewer B', 'Buyer', 'Provider', 'Seller', 'Provider', 'Buyer', 'Seller', 'Provider', 'Buyer']) {
            assert.equal(page.role.textContent, role);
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
    assert.equal(page.role.textContent, 'Independent reviewer');
    assert.equal(page.title.textContent, 'Hold acknowledged');
    assert.equal(page.progress.value, 8);
    page.next.click();
    assert.equal(page.title.textContent, before);
    assert.equal(page.progress.value, 8);
    page.pause.click();
    page.reset.click();
    assert.equal(page.role.textContent, 'Reviewer A');
    assert.equal(page.earnings.textContent, 'Simulated earnings · 0 HNS');
});

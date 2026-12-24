// All values live in this document. No login, form submission, storage or API.
(() => {
    'use strict';
    const el = id => document.getElementById(id);
    const steps = [
        ['Reviewer A', 'Check a community member', 'A fictional member offers to handle HNS for the BTC on Bitcoin route. Imagine checking their identity and account control through an independent channel. The deposit limit is 2,000 HNS.', 'Nominate demo provider', 'Provider nominated'],
        ['Provider', 'Quote a fee', 'Choose a sample fee. The HNS seller covers it on top of the listing amount. A second reviewer must approve the quote.', 'Submit sample quote', 'Fee quoted'],
        ['Reviewer B', 'Review the fee and limit', 'Check the sample quote above. Approval covers this route only. A provider cannot approve themselves or take either side of this trade.', 'Approve sample terms', 'Terms approved'],
        ['Buyer', 'Choose the escrow option', 'The seller allows escrow on this example listing. You would see the provider, fee and amounts before accepting. The provider must still accept the case.', 'Choose simulated escrow', 'Buyer opted in'],
        ['Provider', 'Accept this case', 'The provider sees only their assignment. Neither trader should act on a private message asking for a deposit.', 'Accept practice case', 'Assignment accepted'],
        ['Seller', 'Simulate the HNS deposit', 'The seller records the full deposit including the fee. The buyer still needs to wait for the provider to verify it.', 'Record test deposit', 'Deposit reported'],
        ['Provider', 'Check the full HNS deposit', 'Only the provider can confirm the deposit. A screenshot from the seller would be insufficient.', 'Confirm simulated deposit', 'Deposit confirmed'],
        ['Buyer', 'Simulate the BTC payment', 'The buyer pays the seller directly. The provider only holds the simulated HNS side.', 'Record test payment', 'Payment reported'],
        ['Seller', 'Check the BTC receipt', 'The seller independently verifies the amount, network and confirmations before acknowledging receipt. Try a dispute here if payment appears missing.', 'Confirm simulated receipt', 'Seller confirmed payment'],
        ['Provider', 'Simulate the HNS release', 'The seller has confirmed receipt. The provider records a release of exactly 1,000 HNS to the buyer. The fee is still pending.', 'Record test release', 'Release reported'],
        ['Buyer', 'Confirm the final receipt', 'Only the buyer can confirm the full HNS amount arrived. This closes the example and records the simulated fee.', 'Confirm test receipt', 'Buyer confirmed receipt']
    ];
    const pauses = [
        ['Provider', 'Hold requested', 'The practice case is paused. A request is distinct from an acknowledged hold. No time limit releases funds.', 'Acknowledge test hold', 'Hold acknowledged'],
        ['Independent reviewer', 'Hold acknowledged', 'In a real dispute, an independent reviewer would examine evidence. Here you can simulate a decision to resume the same step or start over. No fee has been earned.', 'Resume after sample review', 'Review resumed the case']
    ];
    let index = 0;
    let hold = -1;
    let fee = 5;
    const render = () => {
        const done = index === steps.length;
        const step = hold >= 0 ? pauses[hold] : steps[index];
        el('role').textContent = step ? step[0] : 'Practice complete';
        el('counter').textContent = index + ' of ' + steps.length + ' completed';
        el('progress').max = steps.length;
        el('progress').value = index;
        el('title').textContent = step ? step[1] : 'Buyer confirmed 1,000 HNS';
        el('detail').textContent = step ? step[2] : 'The provider earned ' + fee + ' simulated HNS. No money moved. Try another rate or pause the case during payment.';
        el('next').textContent = step ? step[3] : 'Try again';
        el('pause').hidden = done || hold >= 0 || index < 4;
        el('quote').hidden = index !== 1;
        el('fee').textContent = fee + ' HNS';
        el('deposit').textContent = (1000 + fee).toLocaleString('en-US') + ' HNS';
        el('earnings').textContent = 'Simulated earnings · ' + (done ? fee : 0) + ' HNS';
        el('empty').hidden = index !== 0;
        el('exercise').hidden = false;
    };
    const record = label => {
        const item = document.createElement('li');
        item.textContent = label;
        el('record').prepend(item);
    };
    const reset = () => {
        index = 0;
        fee = 5;
        hold = -1;
        el('rate').value = '50';
        el('record').replaceChildren();
        render();
    };
    el('reset').addEventListener('click', reset);
    el('rate').addEventListener('change', () => {
        const rate = Number(el('rate').value);
        if (index !== 1 || ![25, 50, 100].includes(rate)) return;
        fee = 1000 * rate / 10000;
        render();
    });
    el('pause').addEventListener('click', () => {
        if (hold >= 0 || index < 4 || index >= steps.length) return;
        hold = 0;
        record('Hold requested');
        render();
        el('next').focus();
    });
    el('next').addEventListener('click', () => {
        if (index === steps.length) return reset();
        if (hold >= 0) {
            record(pauses[hold][4]);
            hold = hold === 0 ? 1 : -1;
        } else {
            record(steps[index][4] + (index === 1 ? ' · ' + fee + ' HNS' : ''));
            index += 1;
        }
        render();
    });
    reset();
})();

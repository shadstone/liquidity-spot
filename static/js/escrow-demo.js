// Fictional browser exercise only. No session, transfer, storage or API calls.
(() => {
    'use strict';
    const el = id => document.getElementById(id);
    const amount = value => value.toLocaleString('en-US') + ' HNS';
    const steps = [
        {
            role: 'Reviewer A', title: 'Who can hold the HNS?',
            detail: 'The seller deposits HNS with a provider. The provider releases it after the seller confirms BTC payment. First, check the provider’s identity.',
            tip: 'Verify the person through a known contact. A familiar name in chat can be copied.',
            action: 'Nominate demo provider', event: 'Provider nominated'
        },
        {
            role: 'Provider', title: 'Choose your fee',
            detail: 'The seller adds the fee to the deposit. The buyer still receives 1,000 HNS.',
            tip: 'The provider earns the fee only after the buyer confirms receipt.',
            action: 'Submit sample quote', event: 'Fee quoted'
        },
        {
            role: 'Reviewer B', title: 'Check the proposed terms',
            detail: 'Approve this provider for BTC on Bitcoin only. The deposit limit is 2,000 HNS, including fees.',
            tip: 'Providers cannot approve themselves or trade in their own cases.',
            action: 'Approve sample terms', event: 'Terms approved'
        },
        {
            role: 'Buyer', title: 'Review the escrow option',
            detail: 'The seller allows escrow. In this example, you pay the seller 0.001 BTC and receive 1,000 HNS from the provider.',
            tip: 'Wait for the provider to accept and confirm the full HNS deposit before paying.',
            action: 'Choose simulated escrow', event: 'Buyer opted in'
        },
        {
            role: 'Provider', title: 'Accept the assignment',
            detail: 'Check the deposit and your fee. You handle only the HNS side.',
            tip: 'Never follow deposit instructions sent in a private message.',
            action: 'Accept practice case', event: 'Assignment accepted'
        },
        {
            role: 'Seller', title: 'Record the HNS deposit',
            detail: 'Your simulated deposit goes to the provider.',
            tip: 'The buyer must wait for the provider to confirm the deposit.',
            action: 'Record test deposit', event: 'Deposit reported'
        },
        {
            role: 'Provider', title: 'Verify the deposit',
            detail: 'In this example, the full HNS deposit has arrived. Only the provider can confirm it.',
            tip: 'Check the amount and network independently. A screenshot cannot prove receipt.',
            action: 'Confirm test deposit', event: 'Deposit confirmed'
        },
        {
            role: 'Buyer', title: 'Record the BTC payment',
            detail: 'The provider confirmed the HNS deposit. In this example, you pay 0.001 BTC directly to the seller.',
            tip: 'The provider holds HNS only. A request to send them BTC is a warning sign.',
            action: 'Record test payment', event: 'Payment reported'
        },
        {
            role: 'Seller', title: 'Did the BTC arrive?',
            detail: 'The buyer says they paid 0.001 BTC. Check the amount, network and confirmations in your own wallet. Pick a practice outcome.',
            tip: 'If you see only a screenshot, pause the trade. Never confirm a missing payment.',
            action: 'BTC received · confirm', event: 'Seller confirmed BTC'
        },
        {
            role: 'Provider', title: 'Release the simulated HNS',
            detail: 'The seller confirmed the BTC payment. Record the release of exactly 1,000 HNS to the buyer.',
            tip: 'The buyer must still verify receipt. Your fee is pending.',
            action: 'Record test release', event: 'Release reported'
        },
        {
            role: 'Buyer', title: 'Verify the full 1,000 HNS',
            detail: 'In this exercise the full amount arrived. The seller covered the fee. Only you can confirm receipt and complete the trade.',
            tip: 'If the amount received is short, pause the trade before confirming.',
            action: 'Confirm test receipt', event: 'Buyer confirmed HNS'
        }
    ];
    const holds = [
        {
            role: 'Provider', title: 'Hold requested',
            detail: 'The practice trade has stopped. Acknowledge the request so both traders know you have paused the case.',
            tip: 'A hold in the app cannot freeze or reverse transfers in an external wallet.',
            action: 'Acknowledge test hold', event: 'Hold acknowledged'
        },
        {
            role: 'Independent reviewer', title: 'Hold acknowledged',
            detail: 'Imagine reviewing the evidence independently. If the concern is resolved, return to the paused step. Otherwise, keep the case on hold.',
            tip: 'No automatic release or payout occurs on a timeout. Neither party can clear the hold.',
            action: 'Resume after sample review', event: 'Reviewer resumed case'
        }
    ];
    const unresolved = {
        role: 'Independent reviewer', title: 'Case stays on hold',
        detail: 'The evidence was insufficient. The example ends here with no automatic release, refund or provider fee.',
        tip: 'Keep the trade record. Never pay an extra fee to unlock funds.',
        action: 'Try again'
    };
    let index = 0;
    let hold = -1;
    let fee = 5;
    let rate = 50;
    const showTerms = () => {
        const total = amount(1000 + fee);
        el('fee').textContent = amount(fee);
        el('percent').textContent = '(' + rate / 100 + '%)';
        el('deposit').textContent = total;
        el('calculation').textContent = '1,000 HNS + ' + amount(fee) + ' = ' + total;
    };
    function render(moveFocus = true) {
        const done = index === steps.length;
        const paused = hold >= 0;
        const step = hold === 2 ? unresolved : paused ? holds[hold] : steps[index];
        el('phase').textContent = paused ? 'On hold' : done ? 'Settlement' :
            index < 3 ? 'Provider review' : index < 5 ? 'Agreement' :
            index < 7 ? 'Deposit' : index < 9 ? 'Payment' : 'Release';
        el('counter').textContent = done ? steps.length + ' of ' + steps.length + ' complete' : 'Step ' + (index + 1) + ' of ' + steps.length;
        el('progress').max = steps.length;
        el('progress').value = index;
        el('role').textContent = step ? 'Your role · ' + step.role : 'Practice complete';
        el('title').textContent = step ? step.title : 'Buyer received 1,000 HNS';
        let detail = step ? step.detail : 'The provider earned ' + amount(fee) + ' in this example. No money moved. Try a different fee or choose “BTC missing” at step 9.';
        if (!paused && [2, 4, 5, 6].includes(index)) {
            detail += ' The deposit is ' + amount(1000 + fee) + ', including ' + amount(fee) + ' in fees.';
        }
        el('detail').textContent = detail;
        el('tip').textContent = step ? step.tip : 'Live escrow is disabled. Never send funds to someone claiming to represent this demo.';
        el('next').textContent = step ? step.action : 'Try again';
        el('pause').hidden = done || (paused && hold !== 1) || index < 4;
        el('pause').textContent = hold === 1 ? 'Keep on hold' : index === 8 ? 'BTC missing · dispute' : 'Try a dispute';
        el('quote').hidden = index !== 1;
        el('earnings').textContent = 'Simulated earnings · ' + amount(done ? fee : 0);
        el('stage').dataset.state = paused ? 'hold' : done ? 'done' : 'active';
        el('empty').hidden = index !== 0;
        el('reset').hidden = false;
        el('reset').disabled = index === 0;
        el('exercise').hidden = false;
        showTerms();
        if (moveFocus) {
            // Focus the new role first. The fee control precedes the action in tab order.
            el('scene').focus({ preventScroll: true });
            const bounds = el('stage').getBoundingClientRect();
            if (bounds.top < el('bar').getBoundingClientRect().bottom || bounds.bottom > window.innerHeight) {
                el('stage').scrollIntoView({ block: 'start' });
            }
        }
    }
    function record(label) {
        const item = document.createElement('li');
        item.textContent = label;
        el('record').prepend(item);
    }
    function reset(moveFocus = true) {
        index = 0;
        fee = 5;
        rate = 50;
        hold = -1;
        el('rate').value = String(rate);
        el('record').replaceChildren();
        render(moveFocus);
    }
    el('reset').addEventListener('click', () => {
        if (index > 0) el('restart').showModal();
    });
    el('keep').addEventListener('click', () => el('restart').close());
    el('confirmreset').addEventListener('click', () => {
        el('restart').close();
        reset();
    });
    el('rate').addEventListener('change', () => {
        const value = Number(el('rate').value);
        if (index !== 1 || ![25, 50, 100].includes(value)) return;
        rate = value;
        fee = 1000 * rate / 10000;
        showTerms();
    });
    el('pause').addEventListener('click', () => {
        if (hold === 1) {
            hold = 2;
            record('Unresolved · case held');
            render();
            return;
        }
        if (hold >= 0 || index < 4 || index >= steps.length) return;
        hold = 0;
        record(index === 8 ? 'Missing BTC · hold requested' : 'Hold requested');
        render();
    });
    el('next').addEventListener('click', () => {
        if (index === steps.length || hold === 2) return reset();
        if (hold >= 0) {
            record(holds[hold].event);
            hold = hold === 0 ? 1 : -1;
        } else {
            record(steps[index].event + (index === 1 ? ' · ' + amount(fee) : ''));
            index += 1;
        }
        render();
    });
    reset(false);
})();

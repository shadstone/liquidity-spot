"""Human settlement decisions. No access to wallets, keys or chain adapters."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re
import secrets

from flask import abort, current_app, request, session
from models import db, User, P2PTrade, P2POffer
from services.payment_assets import format_decimal


class Review(db.Model):
    """One current decision per account and scope. Every change gets a new revision."""
    __tablename__ = 'p2p_reviews'
    __table_args__ = (db.UniqueConstraint('user_id', 'scope'),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    user = db.relationship(User)
    scope = db.Column(db.String(12), nullable=False)
    status = db.Column(db.String(16), nullable=False)
    revision = db.Column(db.Integer, nullable=False, default=1)
    proposer = db.Column(db.String(36), nullable=False)
    reviewer = db.Column(db.String(36))
    approved_at = db.Column(db.DateTime)
    expires_at = db.Column(db.DateTime, nullable=False)
    asset = db.Column(db.String(32))
    fee_bps = db.Column(db.Integer)
    quoted_at = db.Column(db.DateTime)
    reviewed_name = db.Column(db.String(80), nullable=False)
    limit_hns = db.Column(db.String(32))
    evidence = db.Column(db.Text, nullable=False)

    @property
    def active(self):
        return (self.status == 'approved' and self.expires_at > datetime.utcnow()
                and self.user.username == self.reviewed_name
                and (self.scope == 'identity' or self.quoted_at is not None)
                and self.user.tier in ('free', 'paid', 'team') and self.proposer != self.reviewer
                and self.reviewer is not None and self.user_id not in (self.proposer, self.reviewer))

    @property
    def key(self):
        return f'{self.id}-{self.revision}'

    def quote(self, amount):
        fee = (Decimal(amount) * self.fee_bps / 10000).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
        deposit = Decimal(amount) + fee
        if fee <= 0 or deposit > Decimal(self.limit_hns):
            abort(400, 'The deposit including the fee must fit the provider limit and the fee must be at least one micro-HNS.')
        return dict(key=self.key, provider_id=self.user_id, name=self.user.username, asset=self.asset,
                    reviewed=self.approved_at.isoformat() + 'Z', fee_bps=self.fee_bps, fee=format_decimal(fee), deposit=format_decimal(deposit),
                    limit=self.limit_hns, payer='HNS seller', expires=self.expires_at.isoformat() + 'Z')


class Settlement(db.Model):
    """A single workflow per matched trade. Missing rows denote legacy rooms."""
    __tablename__ = 'p2p_settlements'
    trade_id = db.Column(db.Integer, db.ForeignKey('p2p_trades.id'), primary_key=True)
    trade = db.relationship(P2PTrade, backref=db.backref('flow', uselist=False))
    provider_id = db.Column(db.String(36), db.ForeignKey('users.id'), index=True)
    stage = db.Column(db.String(24), nullable=False)
    version = db.Column(db.Integer, default=0, nullable=False)
    first_sender = db.Column(db.String(36))
    proposed_by = db.Column(db.String(36))
    reference = db.Column(db.String(48), unique=True)
    fee_earned_at = db.Column(db.DateTime)
    hold_confirmed_at = db.Column(db.DateTime)
    __mapper_args__ = {'version_id_col': version, 'version_id_generator': False}

    @property
    def quote(self):
        return (self.trade.terms_snapshot or {}).get('escrow')

    @property
    def fee_status(self):
        if self.trade.status == 'disputed' or self.trade.admin_review_status == 'in_review':
            return 'on hold'
        if self.fee_earned_at:
            return 'earned in simulation'
        return 'not earned'


class Record(db.Model):
    """Append-only audit details. Never serialize private review notes into rooms."""
    __tablename__ = 'p2p_safety_records'
    id = db.Column(db.Integer, primary_key=True)
    actor = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(48), nullable=False)
    detail = db.Column(db.Text, nullable=False)
    publication_key = db.Column(db.String(64), unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.Index('ix_safety_target', 'kind', 'target_id', 'id'),)


class Report(db.Model):
    __tablename__ = 'p2p_reports'
    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(16), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    reporter = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    resolved_at = db.Column(db.DateTime, index=True)
    resolution = db.Column(db.Text)


def pilot():
    # An environment variable alone can never open the simulation on a live server.
    return current_app.testing and current_app.config.get('COMMUNITY_ESCROW_PILOT', False) and (
        current_app.config['ALLOW_EXTERNAL_HTTP'] is False and not current_app.config['GFAVIP_WALLET_API_KEY'])


def safety_token():
    return session.setdefault('trade_safety_token', secrets.token_urlsafe(32))


def require_token():
    token = session.get('trade_safety_token')
    if not token or not secrets.compare_digest(token.encode(), request.form.get('safety_token', '').encode()):
        abort(400, 'Reload the page before continuing.')


def record(kind, target_id, action, detail='', actor=None):
    db.session.add(Record(kind=kind, target_id=target_id, actor=actor or session['user_id'],
                          action=action, detail=detail))


def history(kind, target_id):
    return Record.query.filter_by(kind=kind, target_id=target_id).order_by(Record.id).all()


def reviewer():
    user = db.session.get(User, session.get('user_id')) if session.get('user_id') else None
    if not user or session.get('auth_method') != 'gfavip' or user.tier != 'team':
        abort(403)
    return user.id


def providers():
    if not pilot():
        return []
    return [r for r in Review.query.filter_by(scope='escrow', status='approved').all() if r.active]


def listing_clause():
    valid = P2POffer.escrow_policy['key'].as_string().in_([p.key for p in providers()])
    return P2POffer.escrow_policy.is_(None) | valid


def listing_available(offer):
    return offer.is_available and (not offer.escrow_policy or bool(provider_for(offer.escrow_policy)))


def provider_for(quote, lock=False):
    if not quote or not pilot():
        return None
    query = Review.query.filter_by(user_id=quote['provider_id'], scope='escrow')
    if lock:
        query = query.populate_existing().with_for_update()
    provider = query.first()
    if (provider and provider.active and provider.key == quote['key']
            and provider.user.username == quote['name'] and provider.fee_bps == quote['fee_bps']
            and provider.asset == quote['asset'] and provider.limit_hns == quote['limit']
            and provider.expires_at.isoformat() + 'Z' == quote['expires']):
        return provider
    return None


def offer_policy(values, amount, asset):
    mode = values.get('escrow_mode', 'direct')
    if mode == 'direct':
        return None
    if mode not in ('required', 'optional') or not pilot():
        abort(400, 'Community escrow is unavailable.')
    require_token()
    key = values.get('provider', '')
    provider = next((entry for entry in providers() if entry.key == key), None)
    if not provider or provider.user_id == session.get('user_id') or provider.asset != asset:
        abort(400, 'Choose a different approved provider for this payment network.')
    return dict(mode=mode, **provider.quote(amount))


def acceptance(offer, user_id):
    policy = offer.escrow_policy
    choice = request.form.get('settlement')
    if not policy:
        if choice not in (None, 'direct'):
            abort(400)
        return None
    require_token()
    provider = provider_for(policy, lock=True)
    if (provider and policy['mode'] == 'optional' and choice == 'direct'
            and request.form.get('provider') == policy['key']):
        return None
    if (not provider or policy['mode'] not in ('optional', 'required') or choice != 'escrow' or request.form.get('provider') != policy['key']
            or user_id == provider.user_id or offer.creator_id == provider.user_id
            or policy != dict(mode=policy['mode'], **provider.quote(offer.settlement_amount_hns))
            or provider.asset != (offer.payment_asset_id or 'btc-bitcoin')):
        abort(409, 'Escrow terms are unavailable or changed. Review the listing again.')
    return policy


def describe(trade):
    quote = (trade.terms_snapshot or {}).get('escrow')
    if not quote:
        return 'Manual P2P settlement. No escrow or automatic verification.'
    flow = trade.flow
    return (f"SIMULATION ONLY. Community escrow with {quote['name']} (approval {quote['key']}). "
            f"Seller deposit {quote['deposit']} HNS including {quote['fee']} HNS fee. "
            f"Buyer receives {format_decimal(trade.amount_hns)} HNS. "
            f"Reference {flow.reference if flow and flow.reference else 'pending'}. Stage {flow.stage if flow else 'unavailable'}. Fee {flow.fee_status if flow else 'unknown'}. "
            "No funds moved by Liquidity.spot.")


def parties(trade):
    if trade.side == 'sell':
        return trade.creator_id, trade.counterparty_id
    return trade.counterparty_id, trade.creator_id


def conflicted(trade, uid):
    return uid in parties(trade) or (trade.flow and trade.flow.provider_id == uid)


def direct_steps(trade, flow):
    seller, buyer = parties(trade)
    first = flow.first_sender
    second = buyer if first == seller else seller
    def asset(sender):
        return 'HNS' if sender == seller else trade.quote_asset
    return {
        'plan': (None, 'propose', 'Confirm the trade plan together', 'Propose sending order'),
        'proposed': (buyer if flow.proposed_by == seller else seller, 'agree',
                     f'{asset(first)} goes first, then {asset(second)}', 'Agree to this order'),
        'ready': (first, 'mark_payment_sent', f'First transfer · {asset(first)}', f'I sent {asset(first)}'),
        'sent': (second, 'mark_payment_received', f'Verify the first transfer · {asset(first)}',
                 f'I received {asset(first)}'),
        'received': (second, 'mark_released', f'Second transfer · {asset(second)}', f'I sent {asset(second)}'),
        'released': (first, 'mark_completed', f'Check your {asset(second)} receipt',
                     f'I received {asset(second)} · complete trade'),
    }


def escrow_steps(trade, flow):
    seller, buyer = parties(trade)
    provider = flow.provider_id
    return {
        'invited': (provider, 'accept_case', 'Waiting for the approved provider', 'Accept assignment'),
        'assigned': (seller, 'deposit', 'Seller records the simulated HNS deposit', 'Record test deposit'),
        'deposited': (provider, 'confirm_deposit', 'Provider checks the full deposit', 'Confirm test HNS held'),
        'held': (buyer, 'pay', f'Buyer records the simulated {trade.quote_asset} payment', 'Record test payment'),
        'paid': (seller, 'confirm_quote', f'Seller checks the {trade.quote_asset} receipt', 'Confirm test receipt'),
        'cleared': (provider, 'release', 'Provider releases the listed HNS to the buyer', 'Record test release'),
        'released': (buyer, 'confirm_hns', 'Buyer checks the full HNS receipt', 'Confirm test HNS received'),
    }


DIRECT = {'propose': ('proposed', 'matched'), 'agree': ('ready', 'matched'),
          'mark_payment_sent': ('sent', 'payment_sent'), 'mark_payment_received': ('received', 'payment_received'),
          'mark_released': ('released', 'released'), 'mark_completed': ('done', 'completed')}
ESCROW = {'accept_case': ('assigned', 'matched'), 'deposit': ('deposited', 'payment_sent'),
          'confirm_deposit': ('held', 'payment_received'), 'pay': ('paid', 'payment_received'),
          'confirm_quote': ('cleared', 'payment_received'), 'release': ('released', 'released'),
          'confirm_hns': ('done', 'completed')}


def can_start(trade):
    return trade.milestone == 'matched' and not (trade.alice_lock_txid or trade.bob_lock_txid
                                                  or (trade.terms_snapshot or {}).get('escrow'))


def valid_direct_record(trade, flow):
    seller, buyer = parties(trade)
    if seller == buyer:
        return False
    if flow.stage == 'plan':
        return can_start(trade)
    if flow.first_sender not in (seller, buyer):
        return False
    if flow.stage == 'proposed' and flow.proposed_by not in (seller, buyer):
        return False
    first = trade.alice_lock_txid if flow.first_sender == seller else trade.bob_lock_txid
    second = trade.bob_lock_txid if flow.first_sender == seller else trade.alice_lock_txid
    if flow.stage in ('proposed', 'ready'):
        return not (first or second)
    if flow.stage in ('sent', 'received'):
        return bool(first) and not second
    return flow.stage == 'released' and bool(first and second)


def current_step(trade, actor):
    flow = trade.flow
    if trade.status != 'matched' or trade.admin_review_status == 'in_review':
        return None
    if not flow:
        if not can_start(trade):
            return None
        flow = Settlement(stage='plan')
    quote = (trade.terms_snapshot or {}).get('escrow')
    if bool(flow.provider_id) != bool(quote) or (quote and quote['provider_id'] != flow.provider_id):
        return None
    if flow.provider_id:
        if (flow.provider_id in parties(trade) or not provider_for(flow.quote)
                or (flow.stage != 'invited' and not flow.reference)):
            return None
        steps = escrow_steps(trade, flow)
    else:
        steps = direct_steps(trade, flow)
        if not valid_direct_record(trade, flow):
            return None
    if flow.stage not in steps:
        return None
    assigned, action, title, label = steps[flow.stage]
    return dict(action=action if assigned in (None, actor) else None, title=title, label=label,
                version=flow.version or 0, stage=flow.stage)


def hold(trade, reason, actor=None):
    if trade.status != 'matched' or trade.admin_review_status == 'in_review':
        abort(409, 'This room is already closed or under review.')
    trade.status = 'disputed'
    trade.admin_resolution = None
    trade.last_actor_user_id = actor or session['user_id']
    trade.admin_review_status = 'in_review'
    trade.latest_note = 'Review requested. Pause all transfers and preserve your evidence.'
    if trade.flow:
        trade.flow.version += 1
        trade.flow.hold_confirmed_at = None
    record('trade', trade.id, 'hold', reason, actor)


def progress(trade, actor, action):
    """Caller holds the trade lock. Re-evaluate actor, version and policy on every write."""
    flow = trade.flow
    if not flow and can_start(trade):
        flow = Settlement(trade=trade, stage='plan', version=0)
        db.session.add(flow)
    if not flow or trade.status != 'matched' or trade.admin_review_status == 'in_review':
        abort(409, 'Trade paused or closed. Request review for any unresolved transfers.')
    if request.form.get('version') != str(flow.version):
        abort(409, 'This step changed. Reload the room.')
    if flow.provider_id and not provider_for(flow.quote, lock=True):
        abort(409, 'Provider unavailable. Pause and request review.')
    step = current_step(trade, actor)
    if not step or not action or action != step['action']:
        abort(409, 'Only the assigned participant can record the current step.')
    if request.form.get('confirmed') != 'yes':
        abort(400, 'Confirm the step before continuing.')
    seller, buyer = parties(trade)
    detail = step['label']
    if action == 'propose':
        first = request.form.get('first')
        if first not in ('seller', 'buyer'):
            abort(400, 'Choose who sends first.')
        flow.first_sender = seller if first == 'seller' else buyer
        flow.proposed_by = actor
        detail = f'Proposed HNS {first} sends first.'
    elif action in ('mark_payment_sent', 'mark_released'):
        txid = checked_txid(trade, actor, request.form.get('txid', ''))
        setattr(trade, 'alice_lock_txid' if actor == seller else 'bob_lock_txid', txid)
        detail += ' · ' + txid
    elif action == 'accept_case':
        flow.reference = 'DEMO-ONLY-' + secrets.token_hex(8)
    elif action == 'confirm_hns':
        flow.fee_earned_at = datetime.utcnow()
    flow.stage, trade.milestone = (ESCROW if flow.provider_id else DIRECT)[action]
    flow.version += 1
    if flow.stage == 'done':
        trade.status = 'completed'
    trade.latest_note = detail if action != 'accept_case' else 'Provider accepted the simulation. No funds should move.'
    record('step', trade.id, action, detail)


def checked_txid(trade, actor, value):
    seller, _ = parties(trade)
    pattern = r'0x[0-9a-fA-F]{64}' if actor != seller and trade.payment_asset.get('chain_id') else r'[0-9a-fA-F]{64}'
    if not re.fullmatch(pattern, value.strip()):
        abort(400, 'Check the transaction ID for the agreed network.')
    return value.strip()


def correct_transfer(trade, actor):
    flow = trade.flow
    if (not flow or flow.provider_id or flow.quote or not valid_direct_record(trade, flow)
            or trade.status != 'matched' or trade.admin_review_status == 'in_review'
            or flow.stage not in ('sent', 'released') or request.form.get('version') != str(flow.version)):
        abort(409, 'The transfer cannot be edited. Request review if needed.')
    seller, _ = parties(trade)
    if (flow.first_sender == actor) != (flow.stage == 'sent'):
        abort(403)
    if set(request.form) != {'txid', 'version', 'safety_token'}:
        abort(400)
    field = 'alice_lock_txid' if actor == seller else 'bob_lock_txid'
    txid = checked_txid(trade, actor, request.form['txid'])
    record('step', trade.id, 'correct_txid', f'{getattr(trade, field)} → {txid}')
    setattr(trade, field, txid)
    flow.version += 1
    trade.latest_note = 'Sender corrected a transaction ID. Recheck it in your own wallet.'


def agent_terms(quote):
    if not quote:
        return {}
    return {'simulation_only': True, 'escrow': {
        k: quote[k] for k in ('mode', 'key', 'asset', 'fee', 'fee_bps', 'deposit', 'payer', 'expires')}}


def public_terms(quote):
    return {k: quote[k] for k in ('mode', 'key', 'name', 'asset', 'fee', 'fee_bps', 'deposit',
                                     'payer', 'limit', 'reviewed', 'expires')}


def _review_digest(values, policy):
    # Sign only a digest. Never expose internal IDs in a client-readable token.
    payload = json.dumps([safety_token(), session.get('user_id'), values, policy], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def review_key(values, policy):
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt='settlement-review').dumps(
        [secrets.token_hex(24), _review_digest(values, policy)])


def verify_review(values, policy):
    from itsdangerous import URLSafeTimedSerializer, BadSignature
    try:
        key, digest = URLSafeTimedSerializer(current_app.secret_key, salt='settlement-review').loads(
            request.form.get('review_key', ''), max_age=1800)
    except BadSignature:
        abort(400, 'Review the fee and deposit before publishing.')
    if not secrets.compare_digest(digest, _review_digest(values, policy)):
        abort(409, 'Terms changed. Review the fee and deposit again.')
    if Record.query.filter_by(publication_key=key).first():
        abort(409, 'This review has already been submitted. Check your listings.')
    return key


def maker_checks(offers):
    ids = {offer.creator_id for offer in offers}
    if not ids:
        return {}
    reviews = Review.query.filter(Review.scope == 'identity', Review.user_id.in_(ids)).all()
    result = {uid: dict(verified=None, count=0) for uid in ids}
    for review in reviews:
        if review.active:
            result[review.user_id]['verified'] = review
    for attr in (P2PTrade.creator_id, P2PTrade.counterparty_id):
        rows = db.session.query(attr, db.func.count(P2PTrade.id)).join(
            Settlement, Settlement.trade_id == P2PTrade.id).filter(
                attr.in_(ids), P2PTrade.status == 'completed', Settlement.stage == 'done',
                Settlement.provider_id.is_(None), P2PTrade.admin_review_status != 'in_review'
            ).group_by(attr).all()
        for uid, count in rows:
            result[uid]['count'] += count
    return result


def receipt_entries(trade):
    seller, buyer = parties(trade)
    roles = {seller: 'HNS seller', buyer: 'HNS buyer'}
    return [f"{r.created_at:%Y-%m-%d %H:%M} UTC · {roles.get(r.actor, 'Provider')} · {r.detail}"
            for r in history('step', trade.id)]


def confirm_bond_result(result, maker, amount, *, debit=False):
    """Require the wallet's affirmative receipt before advertising a lock or refund."""
    from services.gems_service import GemsServiceError
    field = 'amountDeducted' if debit else 'amountCredited'
    if (not isinstance(result, dict) or result.get('success') is not True
            or result.get('userId') != maker or type(result.get(field)) is not int
            or result[field] != amount or not isinstance(result.get('transactionId'), str)
            or not result['transactionId'].strip()):
        raise GemsServiceError('Wallet response requires manual reconciliation.')


def refund(trade, credit):
    """Durably reserve exactly one wallet attempt. Ambiguous results require reconciliation."""
    from services.gems_service import GemsServiceError
    from flask import flash
    if (trade.admin_review_status == 'in_review' or trade.status not in ('completed', 'canceled', 'no_show')
            or trade.creator_id != trade.offer.creator_id or trade.maker_bond_status != 'locked' or trade.offer.maker_bond_status != 'locked'
            or trade.maker_bond_amount <= 0 or trade.offer.gems_stake != trade.maker_bond_amount):
        abort(409, 'The bond is unavailable or held for review.')
    tid, oid, maker, amount = trade.id, trade.offer_id, trade.creator_id, trade.maker_bond_amount
    trade.maker_bond_status = trade.offer.maker_bond_status = 'refunding'
    record('bond', tid, 'reserved')
    # This commit includes the trade event. Never repeat a possibly delivered
    # external credit if this worker dies or the final commit fails.
    db.session.commit()
    try:
        result = credit(maker, amount, f'Liquidity.spot maker bond refund for trade #{tid}',
               metadata=dict(service='liquidity-spot', operation_type='maker_bond_refund',
                             trade_id=tid, offer_id=oid, refund_reference=f'p2p-bond-{tid}'))
        confirm_bond_result(result, maker, amount)
    except GemsServiceError:
        trade.maker_bond_status = trade.offer.maker_bond_status = 'reconcile'
        trade.maker_bond_error = 'Confirm the wallet ledger before any further action.'
        trade.admin_review_status = 'in_review'
        record('bond', tid, 'reconcile')
        flash('The trade is closed. The bond refund needs wallet reconciliation.', 'warning')
    else:
        for row in (trade, trade.offer):
            row.maker_bond_status = 'refunded'
            row.maker_bond_released_at = datetime.utcnow()
            row.maker_bond_resolution = 'refunded'
            row.maker_bond_error = None
        record('bond', tid, 'refunded')
        flash('Maker Gems bond refunded.', 'success')
    db.session.commit()

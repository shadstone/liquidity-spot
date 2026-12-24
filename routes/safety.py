"""Human-only review, incident reporting and separate, case-scoped provider access."""
from datetime import datetime, timedelta
from decimal import Decimal
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.orm.exc import StaleDataError

from models import db, User, P2PTrade, P2POffer
from routes.auth import login_required
from services import trade_safety as safety
from services.listing_inquiries import ListingInquiry
from services.trade_events import emit_trade_event, lock_trade_message_writes
from services.payment_assets import PAYMENT_ASSETS

safety_bp = Blueprint('safety', __name__)


@safety_bp.app_errorhandler(StaleDataError)
def stale_update(error):
    db.session.rollback()
    return 'The record changed. Reload it before continuing.', 409


@safety_bp.after_app_request
def private_pages(response):
    if request.blueprint == 'safety' or request.path.startswith(('/p2p/trades/', '/admin/')):
        response.headers['Cache-Control'] = 'no-store, private'
    return response


@safety_bp.before_request
def protect_writes():
    if request.method == 'POST':
        if request.content_length is not None and request.content_length > 16384:
            abort(413)
        safety.require_token()


def reason():
    value = request.form.get('reason', '').strip()
    if not 3 <= len(value) <= 1000 or '\x00' in value:
        abort(400, 'Provide a short reason or evidence reference (3–1,000 characters).')
    return value


def provider_account():
    if not safety.pilot():
        abort(404)
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    if not user or session.get('auth_method') != 'gfavip' or user.tier not in ('free', 'paid', 'team'):
        abort(403)
    return uid


@safety_bp.get('/p2p/providers')
def directory():
    if not safety.pilot():
        abort(404)
    return render_template('providers.html', providers=safety.providers(), assets=PAYMENT_ASSETS)


@safety_bp.get('/p2p/provider/cases')
@login_required
def cases():
    uid = provider_account()
    cases = safety.Settlement.query.filter_by(provider_id=uid).order_by(
        safety.Settlement.trade_id.desc()).all()
    nomination = safety.Review.query.filter_by(user_id=uid, scope='escrow', status='pending').first()
    earned = sum(Decimal(c.quote['fee']) for c in cases if c.fee_earned_at and c.trade.status == 'completed')
    return render_template('provider_cases.html', cases=cases, nomination=nomination, earned=earned)


@safety_bp.post('/p2p/provider/quote')
@login_required
def quote_fee():
    uid = provider_account()
    nomination = safety.Review.query.filter_by(
        user_id=uid, scope='escrow', status='pending').with_for_update().first_or_404()
    if (request.form.get('key') != nomination.key or nomination.expires_at <= datetime.utcnow()
            or nomination.reviewed_name != nomination.user.username):
        abort(409, 'The nomination changed or expired.')
    bps = request.form.get('bps', '')
    if not re.fullmatch('[1-9][0-9]{0,2}', bps) or int(bps) > 500:
        abort(400, 'Use a whole number of basis points between 1 and 500.')
    nomination.fee_bps = int(bps)
    nomination.quoted_at = datetime.utcnow()
    nomination.revision += 1
    safety.record('review', nomination.id, 'quote', f'{nomination.key} · {bps} bps')
    db.session.commit()
    return redirect(url_for('.cases'))


@safety_bp.route('/p2p/provider/cases/<int:trade_id>', methods=['GET', 'POST'])
@login_required
def provider_case(trade_id):
    uid = provider_account()
    trade = P2PTrade.query.get_or_404(trade_id)
    if request.method == 'POST':
        lock_trade_message_writes(trade)
    flow = trade.flow
    if (not flow or flow.provider_id != uid or not flow.quote
            or flow.quote.get('provider_id') != uid or uid in safety.parties(trade)):
        abort(404)
    if request.method == 'POST':
        action = request.form.get('action')
        if request.form.get('version') != str(flow.version):
            abort(409)
        if action == 'ack_hold':
            if trade.status != 'disputed' or flow.hold_confirmed_at or not safety.provider_for(flow.quote, lock=True):
                abort(409)
            flow.hold_confirmed_at = datetime.utcnow()
            flow.version += 1
            safety.record('step', trade.id, action, 'Provider acknowledged the hold.')
        elif action in ('decline', 'pause_case'):
            if (action == 'decline' and flow.stage != 'invited') or not safety.provider_for(flow.quote, lock=True):
                abort(409)
            safety.hold(trade, 'Provider declined the assignment. No substitute allowed.'
                        if action == 'decline' else 'Provider requested independent review. ' + reason())
        else:
            safety.progress(trade, uid, action)
        trade.last_actor_user_id = None
        trade.updated_at = datetime.utcnow()
        emit_trade_event(trade, 'p2p.dispute_opened' if action in ('decline', 'pause_case') else 'p2p.trade_updated', None)
        db.session.commit()
        return redirect(url_for('.provider_case', trade_id=trade.id))
    return render_template('provider_case.html', trade=trade, escrow=flow.quote,
                           step=safety.current_step(trade, uid), eligible=bool(safety.provider_for(flow.quote)))


@safety_bp.post('/safety/report/<kind>/<int:target_id>')
def report(kind, target_id):
    from routes.main import _ensure_session_user
    note = reason()
    uid = session.get('user_id')
    new_hold = False
    if kind == 'offer':
        offer = P2POffer.query.get_or_404(target_id)
        if offer.status not in ('open', 'suspended', 'matched', 'canceled'):
            abort(404)
        if not uid:
            uid = _ensure_session_user().id
        destination = url_for('main.p2p_offer_details', offer_id=target_id)
    elif kind == 'inquiry':
        inquiry = ListingInquiry.query.get_or_404(target_id)
        if uid not in (inquiry.owner_id, inquiry.inquirer_id) or inquiry.kind != 'p2p':
            abort(404)
        destination = url_for('inquiries.room', inquiry_id=target_id)
    elif kind == 'trade':
        trade = P2PTrade.query.get_or_404(target_id)
        if uid not in safety.parties(trade):
            abort(404)
        lock_trade_message_writes(trade)
        if trade.status == 'matched' and trade.admin_review_status != 'in_review':
            safety.hold(trade, 'Private report filed.')
            new_hold = True
            emit_trade_event(trade, 'p2p.dispute_opened', uid)
        destination = url_for('main.p2p_trade_room', trade_id=target_id)
    else:
        abort(404)
    # An earlier report may still be open after a reviewer resumes a room.
    # Repeating that concern must never roll back a new hold.
    if not new_hold and safety.Report.query.filter_by(
            kind=kind, target_id=target_id, reporter=uid, reason=note, resolved_at=None).first():
        abort(409, 'This report is already awaiting review.')
    db.session.add(safety.Report(kind=kind, target_id=target_id, reporter=uid, reason=note))
    db.session.commit()
    flash('Your report is in the private review queue. Keep evidence and pause any transfers.', 'success')
    return redirect(destination)


@safety_bp.get('/admin/safety')
def queue():
    uid = safety.reviewer()
    reports = safety.Report.query.filter_by(resolved_at=None).order_by(safety.Report.id).all()
    reviews = safety.Review.query.filter(safety.Review.user_id != uid)
    if not safety.pilot():
        reviews = reviews.filter_by(scope='identity')
    return render_template('safety_queue.html', assets=PAYMENT_ASSETS,
        reviews=reviews.order_by(safety.Review.id.desc()).all(),
        reports=[item for item in reports if independent(item, uid)],
        history=safety.history,
        bonds=P2POffer.query.filter(P2POffer.creator_id != uid, P2POffer.status.in_(
            ['funding', 'bond_failed', 'canceling', 'refund_failed'])).all(),
        offers=[o for o in P2POffer.query.filter_by(status='suspended').all()
                if uid not in (o.creator_id, (o.escrow_policy or {}).get('provider_id'))])


def independent(item, uid):
    if item.reporter == uid:
        return False
    if item.kind == 'trade':
        trade = db.session.get(P2PTrade, item.target_id)
        return trade and not safety.conflicted(trade, uid)
    if item.kind == 'inquiry':
        inquiry = db.session.get(ListingInquiry, item.target_id)
        return inquiry and uid not in (inquiry.owner_id, inquiry.inquirer_id)
    offer = db.session.get(P2POffer, item.target_id)
    return offer and uid not in (offer.creator_id, (offer.escrow_policy or {}).get('provider_id'))


def back():
    db.session.commit()
    return redirect(url_for('.queue'))


@safety_bp.post('/admin/safety/reviews')
def nominate():
    uid = safety.reviewer()
    subject = User.query.filter_by(id=request.form.get('account', '').strip()).with_for_update().first()
    scope = request.form.get('scope')
    if not subject or subject.id == uid or subject.tier not in ('free', 'paid', 'team') or not subject.username:
        abort(400, 'Choose a different registered account by its permanent ID.')
    if scope not in ('identity', 'escrow') or (scope == 'escrow' and not safety.pilot()):
        abort(400)
    check = safety.Review.query.filter_by(user_id=subject.id, scope=scope).with_for_update().first()
    if check and (check.active or check.status == 'revoked' or (check.status == 'pending' and check.expires_at > datetime.utcnow())):
        abort(409, 'Suspend the active approval first. Revoked accounts cannot be nominated again.')
    if not check:
        check = safety.Review(scope=scope, user_id=subject.id)
        db.session.add(check)
    else:
        check.revision += 1
    check.status, check.proposer, check.evidence = 'pending', uid, reason()
    check.reviewed_name = subject.username
    check.quoted_at = check.approved_at = check.reviewer = None
    check.expires_at = datetime.utcnow() + timedelta(days=90)
    if scope == 'escrow':
        check.asset = request.form.get('asset')
        limit = request.form.get('limit', '')
        bps = request.form.get('bps', '')
        if (check.asset not in PAYMENT_ASSETS or not re.fullmatch('[1-9][0-9]{0,6}', limit)
                or int(limit) > 100000 or not re.fullmatch('[1-9][0-9]{0,2}', bps) or int(bps) > 500):
            abort(400, 'Choose a route, a whole HNS cap up to 100,000, and a fee of 1–500 basis points.')
        check.fee_bps, check.limit_hns = int(bps), limit
    db.session.flush()
    safety.record('review', check.id, 'propose',
                  f'{check.key} · {subject.username} · {check.asset} · {check.limit_hns} HNS · {check.fee_bps} bps · {check.evidence}')
    return back()


@safety_bp.post('/admin/safety/reviews/<int:review_id>')
def decide(review_id):
    uid = safety.reviewer()
    check = safety.Review.query.filter_by(id=review_id).with_for_update().first_or_404()
    action = request.form.get('action')
    if uid == check.user_id or (check.scope == 'escrow' and not safety.pilot()):
        abort(403)
    if request.form.get('key') != check.key or check.status == 'revoked':
        abort(409)
    note = reason()
    if action == 'approve':
        if (check.user.tier not in ('free', 'paid', 'team') or uid == check.proposer or check.status != 'pending' or check.expires_at <= datetime.utcnow()
                or check.reviewed_name != check.user.username or (check.scope == 'escrow' and not check.quoted_at)):
            abort(409, 'An independent second reviewer must confirm a current nomination.')
        check.reviewer, check.status, check.approved_at = uid, 'approved', datetime.utcnow()
    elif action in ('suspend', 'revoke'):
        check.status = 'suspended' if action == 'suspend' else 'revoked'
    else:
        abort(400)
    check.revision += 1
    safety.record('review', check.id, action, check.key + ' · ' + note)
    if check.scope == 'escrow' and action != 'approve':
        # Commit revocation first so no new approval check can succeed. Only
        # then acquire trade locks, in the same order as normal room writes.
        db.session.commit()
        ids = db.session.query(safety.Settlement.trade_id).join(P2PTrade).filter(
            safety.Settlement.provider_id == check.user_id, P2PTrade.status == 'matched').all()
        for (tid,) in sorted(ids):
            trade = db.session.get(P2PTrade, tid)
            lock_trade_message_writes(trade)
            if trade.status == 'matched' and not safety.provider_for(trade.flow.quote):
                safety.hold(trade, 'Provider suspended or revoked. Independent review required.')
                trade.last_actor_user_id = None
                emit_trade_event(trade, 'p2p.dispute_opened', None)
                db.session.commit()  # Release event locks before acquiring the next trade lock.
    return back()


@safety_bp.post('/admin/safety/reports/<int:report_id>')
def resolve_report(report_id):
    uid = safety.reviewer()
    item = safety.Report.query.filter_by(id=report_id).with_for_update().first_or_404()
    if item.resolved_at:
        abort(409)
    if not independent(item, uid):
        abort(403)
    item.resolution = reason()
    item.resolved_at = datetime.utcnow()
    safety.record('report', item.id, 'close', item.resolution)
    return back()


@safety_bp.post('/admin/safety/offers/<int:offer_id>')
def moderate(offer_id):
    uid = safety.reviewer()
    offer = P2POffer.query.filter_by(id=offer_id).with_for_update().first_or_404()
    if uid in (offer.creator_id, (offer.escrow_policy or {}).get('provider_id')):
        abort(403)
    action = request.form.get('action')
    if (action, offer.status) not in (('suspend', 'open'), ('restore', 'suspended')):
        abort(409)
    offer.status = 'suspended' if action == 'suspend' else 'open'
    safety.record('offer', offer.id, action, reason())
    return back()

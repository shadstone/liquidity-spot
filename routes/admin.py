from flask import abort, Blueprint, render_template, request, flash, redirect, url_for, session
from routes.auth import login_required
from functools import wraps
from datetime import datetime
from models import P2PTrade, Swap, SwapMessage, User, db
from services import trade_safety as safety
from services.gems_service import GemsServiceError, credit_gems as wallet_credit_gems, is_wallet_service_configured
from services.trade_events import emit_trade_event, lock_trade_bond_writes

admin_bp = Blueprint('admin', __name__)

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('tier') != 'team':
            flash('Access denied. Admin only.', 'error')
            return redirect(url_for('main.dashboard'))
        return f(*args, **kwargs)
    return decorated_function

@admin_bp.route('/admin/credit', methods=['GET'])
@login_required
@admin_required
def credit():
    uid = safety.reviewer()
    recent_p2p_trades = P2PTrade.query.order_by(P2PTrade.updated_at.desc()).limit(20).all()
    flagged_p2p_trades = P2PTrade.query.filter(
        (P2PTrade.admin_review_status == 'in_review') |
        (P2PTrade.status.in_(['disputed', 'no_show']) & (P2PTrade.admin_review_status != 'resolved')) |
        P2PTrade.maker_bond_status.in_(['reconcile', 'refunding'])
    ).order_by(P2PTrade.updated_at.desc()).all()
    recent_swaps = Swap.query.order_by(Swap.updated_at.desc()).limit(20).all()
    flagged_swaps = Swap.query.filter(
        (Swap.status == 'disputed') |
        (Swap.admin_review_status == 'in_review')
    ).order_by(Swap.updated_at.desc()).all()
    return render_template(
        'admin.html',
        recent_p2p_trades=recent_p2p_trades,
        flagged_p2p_trades=[t for t in flagged_p2p_trades if not safety.conflicted(t, uid)],
        history=safety.history,
        recent_swaps=recent_swaps,
        flagged_swaps=flagged_swaps
    )

@admin_bp.route('/admin/credit', methods=['POST'])
@login_required
@admin_required
def credit_gems():
    user_id = request.form.get('user_id')
    amount = request.form.get('amount')
    reason = request.form.get('reason')

    if not is_wallet_service_configured():
        flash('Wallet Service API is not configured.', 'error')
        return redirect(url_for('admin.credit'))

    try:
        data = wallet_credit_gems(
            user_id,
            int(amount),
            reason,
            metadata={
                'service': 'liquidity-spot',
                'operation_type': 'admin_manual_credit'
            }
        )
        flash(f"Successfully credited {data.get('amountCredited')} gems to {data.get('userId')}", 'success')
    except (ValueError, GemsServiceError) as e:
        flash(f"Request failed: {str(e)}", 'error')
        
    return redirect(url_for('admin.credit'))

@admin_bp.route('/admin/p2p-trades/<int:trade_id>/resolve', methods=['POST'])
@login_required
@admin_required
def resolve_p2p_trade(trade_id):
    safety.require_token()
    uid = safety.reviewer()
    trade = P2PTrade.query.get_or_404(trade_id)
    lock_trade_bond_writes(trade)
    if safety.conflicted(trade, uid):
        abort(403)
    if (trade.status not in ('disputed', 'no_show', 'canceled')
            or (trade.status == 'canceled' and trade.admin_review_status != 'in_review')
            or trade.admin_review_status == 'resolved'
            or trade.maker_bond_status in ('refunding', 'reconcile')
            or request.form.get('version') != str(trade.flow.version if trade.flow else 0)):
        abort(409, 'No current dispute to resolve or wallet reconciliation pending.')
    note = request.form.get('reason', '').strip()
    decision = request.form.get('decision')
    bond = request.form.get('bond_action', 'none')
    if (not 3 <= len(note) <= 1000 or '\x00' in note or decision not in ('resume', 'canceled', 'no_show')
            or bond not in ('none', 'refund_full', 'slash_full')):
        abort(400)
    if (trade.terms_snapshot or {}).get('escrow') and (bond != 'none' or not safety.pilot()):
        abort(409)
    if decision == 'resume':
        if (trade.status != 'disputed' or bond != 'none' or
                (not trade.flow and not safety.can_start(trade)) or
                (trade.flow and trade.flow.provider_id and not safety.provider_for(trade.flow.quote, lock=True))):
            abort(409, 'Cannot resume an invalid or unavailable case.')
        trade.status = 'matched'
    else:
        if trade.status != 'disputed' and decision != trade.status:
            abort(409)
        if (trade.offer.maker_bond_status == 'locked') != (trade.maker_bond_status == 'locked'):
            abort(409, 'Inconsistent bond records need reconciliation.')
        if (bond != 'none') != (trade.maker_bond_status == 'locked'):
            abort(409, 'A locked bond requires an explicit decision.')
        if bond != 'none' and (trade.offer.creator_id != trade.creator_id or trade.offer.maker_bond_status != 'locked'
                or trade.maker_bond_amount <= 0 or trade.offer.gems_stake != trade.maker_bond_amount):
            abort(409)
        if bond == 'refund_full' and not is_wallet_service_configured():
            abort(409, 'Wallet unavailable. Keep the bond on hold.')
        trade.status = decision
    if trade.flow:
        trade.flow.version += 1
    trade.admin_review_status, trade.admin_resolution, trade.admin_notes = 'resolved', decision, note
    if decision == 'resume' and not safety.current_step(trade, trade.creator_id):
        abort(409, 'This record cannot resume safely.')
    trade.last_actor_user_id = None
    trade.latest_note = 'Review decision · ' + decision.replace('_', ' ') + '. No transfer executed by the platform.'
    safety.record('trade', trade.id, decision, bond + ' · ' + note)
    if bond == 'slash_full':
        for row in (trade, trade.offer):
            row.maker_bond_status = 'slashed'
            row.maker_bond_released_at = datetime.utcnow()
            row.maker_bond_resolution = 'slashed_full'
            row.maker_bond_error = None
    emit_trade_event(trade, 'p2p.trade_canceled' if decision == 'canceled' else 'p2p.trade_updated', None)
    if bond == 'refund_full':
        safety.refund(trade, wallet_credit_gems)
    else:
        db.session.commit()
    flash(f'P2P trade #{trade.id} review recorded.', 'success')
    return redirect(url_for('admin.credit'))


@admin_bp.route('/admin/swaps/<int:swap_id>/resolve', methods=['POST'])
@login_required
@admin_required
def resolve_swap(swap_id):
    swap = Swap.query.get_or_404(swap_id)
    admin_review_status = request.form.get('admin_review_status') or swap.admin_review_status
    admin_resolution = request.form.get('admin_resolution') or swap.admin_resolution
    admin_notes = request.form.get('admin_notes')
    status = request.form.get('status') or swap.status
    reputation_action = request.form.get('reputation_action') or 'none'

    swap.admin_review_status = admin_review_status
    swap.admin_resolution = admin_resolution
    swap.status = status
    if admin_notes is not None:
        swap.admin_notes = admin_notes
    if status in ['completed', 'canceled', 'refunded']:
        swap.completed_at = swap.completed_at or datetime.utcnow()
    swap.latest_note = admin_notes or f'Admin review updated: {admin_review_status} / {admin_resolution or status}.'

    if reputation_action in ['alice_no_show', 'bob_no_show']:
        actor_id = swap.role_alice_user_id
        if reputation_action == 'bob_no_show':
            actor_id = next(
                (user_id for user_id in {swap.order.user_id, swap.matcher_id} if user_id != swap.role_alice_user_id),
                None
            )
        if actor_id:
            user = User.query.get(actor_id)
            if user:
                user.stale_no_shows = (user.stale_no_shows or 0) + 1
                user.disputed_swaps = (user.disputed_swaps or 0) + 1

    if admin_notes:
        db.session.add(SwapMessage(
            swap_id=swap.id,
            user_id=session['user_id'],
            message=f'Admin note: {admin_notes}'
        ))

    db.session.commit()
    flash(f'Atomic swap #{swap.id} admin review updated.', 'success')
    return redirect(url_for('admin.credit'))

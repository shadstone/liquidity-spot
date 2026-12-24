from flask import Flask, jsonify, render_template, request, session, url_for
from config import config
from models import db
from datetime import datetime, timedelta

def create_app(config_name='default'):
    app = Flask(__name__)
    
    # Ensure config_name is valid
    if config_name not in config:
        print(f"Warning: Config '{config_name}' not found. Using 'default'.", flush=True)
        config_name = 'default'
        
    app.config.from_object(config[config_name])
    from services.payment_assets import PAYMENT_ASSETS, format_decimal, transaction_url
    app.jinja_env.globals.update(payment_assets=list(PAYMENT_ASSETS.values()),
                                 format_decimal=format_decimal, transaction_url=transaction_url)

    db.init_app(app)

    from routes.auth import auth_bp
    app.register_blueprint(auth_bp)

    from routes.main import main_bp
    app.register_blueprint(main_bp)

    from routes.shakescape import shakescape_bp
    app.register_blueprint(shakescape_bp)

    from routes.admin import admin_bp
    app.register_blueprint(admin_bp)

    from routes.agents import agents_bp
    app.register_blueprint(agents_bp)

    from routes.agent_docs import agent_docs_bp
    app.register_blueprint(agent_docs_bp)

    from routes.safety import safety_bp
    from services.trade_safety import safety_token, pilot
    app.register_blueprint(safety_bp)
    app.jinja_env.globals.update(safety_token=safety_token, escrow_pilot=pilot)

    from routes.inquiries import inquiries_bp
    app.register_blueprint(inquiries_bp)

    @app.before_request
    def enforce_agent_credential_boundary():
        # Existing public guest forms must not silently ignore a scoped token
        # and publish as a newly-created guest. This is not global bot blocking.
        scheme, _, credential = request.headers.get('Authorization', '').partition(' ')
        if (scheme.lower() == 'bearer' and credential.strip().lower().startswith(('ls_agent_', 'gfavip-session-'))
                and not request.path.startswith('/api/agent/v1/')):
            response = jsonify({'error': 'Scoped agent credentials are accepted only by /api/agent/v1/ endpoints.'})
            response.status_code = 403
            response.headers['Cache-Control'] = 'no-store, private'
            return response

    @app.after_request
    def add_wallet_adapter_cors_headers(response):
        if request.path.startswith('/api/') and not request.path.startswith('/api/agent/'):
            response.headers['Access-Control-Allow-Origin'] = '*'
            response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
        return response

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith('/api/'):
            return jsonify({'error': 'Not found'}), 404
        return render_template('404.html'), 404

    @app.context_processor
    def inject_nav_notifications():
        if not session.get('user_id'):
            return {
                'nav_notification_count': 0,
                'nav_notifications': [],
                'current_user': None,
                'hellobar_items': [],
                'hellobar_count': 0,
                'hellobar_primary': None,
                'guest_recovery_notice': None,
                'nav_inquiry_unread_count': 0,
            }

        from models import User, Order, Swap, P2PTrade, P2PTradeParticipantState

        user_id = session['user_id']
        current_user = User.query.get(user_id)
        if not current_user:
            return {
                'nav_notification_count': 0,
                'nav_notifications': [],
                'current_user': None,
                'hellobar_items': [],
                'hellobar_count': 0,
                'hellobar_primary': None,
                'guest_recovery_notice': None,
                'nav_inquiry_unread_count': 0,
            }
        trades = P2PTrade.query.filter(
            (P2PTrade.creator_id == user_id) | (P2PTrade.counterparty_id == user_id)
        ).order_by(P2PTrade.updated_at.desc()).all()
        swaps = Swap.query.join(Order).filter(
            (Order.user_id == user_id) | (Swap.matcher_id == user_id)
        ).order_by(Swap.updated_at.desc()).all()

        states = P2PTradeParticipantState.query.filter_by(user_id=user_id).all()
        state_by_trade_id = {state.trade_id: state for state in states}

        notifications = []
        hellobar_items = []
        fallback_seen = datetime.min
        final_trade_statuses = {'completed', 'canceled', 'no_show'}
        final_swap_statuses = {'completed', 'refunded', 'canceled', 'disputed'}
        swap_step_labels = {
            'pending_secret': ('Alice', 'generate secret hash'),
            'initiated': ('Alice', 'post HNS lock'),
            'alice_locked': ('Bob', 'verify HNS and post BTC lock'),
            'bob_locked': ('Alice', 'verify BTC and claim BTC'),
            'alice_claimed': ('Bob', 'claim HNS'),
        }
        p2p_next_steps = {
            'matched': 'confirm the trade plan',
            'payment_sent': 'verify the first transfer',
            'payment_received': 'check your own wallet and review the room',
            'released': 'verify both sides and complete',
        }

        for trade in trades:
            state = state_by_trade_id.get(trade.id)
            last_seen_at = state.last_viewed_at if state else fallback_seen

            latest_message = None
            if trade.messages:
                latest_message = max(trade.messages, key=lambda message: message.created_at)

            reason = None
            if latest_message and latest_message.user_id != user_id and latest_message.created_at > last_seen_at:
                reason = 'New message'
            elif trade.updated_at and trade.updated_at > last_seen_at and trade.last_actor_user_id != user_id:
                reason = 'Trade update'

            if reason:
                notifications.append({
                    'trade_id': trade.id,
                    'reason': reason,
                    'status': trade.status,
                    'milestone': trade.milestone
                })

            if trade.status not in final_trade_statuses:
                if trade.side == 'sell':
                    is_hns_seller = trade.creator_id == user_id
                else:
                    is_hns_seller = trade.creator_id != user_id
                role_label = 'HNS seller' if is_hns_seller else 'HNS buyer'
                send_asset = 'HNS' if is_hns_seller else trade.quote_asset
                next_step = p2p_next_steps.get(trade.milestone, 'review the room')
                hellobar_items.append({
                    'kind': 'P2P',
                    'label': f'P2P Trade #{trade.id}',
                    'detail': ('Review in progress · stop transfers' if trade.status == 'disputed'
                               else 'Simulation only · no funds · review the escrow case' if (trade.terms_snapshot or {}).get('escrow')
                               else f'Next: {next_step} | You are the {role_label} and send {send_asset}'),
                    'href': url_for('main.p2p_trade_room', trade_id=trade.id),
                    'priority': 1,
                    'user_is_next': False,
                })

        for swap in swaps:
            if swap.status in final_swap_statuses:
                continue

            alice_id = swap.role_alice_user_id
            bob_id = swap.matcher_id if swap.order.user_id == alice_id else swap.order.user_id
            step_role, step_action = swap_step_labels.get(swap.status, ('Next party', 'continue swap'))
            next_actor_id = alice_id if step_role == 'Alice' else bob_id if step_role == 'Bob' else None
            next_actor = User.query.get(next_actor_id) if next_actor_id else None
            user_is_next = next_actor_id == user_id
            user_role = 'Alice' if alice_id == user_id else 'Bob'
            pending_since = swap.updated_at or swap.created_at or datetime.utcnow()
            reminder_due = datetime.utcnow() >= pending_since + timedelta(hours=18)
            action_prefix = 'Reminder due' if reminder_due and not user_is_next else 'Next action'
            hellobar_items.append({
                'kind': 'Atomic',
                'label': f'Atomic Swap #{swap.id}',
                'detail': f'{action_prefix}: {step_role} ({next_actor.username if next_actor else "Unknown"}) must {step_action} | You are {user_role} ({current_user.username})',
                'href': url_for('main.swap_details', id=swap.id),
                'priority': 0 if user_is_next else 2,
                'user_is_next': user_is_next,
            })

        hellobar_items.sort(key=lambda item: item['priority'])
        guest_recovery_notice = None
        if session.get('auth_method') == 'guest':
            guest_recovery_notice = {
                'title': f'Save your guest recovery key for {current_user.username}',
                'detail': 'Use it later to return as this same anonymous P2P identity, even from another browser.',
                'href': url_for('auth.guest_recovery'),
            }

        from services.listing_inquiries import unread_inquiry_count
        return {
            'current_user': current_user,
            'nav_notification_count': len(notifications),
            'nav_notifications': notifications[:5],
            'hellobar_items': hellobar_items[:3],
            'hellobar_count': len(hellobar_items),
            'hellobar_primary': hellobar_items[0] if hellobar_items else None,
            'guest_recovery_notice': guest_recovery_notice,
            'nav_inquiry_unread_count': unread_inquiry_count(user_id),
        }

    return app

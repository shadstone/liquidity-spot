"""Run the isolated community escrow simulation. Never import this file in the server."""
import os
from pathlib import Path
import re
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HOST = '127.0.0.1:5087'
ROLES = {
    'seller': ('HNS seller', 'free', '/p2p/offers/1'),
    'buyer': ('Guest buyer', 'guest', '/p2p/offers/1'),
    'provider': ('Community provider', 'paid', '/p2p/provider/cases'),
    'reviewer-a': ('Reviewer A', 'team', '/admin/safety'),
    'reviewer-b': ('Reviewer B', 'team', '/admin/safety'),
}


def create_demo():
    os.environ.setdefault('PYTHON_DOTENV_DISABLED', '1')
    from flask import abort, redirect, render_template_string, request, session
    from app import create_app
    from models import db, P2POffer, P2PTrade, User
    from services.trade_safety import pilot, require_token, Review

    app = create_app('testing')
    app.config.update(COMMUNITY_ESCROW_PILOT=True, SECRET_KEY=secrets.token_hex(32),
                      SESSION_COOKIE_NAME='liquidity_synthetic_demo', SESSION_COOKIE_SAMESITE='Strict',
                      TRUSTED_HOSTS=['127.0.0.1'])
    with app.app_context():
        if not pilot() or str(db.engine.url) != 'sqlite://':
            raise RuntimeError('Demo requires isolated test mode and in-memory SQLite.')
        db.create_all()
        for uid, (name, tier, _) in ROLES.items():
            db.session.add(User(id=uid, username='Demo ' + name, tier=tier))
        db.session.commit()

    def switch(state, uid):
        state.clear()
        name, tier, _ = ROLES[uid]
        state.update(user_id=uid, username='Demo ' + name, tier=tier,
                     auth_method='guest' if tier == 'guest' else 'gfavip',
                     trade_safety_token=secrets.token_urlsafe(24))

    @app.before_request
    def local_only():
        if request.host != HOST or request.remote_addr != '127.0.0.1':
            abort(403)
        if request.method == 'POST' and request.headers.get('Origin') not in (None, 'http://' + HOST):
            abort(403)
        if not (request.path.startswith(('/p2p', '/admin/safety', '/safety/', '/static/', '/inquiries/'))
                or request.path in ('/', '/demo', '/admin/credit', '/dashboard', '/tutorial')
                or request.path.startswith('/admin/p2p-trades/')):
            return redirect('/demo')
        if request.path == '/admin/credit' and request.method != 'GET':
            abort(403)
        if request.path == '/' or (not session.get('user_id') and request.path == '/p2p'):
            return redirect('/demo')

    @app.route('/demo', methods=['GET', 'POST'])
    def roles():
        if request.method == 'POST':
            require_token()
            uid = request.form.get('role')
            if uid not in ROLES:
                abort(400)
            switch(session, uid)
            if uid in ('buyer', 'seller') and P2PTrade.query.first():
                return redirect('/p2p/trades/1')
            return redirect(ROLES[uid][2])
        return render_template_string("""
            {% extends 'base.html' %}
            {% block content %}
            <section class="safety-panel">
                <h1>Try community escrow</h1>
                <p>Begin as Guest buyer. Offer #1 is for 1,000 HNS. Choose escrow to simulate a 5 HNS fee. Return here to change roles after each step.</p>
                <ol><li>Guest buyer accepts the listing.</li><li>Provider accepts case #1.</li>
                <li>Seller records a deposit. Provider confirms it.</li>
                <li>Buyer records payment. Seller confirms receipt.</li>
                <li>Provider records release. Buyer confirms receipt.</li></ol>
                <p>To test a dispute, pause as a trader. Check the hold as provider and the private report as a reviewer.</p>
                <form method="post"><input name="safety_token" type="hidden" value="{{ safety_token() }}">
                {% for uid, info in roles.items() %}<button name="role" value="{{ uid }}">{{ info[0] }}</button>{% endfor %}
                </form>
            </section>
            {% endblock %}""", roles=ROLES)

    @app.after_request
    def sandbox(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "connect-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if response.mimetype == 'text/html' and response.status_code == 200 and not response.is_streamed:
            html = response.get_data(as_text=True)
            html = re.sub(r'<script src="https://cdn.tailwindcss.com"></script>.*?</script>', '',
                          html, count=1, flags=re.S)
            style = (ROOT / 'scripts' / 'demo_community_escrow.css').read_text()
            banner = render_template_string("""
                <aside class="demo"><strong>LOCAL SIMULATION · No real payments</strong>
                <span>{{ session.username or "Choose a role" }}</span>
                <a href="/demo">Switch role</a><a href="/p2p">Marketplace</a></aside>""")
            response.set_data(html.replace('</head>', '<style>' + style + '</style></head>')
                              .replace('<a href="#main-content"', banner + '<a href="#main-content"', 1))
        return response

    def submit(uid, path, code=302, **data):
        client = app.test_client()
        with client.session_transaction(base_url='http://' + HOST) as state:
            switch(state, uid)
            data['safety_token'] = state['trade_safety_token']
        res = client.post(path, data=data, base_url='http://' + HOST)
        if res.status_code != code:
            raise RuntimeError('Failed to initialize the synthetic case.')
        return res

    submit('reviewer-a', '/admin/safety/reviews', account='provider', scope='escrow',
           asset='btc-bitcoin', bps='50', limit='2000', reason='Synthetic nomination only')
    submit('provider', '/p2p/provider/quote', key='1-1', bps='50')
    submit('reviewer-b', '/admin/safety/reviews/1', action='approve', key='1-2', reason='Synthetic approval only')
    with app.app_context():
        provider = Review.query.one()
        if not provider.active:
            raise RuntimeError('Test provider unavailable.')
        offer = P2POffer(creator_id='seller', side='sell', amount_hns=1000, price_btc_per_hns='0.000001',
                         payment_asset_id='btc-bitcoin', status='open',
                         escrow_policy=dict(mode='optional', **provider.quote(1000)))
        db.session.add(offer)
        db.session.commit()
    return app


if __name__ == '__main__':
    from werkzeug.serving import run_simple
    run_simple('127.0.0.1', 5087, create_demo(), use_debugger=False, use_reloader=False, threaded=False)

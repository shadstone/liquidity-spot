"""Synthetic end-to-end checks. No external HTTP, wallet credentials or real people."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import re
import unittest
from unittest.mock import patch

from app import create_app
from models import db, User, P2POffer, P2PTrade, P2PTradeFeedback
from services.listing_inquiries import ListingInquiry, serialize_listing
from services.trade_safety import Review, Settlement, Report, history, maker_checks, pilot
from services.agent_maker import serialize_offer
from routes.agents import trade_read_payload


class TradeSafetyTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app('testing')
        self.app.config['COMMUNITY_ESCROW_PILOT'] = True
        self.clients = {}
        with self.app.app_context():
            db.create_all()
            for uid, tier in [('maker', 'free'), ('taker', 'guest'), ('member', 'paid'),
                              ('one', 'team'), ('two', 'team'), ('third', 'free')]:
                db.session.add(User(id=uid, username='Test-' + uid, tier=tier))
                client = self.clients[uid] = self.app.test_client()
                with client.session_transaction() as state:
                    state.update(user_id=uid, tier=tier, username='Test-' + uid,
                                 auth_method='guest' if tier == 'guest' else 'gfavip',
                                 trade_safety_token=uid, cancel_before_payment_token=uid)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def post(self, uid, url, status=302, **data):
        data.setdefault('safety_token', uid)
        response = self.clients[uid].post(url, data=data)
        self.assertEqual(response.status_code, status, (uid, url, response.get_data(as_text=True)[:240]))
        return response

    def page(self, uid, url, status=200):
        res = self.clients[uid].get(url)
        self.assertEqual(res.status_code, status, url)
        return res.get_data(as_text=True)

    def nominate(self, account='member', scope='escrow', **opts):
        values = dict(account=account, scope=scope, asset='btc-bitcoin', bps='20',
                      limit='2000', reason='PRIVATE control checked')
        self.post('one', '/admin/safety/reviews', **{**values, **opts})
        with self.app.app_context():
            row = Review.query.filter_by(user_id=account, scope=scope).one()
            return row.key

    def decide(self, key, action='approve', uid='two', status=302):
        self.post(uid, '/admin/safety/reviews/' + key.split('-')[0], status,
                  key=key, action=action, reason='PRIVATE independent check')
        with self.app.app_context():
            return db.session.get(Review, int(key.split('-')[0])).key

    def approve(self, **opts):
        key = self.nominate(**opts)
        self.post('member', '/p2p/provider/quote', key=key, bps='50')
        with self.app.app_context():
            key = Review.query.filter_by(scope='escrow').one().key
        return self.decide(key)

    def publish(self, key=None, side='sell', mode='required', **kw):
        data = dict(side=side, amount_hns='1000', price='0.00001', payment_asset='btc-bitcoin', **kw)
        if key:
            data.update(provider=key, escrow_mode=mode)
            review = self.post('maker', '/p2p/offers', 200, _form_action='review', **data).get_data(as_text=True)
            self.assertIn('1005 HNS', review)
            self.assertIn('5 HNS fee', review)
            data['review_key'] = re.search('name="review_key" value="([^"]+)"', review)[1]
        self.post('maker', '/p2p/offers', _form_action='publish', **data)
        with self.app.app_context():
            return P2POffer.query.order_by(P2POffer.id.desc()).first().id

    def accept(self, oid, key=None, direct=False):
        data = dict(provider=key, settlement='direct' if direct else 'escrow') if key else {}
        self.post('taker', f'/p2p/offers/{oid}/accept', **data)
        with self.app.app_context():
            return P2PTrade.query.filter_by(offer_id=oid).one().id

    def act(self, tid, uid, action, version, status=302, **extra):
        url = f'/p2p/provider/cases/{tid}' if uid == 'member' else f'/p2p/trades/{tid}/action'
        return self.post(uid, url, status, action=action, version=str(version), confirmed='yes', **extra)

    def test_off_by_default_and_testing_only(self):
        with self.app.app_context():
            self.assertTrue(pilot())
            self.app.testing = False
            self.assertFalse(pilot())
            self.app.testing = True
            self.app.config['GFAVIP_WALLET_API_KEY'] = 'synthetic'
            self.assertFalse(pilot())
            self.app.config['GFAVIP_WALLET_API_KEY'] = None
            self.app.config['ALLOW_EXTERNAL_HTTP'] = True
            self.assertFalse(pilot())
            self.app.config.update(ALLOW_EXTERNAL_HTTP=False, COMMUNITY_ESCROW_PILOT=False)
        self.page('member', '/p2p/providers', 404)
        self.page('member', '/p2p/provider/cases', 404)
        self.page('maker', '/p2p?escrow=available', 400)
        self.post('one', '/admin/safety/reviews', 400,
            account='member', scope='escrow', reason='not enabled')
        self.post('maker', '/p2p/offers', 400, amount_hns='1000', price='1', side='sell', escrow_mode='optional')
        self.assertNotIn('escrow_mode', self.page('maker', '/p2p?view=post'))
        self.assertTrue(self.accept(self.publish()))

    def test_provider_pause_and_outsider_cannot_take_over(self):
        key = self.approve()
        tid = self.accept(self.publish(key), key)
        case = f'/p2p/provider/cases/{tid}'
        self.post('third', case, 404, action='accept_case', version='0', confirmed='yes')
        self.post('member', case, 400, action='accept_case', version='0')
        self.act(tid, 'member', 'accept_case', 0)
        self.act(tid, 'member', 'pause_case', 1, reason='PRIVATE manual review')
        self.act(tid, 'maker', 'deposit', 2, 409)
        self.assertNotIn('PRIVATE', self.page('maker', f'/p2p/trades/{tid}'))
        self.assertIn('PRIVATE manual review', self.page('one', '/admin/credit'))

    def test_mismatched_credit_stops_for_review_and_no_duplicate(self):
        tid = self.accept(self.publish())
        with self.app.app_context():
            trade = db.session.get(P2PTrade, tid)
            trade.maker_bond_amount = trade.offer.gems_stake = 7
            trade.maker_bond_status = trade.offer.maker_bond_status = 'locked'
            trade.flow.stage = trade.milestone = 'released'
            trade.flow.first_sender, trade.flow.version = 'maker', 5
            trade.alice_lock_txid, trade.bob_lock_txid = '1' * 64, '2' * 64
            db.session.commit()
        with patch('routes.main.wallet_credit_gems', return_value=dict(
                amountCredited=6, userId='maker', success=True, transactionId='test-refund')) as credit:
            self.act(tid, 'maker', 'mark_completed', 5)
            self.act(tid, 'maker', 'mark_completed', 6, 409)
            credit.assert_called_once()
        self.post('taker', f'/p2p/trades/{tid}/feedback', rating='5')
        with self.app.app_context():
            trade = db.session.get(P2PTrade, tid)
            self.assertEqual(trade.maker_bond_status, 'reconcile')
            self.assertEqual(trade.offer.maker_bond_status, 'reconcile')
            self.assertEqual(P2PTradeFeedback.query.count(), 0)

    def test_permissions_quote_and_two_distinct_reviewers(self):
        self.page('member', '/admin/safety', 403)
        self.page('taker', '/p2p/provider/cases', 403)
        self.post('one', '/admin/safety/reviews', 400, safety_token='')
        for account in ['one', 'taker']:
            self.post('one', '/admin/safety/reviews', 400, account=account, scope='identity', reason='evidence')
        key = self.nominate()
        self.assertIn('Quote a fee', self.page('member', '/p2p/provider/cases'))
        self.assertNotIn('Test-member', self.page('maker', '/p2p/providers'))
        self.decide(key, status=409)
        self.post('third', '/p2p/provider/quote', 404, key=key, bps='40')
        for fee in ['0', '501', '-1', '4.5']:
            self.post('member', '/p2p/provider/quote', 400, key=key, bps=fee)
        self.post('member', '/p2p/provider/quote', key=key, bps='50')
        key = self.decide(key, status=409)
        self.decide(key, uid='one', status=409)
        self.assertIn('0.5% quoted', self.page('two', '/admin/safety'))
        key = self.decide(key)
        self.post('member', '/p2p/provider/quote', 404, key=key, bps='250')
        directory = self.page('maker', '/p2p/providers')
        self.assertIn('Test-member', directory)
        self.assertNotIn('PRIVATE', directory)
        self.assertIn(key, self.page('maker', '/p2p?view=post'))
        self.decide(key, 'revoke', uid='one')
        self.assertNotIn('Test-member', self.page('maker', '/p2p/providers'))
        self.post('one', '/admin/safety/reviews', 409, account='member', scope='escrow', reason='blocked')

    def test_trader_review_separate_from_provider_and_ends_on_identity_change(self):
        key = self.decide(self.nominate('maker', 'identity'))
        oid = self.publish()
        url = f'/p2p/offers/{oid}'
        self.assertIn('Identity reviewed', self.page('taker', url))
        self.assertNotIn('Test-maker', self.page('third', '/p2p/providers'))
        with self.app.app_context():
            db.session.get(User, 'maker').username = 'Changed'
            db.session.commit()
        self.assertIn('Identity unverified', self.page('taker', url))
        self.decide(key, 'suspend')
        self.assertNotIn('PRIVATE', self.page('taker', url))

    def test_signed_review_rejects_edits_route_cap_and_downgrade(self):
        key = self.approve()
        data = dict(escrow_mode='required', amount_hns='1000', price='1', provider=key, side='sell')
        for changes in [{}, {'payment_asset': 'usdc-base'}, {'amount_hns': '2000'}, {'gems_stake': '1'},
                        {'amount_hns': '0.000001'}, {'provider': 'other'}]:
            self.post('maker', '/p2p/offers', 400, **{**data, **changes})
        self.post('member', '/p2p/offers', 400, _form_action='review', **data)
        review = self.post('maker', '/p2p/offers', 200, _form_action='review', **data).get_data(as_text=True)
        data['review_key'] = re.search('name="review_key" value="([^"]+)"', review)[1]
        for changes in [{'amount_hns': '1001'}, {'escrow_mode': 'direct'}, {'price': '2'}]:
            self.post('maker', '/p2p/offers', 409, **{**data, **changes})
        with self.app.app_context():
            self.assertEqual(P2POffer.query.count(), 0)
            q = Review.query.one().quote(Decimal('1.0001'))
            self.assertEqual((q['fee'], q['deposit']), ('0.005001', '1.005101'))
        oid = self.publish(key)
        for uid, choice, provider in [('taker', 'direct', key), ('taker', 'escrow', 'unreviewed'),
                                      ('member', 'escrow', key), ('taker', '', '')]:
            self.post(uid, f'/p2p/offers/{oid}/accept', 409, settlement=choice, provider=provider)
        self.assertTrue(self.accept(oid, key))

    def test_optional_explicit_direct_and_no_case_access(self):
        key = self.approve()
        oid = self.publish(key, mode='optional')
        self.assertIn('value="direct"', self.page('taker', f'/p2p/offers/{oid}'))
        self.post('taker', f'/p2p/offers/{oid}/accept', 409)
        tid = self.accept(oid, key, direct=True)
        self.page('member', f'/p2p/provider/cases/{tid}', 404)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Settlement, tid).quote)
            self.assertEqual(db.session.get(Settlement, tid).stage, 'plan')

    def test_both_directions_full_case_fee_and_public_private_views(self):
        key = self.approve()
        for side in ['buy', 'sell']:
            oid = self.publish(key, side)
            url = f'/p2p/offers/{oid}'
            self.assertIn('1005 HNS', self.page('taker', url))
            self.assertNotIn('value="direct"', self.page('taker', url))
            self.assertIn('seller fee 5 HNS', self.page('taker', '/p2p?escrow=available'))
            self.assertEqual(self.clients['taker'].get('/api/channel').json['p2p']['offers'], [])
            data = self.clients['taker'].get('/api/channel?version=2').json['p2p']['offers'][0]
            self.assertEqual(data['escrow']['deposit'], '1005')
            self.assertNotIn('provider_id', data['escrow'])
            tid = self.accept(oid, key)
            path = f'/p2p/trades/{tid}'
            case = f'/p2p/provider/cases/{tid}'
            seller, buyer = ('maker', 'taker') if side == 'sell' else ('taker', 'maker')
            self.post('maker', path + '/message', message='PRIVATE chat')
            self.page('member', path, 302)
            self.page('member', path + '/receipt.txt', 302)
            self.page('third', case, 404)
            self.assertNotIn('PRIVATE', self.page('member', case))
            self.assertNotIn('PRIVATE', self.page('third', url))
            self.assertIn('1005 HNS', self.page(seller, path))
            self.assertIn('to Test-member · simulated provider', self.page(seller, path))
            self.assertIn('from Test-member · simulated provider', self.page(buyer, path))
            self.assertIn('Waiting for the approved provider', self.page(buyer, path))
            self.act(tid, seller, 'accept_case', 0, 409)
            self.act(tid, 'member', 'release', 0, 409)
            steps = [('member', 'accept_case'), (seller, 'deposit'), ('member', 'confirm_deposit'),
                     (buyer, 'pay'), (seller, 'confirm_quote'), ('member', 'release'), (buyer, 'confirm_hns')]
            for version, (uid, action) in enumerate(steps):
                with self.app.app_context():
                    self.assertIsNone(db.session.get(Settlement, tid).fee_earned_at)
                self.assertIn(action, self.page(uid, case if uid == 'member' else path))
                self.act(tid, uid, action, version)
                self.act(tid, uid, action, version, 409)
            with self.app.app_context():
                trade = db.session.get(P2PTrade, tid)
                self.assertEqual(trade.status, 'completed')
                self.assertEqual(trade_read_payload(trade, seller)['send']['amount'], '1005')
                self.assertEqual(trade_read_payload(trade, buyer)['receive']['amount'], '1000')
                self.assertIsNotNone(trade.flow.fee_earned_at)
                self.assertTrue(trade.flow.reference.startswith('DEMO-ONLY-'))
                self.assertEqual(maker_checks([trade.offer])['maker']['count'], 0)
                for payload in [trade_read_payload(trade, 'maker'), serialize_offer(trade.offer),
                                serialize_listing('p2p', trade.offer)]:
                    self.assertTrue(payload['simulation_only'])
                    self.assertEqual(payload['escrow']['fee'], '5')
                    self.assertNotIn('PRIVATE', json.dumps(payload))
                    self.assertNotIn('provider_id', payload['escrow'])
            self.post(buyer, path + '/feedback', rating='5')
            self.post(seller, path + '/message', 409, message='late message')
            with self.app.app_context():
                self.assertEqual(P2PTradeFeedback.query.count(), 0)
            for trader in [buyer, seller]:
                txt = self.page(trader, path + '/receipt.txt')
                self.assertIn('1005 HNS including 5 HNS fee', txt)
                self.assertIn('earned in simulation', txt)
                self.assertTrue(self.clients[trader].get(path + '/receipt.pdf').data.startswith(b'%PDF'))
            self.assertIn('5 HNS earned in simulation', self.page('member', '/p2p/provider/cases'))

    def test_direct_guest_both_orders_and_sides_including_txid_correction(self):
        for side in ['sell', 'buy']:
            for first in ['seller', 'buyer']:
                tid = self.accept(self.publish(side=side))
                a, b = ('maker', 'taker') if (side == 'sell') == (first == 'seller') else ('taker', 'maker')
                path = f'/p2p/trades/{tid}'
                self.post(a, path + '/action', 400, action='propose', version='0', first=first, safety_token='')
                self.act(tid, a, 'mark_completed', 0, 409)
                self.act(tid, a, 'propose', 0, first=first)
                self.act(tid, a, 'agree', 1, 409)
                self.act(tid, b, 'agree', 1)
                self.act(tid, b, 'mark_payment_sent', 2, 409, txid='1' * 64)
                self.act(tid, a, 'mark_payment_sent', 2, txid='1' * 64)
                self.act(tid, a, 'mark_payment_received', 3, 409)
                self.post(a, path + '/update', 400, version='3', status_override='completed', txid='2' * 64)
                self.post(b, path + '/update', 403, version='3', txid='2' * 64)
                self.post(a, path + '/update', version='3', txid='2' * 64)
                self.act(tid, b, 'mark_payment_received', 3, 409)
                self.act(tid, b, 'mark_payment_received', 4)
                self.post(a, path + '/update', 409, version='5', txid='3' * 64)
                self.act(tid, b, 'mark_released', 5, txid='4' * 64)
                self.act(tid, b, 'mark_completed', 6, 409)
                self.act(tid, a, 'mark_completed', 6)
                self.act(tid, a, 'mark_completed', 6, 409)
                self.assertIn('1' * 64 + ' → ' + '2' * 64, self.page(b, path + '/receipt.txt'))
                self.post(a, f'/safety/report/trade/{tid}', reason='PRIVATE post-trade')
        with self.app.app_context():
            self.assertEqual(Report.query.count(), 4)
            self.assertEqual(maker_checks(P2POffer.query.all())['maker']['count'], 4)

    def test_legacy_rooms_and_manual_status_override(self):
        tid = self.accept(self.publish())
        with self.app.app_context():
            db.session.delete(db.session.get(Settlement, tid))
            db.session.commit()
        self.assertIn('Propose sending order', self.page('maker', f'/p2p/trades/{tid}'))
        self.act(tid, 'maker', 'propose', 0, first='seller')
        with self.app.app_context():
            db.session.delete(db.session.get(Settlement, tid))
            db.session.get(P2PTrade, tid).milestone = 'payment_sent'
            db.session.commit()
        self.assertIn('Review needed', self.page('maker', f'/p2p/trades/{tid}'))
        self.act(tid, 'taker', 'mark_completed', 0, 409)
        self.post('maker', f'/p2p/trades/{tid}/update', 409, milestone='completed', version='0')
        self.post('maker', f'/safety/report/trade/{tid}', reason='PRIVATE missing evidence')

    def test_dispute_hold_privacy_acknowledgement_and_resume(self):
        key = self.approve()
        tid = self.accept(self.publish(key), key)
        self.act(tid, 'member', 'accept_case', 0)
        self.act(tid, 'maker', 'deposit', 1)
        self.act(tid, 'member', 'confirm_deposit', 2)
        url = f'/p2p/trades/{tid}'
        self.post('third', f'/safety/report/trade/{tid}', 404, reason='unauthorized')
        self.post('taker', f'/safety/report/trade/{tid}', reason='PRIVATE provider complaint')
        self.assertIn('Hold requested', self.page('maker', url))
        self.act(tid, 'member', 'ack_hold', 4)
        self.assertIn('Provider acknowledged', self.page('taker', url))
        self.assertNotIn('PRIVATE', self.page('member', f'/p2p/provider/cases/{tid}'))
        self.act(tid, 'taker', 'pay', 5, 409)
        self.act(tid, 'member', 'release', 5, 409)
        self.post('maker', url + '/cancel-before-payment', 409, confirm_no_payment='yes', cancel_token='maker')
        self.post('maker', url + '/feedback', rating='5')
        self.assertIn('PRIVATE provider complaint', self.page('one', '/admin/safety'))
        self.assertIn('Review disputed', self.page('one', '/admin/safety'))
        self.assertIn('hold acknowledged', self.page('one', '/admin/credit'))
        endpoint = f'/admin/p2p-trades/{tid}/resolve'
        self.post('one', endpoint, 400, decision='completed', reason='PRIVATE manual', version='5')
        self.post('one', endpoint, decision='resume', reason='PRIVATE manual', version='5')
        self.act(tid, 'taker', 'pay', 5, 409)
        self.act(tid, 'taker', 'pay', 6)
        # A reviewer can resume a trade before the private report ticket closes.
        self.post('taker', f'/safety/report/trade/{tid}', reason='PRIVATE provider complaint')
        self.assertIn('Hold requested', self.page('maker', url))
        self.post('taker', f'/safety/report/trade/{tid}', 409, reason='PRIVATE provider complaint')
        self.act(tid, 'maker', 'confirm_quote', 8, 409)
        self.assertNotIn('PRIVATE', self.page('taker', url + '/receipt.txt'))
        with self.app.app_context():
            self.assertEqual(P2PTradeFeedback.query.count(), 0)
            self.assertIsNone(db.session.get(Settlement, tid).fee_earned_at)

    def test_funded_suspension_stops_new_and_existing_cases(self):
        key = self.approve()
        tid = self.accept(self.publish(key), key)
        other = self.publish(key, mode='optional')
        self.act(tid, 'member', 'accept_case', 0)
        self.act(tid, 'maker', 'deposit', 1)
        self.act(tid, 'member', 'confirm_deposit', 2)
        self.decide(key, 'suspend')
        self.assertEqual(self.clients['third'].get('/api/channel?version=2').json['p2p']['offers'], [])
        self.assertNotIn(f'id="offer-{other}"', self.page('third', '/p2p'))
        for choice in ['direct', 'escrow']:
            self.post('taker', f'/p2p/offers/{other}/accept', 409, settlement=choice, provider=key)
        self.act(tid, 'taker', 'pay', 4, 409)
        self.post('one', f'/admin/p2p-trades/{tid}/resolve', 409, decision='resume', version='4', reason='blocked')
        self.post('one', f'/admin/p2p-trades/{tid}/resolve', decision='canceled', version='4', reason='PRIVATE resolution')
        with self.app.app_context():
            self.assertIsNone(db.session.get(Settlement, tid).fee_earned_at)
            self.assertEqual(db.session.get(P2PTrade, tid).status, 'canceled')

    def test_expiry_nonresponse_and_decline_no_automatic_release(self):
        key = self.approve()
        tid = self.accept(self.publish(key), key)
        self.act(tid, 'maker', 'deposit', 0, 409)
        self.act(tid, 'member', 'decline', 0)
        self.act(tid, 'member', 'accept_case', 1, 409)
        other = self.accept(self.publish(key), key)
        with self.app.app_context():
            Review.query.one().expires_at = datetime.utcnow() - timedelta(minutes=1)
            db.session.commit()
        self.act(other, 'member', 'accept_case', 0, 409)
        self.assertIn('Review needed', self.page('maker', f'/p2p/trades/{other}'))

    def test_reports_private_listing_suspension_and_appeal(self):
        oid = self.publish()
        self.post('taker', f'/safety/report/offer/{oid}', reason='PRIVATE impersonation')
        self.assertIn('PRIVATE impersonation', self.page('two', '/admin/safety'))
        self.post('one', f'/admin/safety/offers/{oid}', action='suspend', reason='PRIVATE evidence')
        self.assertNotIn('PRIVATE', self.page('maker', f'/p2p/offers/{oid}'))
        self.post('maker', f'/safety/report/offer/{oid}', reason='PRIVATE appeal')
        self.post('two', f'/admin/safety/offers/{oid}', action='restore', reason='PRIVATE reviewed')
        self.post('two', '/admin/safety/reports/1', reason='PRIVATE reviewed')
        self.post('two', '/admin/safety/reports/1', 409, reason='duplicate')
        with self.app.app_context():
            inquiry = ListingInquiry(kind='p2p', listing_id=oid, owner_id='maker', inquirer_id='taker')
            db.session.add(inquiry)
            db.session.commit()
            iid = inquiry.id
            self.assertEqual(len(history('offer', oid)), 2)
        self.post('third', f'/safety/report/inquiry/{iid}', 404, reason='outsider')
        self.post('taker', f'/safety/report/inquiry/{iid}', reason='PRIVATE solicitation')
        self.assertIn('PRIVATE solicitation', self.page('one', '/admin/safety'))
        self.assertNotIn('PRIVATE', self.page('third', '/p2p'))

    def test_dispute_prevents_bond_credit_and_conflicted_resolution(self):
        tid = self.accept(self.publish())
        with self.app.app_context():
            trade = db.session.get(P2PTrade, tid)
            trade.maker_bond_amount = trade.offer.gems_stake = 7
            trade.maker_bond_status = trade.offer.maker_bond_status = 'locked'
            db.session.get(User, 'maker').tier = 'team'
            db.session.commit()
        with self.clients['maker'].session_transaction() as state:
            state['tier'] = 'team'
        with patch('routes.main.wallet_credit_gems') as credit:
            self.act(tid, 'taker', 'mark_disputed', 0, note='PRIVATE complaint')
            self.act(tid, 'maker', 'mark_completed', 1, 409)
            self.post('maker', f'/p2p/trades/{tid}/update', 409, milestone='completed')
            credit.assert_not_called()
        self.assertNotIn('PRIVATE complaint', self.page('maker', '/admin/credit'))
        endpoint = f'/admin/p2p-trades/{tid}/resolve'
        self.post('maker', endpoint, 403, decision='canceled', reason='self', version='1', bond_action='refund_full')
        self.post('one', endpoint, 409, decision='canceled', reason='missing bond', version='1')
        self.post('one', endpoint, decision='canceled', reason='PRIVATE slash', version='1', bond_action='slash_full')
        with self.app.app_context():
            trade = db.session.get(P2PTrade, tid)
            self.assertEqual(trade.maker_bond_status, 'slashed')
            self.assertEqual(trade.offer.maker_bond_status, 'slashed')

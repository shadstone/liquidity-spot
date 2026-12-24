"""Exercise the local-only walkthrough with the actual form values and one browser session."""
import re
import unittest

from app import create_app
from scripts.demo_community_escrow import create_demo, HOST


class WalkthroughTests(unittest.TestCase):
    def test_demo_routes_are_absent_from_the_product(self):
        app = create_app('testing')
        self.assertFalse(app.config.get('COMMUNITY_ESCROW_PILOT'))
        self.assertFalse(any(rule.rule == '/demo' for rule in app.url_map.iter_rules()))

    def test_public_exercise_is_static_and_independent_of_account_and_database(self):
        app = create_app('testing')
        client = app.test_client()
        path = '/p2p/escrow-demo'
        with client.get(path) as res:
            self.assertEqual(res.status_code, 200)
            self.assertIn("connect-src 'none'", res.headers['Content-Security-Policy'])
            self.assertIn("form-action 'none'", res.headers['Content-Security-Policy'])
            self.assertNotIn('Set-Cookie', res.headers)
            body = res.get_data(as_text=True)
            self.assertNotIn('<form', body)
            self.assertNotIn('https:', body)
            self.assertIn('Practice only', body)
        with client.session_transaction() as session:
            session.update(user_id='fictional-user', tier='team')
        with client.get(path + '?provider=untrusted') as res:
            self.assertEqual(res.get_data(as_text=True), body)
            self.assertNotIn('Set-Cookie', res.headers)
        self.assertEqual(client.post(path).status_code, 405)

    def test_offline_walkthrough(self):
        app = create_demo()
        client = app.test_client()
        base = 'http://' + HOST

        def submit(url, **fields):
            response = client.post(url, data=fields, base_url=base, follow_redirects=True)
            self.assertEqual(response.status_code, 200)
            return response.get_data(as_text=True)

        def hidden(body):
            return dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', body))

        def switch(uid):
            page = client.get('/demo', base_url=base)
            self.assertIn("connect-src 'none'", page.headers['Content-Security-Policy'])
            self.assertNotIn(b'cdn.tailwindcss.com', page.data)
            return submit('/demo', role=uid, safety_token=hidden(page.get_data(as_text=True))['safety_token'])

        self.assertEqual(client.get('/demo', base_url='http://example.invalid').status_code, 400)
        self.assertEqual(client.post('/demo', base_url=base, headers={'Origin': 'https://example.invalid'}).status_code, 403)
        body = switch('buyer')
        offer = body.split('action="/p2p/offers/1/accept"')[1].split('</form>')[0]
        data = hidden(offer)
        data['settlement'] = 'escrow'
        body = submit('/p2p/offers/1/accept', **data)
        self.assertIn('Waiting for the approved provider', body)
        for uid, action in [('provider', 'accept_case'), ('seller', 'deposit'), ('provider', 'confirm_deposit'),
                            ('buyer', 'pay'), ('seller', 'confirm_quote'), ('provider', 'release'), ('buyer', 'confirm_hns')]:
            body = switch(uid)
            if uid == 'provider':
                path = '/p2p/provider/cases/1'
                body = client.get(path, base_url=base).get_data(as_text=True)
            else:
                path = '/p2p/trades/1/action'
            form = next(part.split('</form>')[0] for part in body.split('<form')[1:]
                        if f'value="{action}"' in part.split('</form>')[0])
            body = submit(path, **hidden(form))
        self.assertIn('Trade completed', body)
        self.assertIn('Total earned across confirmed simulations · 5 HNS', switch('provider'))
        self.assertIn('Community safety', switch('reviewer-a'))
        self.assertIn('Community safety', switch('reviewer-b'))

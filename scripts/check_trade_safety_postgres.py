"""Rehearse the pilot and concurrent room changes on disposable local PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from check_marketplace_comparison_postgres import PG, ROOT, run


def race(test, winner, loser, pause_at):
    """Pause the first request after its row lock. Wait for the competing SQL."""
    from models import db
    from sqlalchemy import event
    from services.trade_events import emit_trade_event
    locked, resume, waiting = Event(), Event(), Event()
    with test.app.app_context():
        engine = db.engine

    def pause(*args, **kwargs):
        if args[1] == pause_at:
            locked.set()
            assert resume.wait(10)
        return emit_trade_event(*args, **kwargs)

    def observe(conn, cursor, statement, parameters, context, executemany):
        if locked.is_set() and 'FOR NO KEY UPDATE' in statement:
            waiting.set()

    event.listen(engine, 'before_cursor_execute', observe)
    try:
        with patch('routes.main.emit_trade_event', side_effect=pause), ThreadPoolExecutor(2) as pool:
            first = pool.submit(winner)
            try:
                assert locked.wait(5), 'First request never held its lock'
                second = pool.submit(loser)
                assert waiting.wait(5), 'Competing request never tried to acquire a lock'
            finally:
                resume.set()
            first.result(timeout=10)
            second.result(timeout=10)
    finally:
        event.remove(engine, 'before_cursor_execute', observe)


def run_cases(socket):
    from sqlalchemy import URL
    from config import TestingConfig
    TestingConfig.SQLALCHEMY_DATABASE_URI = URL.create('postgresql+psycopg2',
        username=os.environ['USER'], database='postgres',
        query={'host': str(socket), 'port': '55492'}).render_as_string(hide_password=False)
    sys.path.insert(0, str(ROOT / 'tests'))
    from models import db, P2PTrade
    from test_trade_safety import TradeSafetyTests
    from app import create_app
    app = create_app('testing')
    with app.app_context():
        assert not app.config['ALLOW_EXTERNAL_HTTP'] and db.engine.url.query['host'] == str(socket)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TradeSafetyTests)
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful():
        raise RuntimeError('PostgreSQL pilot tests failed')
    test = TradeSafetyTests()
    test.setUp()
    try:
        for scenario in ('dispute', 'duplicate', 'completion'):
            tid = test.accept(test.publish())
            with test.app.app_context():
                trade = db.session.get(P2PTrade, tid)
                trade.flow.stage = trade.milestone = 'released'
                trade.flow.first_sender = 'taker'
                trade.flow.version = 5
                trade.alice_lock_txid, trade.bob_lock_txid = '1' * 64, '2' * 64
                trade.maker_bond_amount = trade.offer.gems_stake = 5
                trade.maker_bond_status = trade.offer.maker_bond_status = 'locked'
                db.session.commit()
            another_tab = test.app.test_client()
            with another_tab.session_transaction() as state:
                state.update(user_id='taker', trade_safety_token='taker')
            test.clients['second-tab'] = another_tab

            def complete():
                test.act(tid, 'taker', 'mark_completed', 5)

            def dispute():
                test.act(tid, 'maker', 'mark_disputed', 5, note='Synthetic hold')

            def stale_completion():
                test.act(tid, 'second-tab', 'mark_completed', 5, 409, safety_token='taker')

            def late_report():
                test.post('maker', f'/safety/report/trade/{tid}', reason='Late private report')

            with patch('routes.main.wallet_credit_gems', return_value=dict(
                    amountCredited=5, userId='maker', success=True, transactionId='test-refund')) as credit:
                if scenario == 'dispute':
                    race(test, dispute, stale_completion, 'p2p.dispute_opened')
                    credit.assert_not_called()
                else:
                    race(test, complete, stale_completion if scenario == 'duplicate' else late_report,
                         'p2p.trade_updated')
                    credit.assert_called_once()
            with test.app.app_context():
                from services.trade_safety import Report
                trade = db.session.get(P2PTrade, tid)
                expected = ('disputed', 'locked') if scenario == 'dispute' else ('completed', 'refunded')
                assert (trade.status, trade.maker_bond_status) == expected
                assert trade.offer.maker_bond_status == expected[1]
                assert Report.query.filter_by(kind='trade', target_id=tid).count() == int(scenario == 'completion')
            print('PASS: concurrent ' + scenario)
    finally:
        test.tearDown()


def main():
    with tempfile.TemporaryDirectory(prefix='liquidity-safety-pg-', dir='/tmp') as directory:
        folder = Path(directory)
        cluster, socket = folder / 'cluster', folder / 'socket'
        socket.mkdir(mode=0o700)
        run(PG / 'initdb', '-D', cluster, '--auth-local=trust', '--auth-host=reject', '--encoding=UTF8', '--locale=C')
        run(PG / 'pg_ctl', '-D', cluster, '-l', folder / 'server.log', '-o',
            f"-k {socket} -p 55492 -c listen_addresses=''", '-w', 'start')
        try:
            run_cases(socket)
        finally:
            run(PG / 'pg_ctl', '-D', cluster, '-m', 'fast', '-w', 'stop')


if __name__ == '__main__':
    main()

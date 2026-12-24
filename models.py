from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from decimal import Decimal
from services.payment_assets import get_payment_asset, quote_total

db = SQLAlchemy()

class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.String(36), primary_key=True)          # UUID str from GFAVIP user_id
    username = db.Column(db.String(80), unique=True)
    email = db.Column(db.String(120), unique=True)
    guest_recovery_digest = db.Column(db.String(64), unique=True)
    tier = db.Column(db.String(20))                           # free / paid / team
    gems_balance = db.Column(db.Integer, default=0)
    completed_swaps = db.Column(db.Integer, default=0)       # reputation counter
    stale_cancellations = db.Column(db.Integer, default=0)
    stale_no_shows = db.Column(db.Integer, default=0)
    disputed_swaps = db.Column(db.Integer, default=0)
    notify_email = db.Column(db.Boolean, default=False)
    notify_telegram = db.Column(db.Boolean, default=False)
    notify_wallet = db.Column(db.Boolean, default=True)
    telegram_handle = db.Column(db.String(80))
    last_sync = db.Column(db.DateTime, default=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id'))
    side = db.Column(db.String(10))                           # 'buy' or 'sell' HNS
    amount_hns = db.Column(db.Numeric(precision=24, scale=8))
    price_btc_per_hns = db.Column(db.Numeric(precision=24, scale=12))
    gems_stake = db.Column(db.Integer, nullable=True)        # optional skin-in-game stake
    status = db.Column(db.String(20), default='open')        # open / matched / canceled
    allow_pretrade_chat = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref='orders')

class Swap(db.Model):
    __tablename__ = 'swaps'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'))
    matcher_id = db.Column(db.String(36), db.ForeignKey('users.id'))
    secret_hash = db.Column(db.String(64))                    # sha256 hex
    role_alice_user_id = db.Column(db.String(36))             # who locks first (HNS if poster sells, etc.)
    timelock_alice_sec = db.Column(db.Integer, default=172800)  # 48h
    timelock_bob_sec = db.Column(db.Integer, default=86400)     # 24h
    status = db.Column(db.String(30), default='initiated')    # pending_secret / initiated / alice_locked / bob_locked / alice_claimed / completed / canceled / refunded / disputed
    gems_escrow = db.Column(db.Integer, default=0)            # staked amount held in limbo
    alice_lock_txid = db.Column(db.String(128))
    bob_lock_txid = db.Column(db.String(128))
    alice_claim_txid = db.Column(db.String(128))
    bob_claim_txid = db.Column(db.String(128))
    alice_refund_txid = db.Column(db.String(128))
    bob_refund_txid = db.Column(db.String(128))
    revealed_secret = db.Column(db.String(128))
    alice_lock_verified_at = db.Column(db.DateTime)
    bob_lock_verified_at = db.Column(db.DateTime)
    alice_claim_verified_at = db.Column(db.DateTime)
    bob_claim_verified_at = db.Column(db.DateTime)
    adapter_error = db.Column(db.Text)
    adapter_token = db.Column(db.String(64))
    hns_claim_public_key = db.Column(db.String(130))
    hns_refund_public_key = db.Column(db.String(130))
    hns_refund_locktime = db.Column(db.Integer)
    hns_lock_address = db.Column(db.String(128))
    hns_lock_script = db.Column(db.Text)
    hns_lock_value = db.Column(db.Integer)
    hns_lock_output_index = db.Column(db.Integer)
    latest_note = db.Column(db.Text)
    admin_review_status = db.Column(db.String(20), default='unreviewed')
    admin_resolution = db.Column(db.String(30))
    admin_notes = db.Column(db.Text)
    last_reminder_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    order = db.relationship('Order', backref='swap')
    matcher = db.relationship('User', foreign_keys=[matcher_id])

class SwapMessage(db.Model):
    __tablename__ = 'swap_messages'
    id = db.Column(db.Integer, primary_key=True)
    swap_id = db.Column(db.Integer, db.ForeignKey('swaps.id'), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    swap = db.relationship('Swap', backref='messages')
    user = db.relationship('User')

class P2POffer(db.Model):
    __tablename__ = 'p2p_offers'
    id = db.Column(db.Integer, primary_key=True)
    creator_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    side = db.Column(db.String(10), nullable=False)            # buy or sell HNS
    amount_hns = db.Column(db.Numeric(precision=24, scale=8), nullable=False)
    price_btc_per_hns = db.Column(db.Numeric(precision=24, scale=12), nullable=False)
    # Legacy BTC field is retained for compatibility; EVM rates use exact text.
    payment_asset_id = db.Column(db.String(32), nullable=True)
    price_quote_per_hns = db.Column(db.String(80), nullable=True)
    amount_hns_exact = db.Column(db.String(80), nullable=True)
    gems_stake = db.Column(db.Integer, default=0)
    payment_method = db.Column(db.String(50), default='Manual Wallet Transfer')
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), default='open')          # funding / open / matched / canceled / bond_required / bond_failed
    allow_pretrade_chat = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    maker_bond_status = db.Column(db.String(20), default='none')  # none / pending / locked / refunded / slashed / failed / not_locked
    maker_bond_locked_at = db.Column(db.DateTime)
    maker_bond_released_at = db.Column(db.DateTime)
    maker_bond_resolution = db.Column(db.String(30))
    maker_bond_error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    escrow_policy = db.Column(db.JSON(none_as_null=True))
    availability_confirmed_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    creator = db.relationship('User', backref='p2p_offers')

    @classmethod
    def available_clause(cls, now=None):
        return db.and_(cls.status == 'open', db.or_(
            cls.expires_at.is_(None), cls.expires_at > (now or datetime.utcnow())))

    @property
    def is_available(self):
        return self.status == 'open' and (self.expires_at is None or self.expires_at > datetime.utcnow())

    @property
    def availability_label(self):
        if self.status == 'open':
            return 'Available' if self.is_available else 'Expired'
        return 'Matched · unavailable' if self.status == 'matched' else self.status.replace('_', ' ').capitalize()

    @property
    def payment_asset(self):
        return get_payment_asset(self.payment_asset_id or 'btc-bitcoin')

    @property
    def settlement_amount_hns(self):
        return Decimal(self.amount_hns_exact) if self.amount_hns_exact is not None else Decimal(self.amount_hns)

    @property
    def quote_asset(self):
        return self.payment_asset['symbol']

    @property
    def quote_network(self):
        return self.payment_asset['network']

    @property
    def quote_price(self):
        return Decimal(self.price_quote_per_hns) if self.price_quote_per_hns is not None else Decimal(self.price_btc_per_hns)

    @property
    def quote_total(self):
        return quote_total(self.settlement_amount_hns, self.quote_price, self.payment_asset['decimals'])

class P2PTrade(db.Model):
    __tablename__ = 'p2p_trades'
    id = db.Column(db.Integer, primary_key=True)
    offer_id = db.Column(db.Integer, db.ForeignKey('p2p_offers.id'), nullable=False)
    creator_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    counterparty_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    terms_snapshot = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(20), default='matched')       # matched / completed / canceled / disputed / no_show
    milestone = db.Column(db.String(30), default='matched')    # matched / payment_sent / payment_received / released / completed
    alice_lock_txid = db.Column(db.String(128))
    bob_lock_txid = db.Column(db.String(128))
    latest_note = db.Column(db.Text)
    admin_review_status = db.Column(db.String(20), default='unreviewed')   # unreviewed / in_review / resolved
    admin_resolution = db.Column(db.String(30))                            # completed / canceled / disputed / no_show / refunded
    admin_notes = db.Column(db.Text)
    last_actor_user_id = db.Column(db.String(36))
    maker_bond_amount = db.Column(db.Integer, default=0)
    maker_bond_status = db.Column(db.String(20), default='none')           # none / locked / refunded / slashed / failed
    maker_bond_locked_at = db.Column(db.DateTime)
    maker_bond_released_at = db.Column(db.DateTime)
    maker_bond_resolution = db.Column(db.String(30))                       # refunded / slashed_full / slashed_partial
    maker_bond_error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    offer = db.relationship('P2POffer', backref='trade')
    creator = db.relationship('User', foreign_keys=[creator_id])
    counterparty = db.relationship('User', foreign_keys=[counterparty_id])

    @property
    def side(self):
        return self.terms_snapshot['side'] if self.terms_snapshot else self.offer.side

    @property
    def amount_hns(self):
        return Decimal(self.terms_snapshot['amount_hns']) if self.terms_snapshot else self.offer.settlement_amount_hns

    @property
    def payment_asset(self):
        return dict(self.terms_snapshot['payment_asset']) if self.terms_snapshot else self.offer.payment_asset

    @property
    def quote_asset(self):
        return self.payment_asset['symbol']

    @property
    def quote_network(self):
        return self.payment_asset['network']

    @property
    def quote_price(self):
        return Decimal(self.terms_snapshot['price']) if self.terms_snapshot else self.offer.quote_price

    @property
    def quote_total(self):
        return Decimal(self.terms_snapshot['total']) if self.terms_snapshot else self.offer.quote_total

    @property
    def payment_method(self):
        return self.terms_snapshot['payment_method'] if self.terms_snapshot else self.offer.payment_method

class P2PTradeMessage(db.Model):
    __tablename__ = 'p2p_trade_messages'
    id = db.Column(db.Integer, primary_key=True)
    trade_id = db.Column(db.Integer, db.ForeignKey('p2p_trades.id'), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    trade = db.relationship('P2PTrade', backref='messages')
    user = db.relationship('User')

class P2PTradeParticipantState(db.Model):
    __tablename__ = 'p2p_trade_participant_states'
    id = db.Column(db.Integer, primary_key=True)
    trade_id = db.Column(db.Integer, db.ForeignKey('p2p_trades.id'), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    last_viewed_at = db.Column(db.DateTime, default=datetime.utcnow)
    trade = db.relationship('P2PTrade', backref='participant_states')
    user = db.relationship('User')

class P2PTradeFeedback(db.Model):
    __tablename__ = 'p2p_trade_feedback'
    __table_args__ = (
        db.UniqueConstraint('trade_id', 'reviewer_id', name='uq_p2p_trade_feedback_reviewer'),
    )
    id = db.Column(db.Integer, primary_key=True)
    trade_id = db.Column(db.Integer, db.ForeignKey('p2p_trades.id'), nullable=False)
    reviewer_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    reviewee_id = db.Column(db.String(36), db.ForeignKey('users.id'), nullable=False)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    trade = db.relationship('P2PTrade', backref='feedback')
    reviewer = db.relationship('User', foreign_keys=[reviewer_id])
    reviewee = db.relationship('User', foreign_keys=[reviewee_id])

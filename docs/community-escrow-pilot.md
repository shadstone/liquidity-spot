# Community escrow and trade safety

This branch contains a **local simulation** for reviewing the proposal with HNS community members. Use fictional names and evidence. Never enter a wallet address, private key, personal information or actual payment instruction. All demo roles share one browser session. Anyone with local access to the demo can change roles.

## Public practice page

Open [the browser exercise](https://liquidity.spot/p2p/escrow-demo) or choose **Try the escrow demo** on the marketplace. This is a fixed, fictional exercise. Anyone can try the three sample rates, finish a trade or try a dispute. All changes disappear on reload. The page has no forms, wallet connection or access to the trading API. The only way to exercise the actual three-party backend is with isolated test accounts below. Live listings remain direct P2P.

## Try it locally

From this checkout, using Python 3.11 and the locked dependencies, run

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt
.venv/bin/python scripts/demo_community_escrow.py
```

Open [the demo](http://127.0.0.1:5087/demo) in one tab. Use **Switch role** after each step. Restart the script to reset the in-memory database. Stop it with Ctrl+C. No account, API key or real wallet is needed. The script binds to IPv4 loopback only. It adds a role switcher and a small offline stylesheet. The production app excludes this server and its /demo role switcher.

### Settle the example trade

The demo seeds a fictional BTC on Bitcoin provider through nomination, provider quote and second approval. The 1,000 HNS listing offers a choice. Its price totals 0.001 BTC. At a 0.5% fee, the HNS seller deposits **1,005 HNS**. The HNS buyer receives **1,000 HNS**. The provider earns **5 HNS** only after the buyer confirms receipt. These numbers are simulated.

| Switch to | Action |
| --- | --- |
| Guest buyer | Review offer #1, choose **Simulate escrow** and accept. Check that the room waits for the provider. |
| Community provider | Open case #1 and accept the assignment. |
| HNS seller | Record the simulated 1,005 HNS deposit to the provider. |
| Community provider | Confirm the deposit in case #1. |
| Guest buyer | Record the simulated BTC payment directly to the seller. |
| HNS seller | Confirm the simulated BTC receipt. |
| Community provider | Record the simulated release of 1,000 HNS to the buyer. |
| Guest buyer | Confirm HNS receipt. Check the completed room and receipt. |
| Community provider | Open **My provider cases**. The confirmed fee total should now be 5 HNS. |

### Try the failure paths

- **Dispute.** Restart, repeat through deposit confirmation and pause as a trader with a fictional private report. Check the requested hold, switch to the provider to acknowledge it, then open Reviewer A. The report text is private. Closing a report leaves the trade paused until a separate independent decision. No deadline triggers release. A room hold cannot freeze funds in an external wallet.
- **Suspension.** Suspend the provider as Reviewer A during the case. An in-progress case stops for review. Stale terms cannot authorize another step. A new approval never silently replaces the original provider.
- **Manual approval.** Restart, then suspend the seeded approval before trying a new nomination. Reviewer A nominates permanent account ID `provider` for community provider on BTC/Bitcoin with a 2,000 HNS cap and a suggested 50 basis points. Enter a fictional reason. Switch to Community provider to quote the rate, then Reviewer B to check and approve that revision. Create a new listing for the new approval. The old offer stays bound to its original terms. To try trader identity review separately, nominate `seller` under trader identity and have the other reviewer decide.
- **Direct.** Restart and choose direct on the same offer. The traders agree on an order, then alternate recording and acknowledging each transfer. Only the recipient can confirm receipt. No provider case or fee is created. Use synthetic transaction references only.

## Pilot decisions and boundaries

- Direct trades remain open to guests. A maker can allow escrow or require it for one listing. A required listing cannot fall back to direct. The maker reviews the terms before publishing and the taker chooses before matching. The provider must be distinct from both traders and only receives access to their assigned case. Agents have no new settlement permissions.
- Trader identity and provider approval are separate. Reviewers need authenticated team accounts. A reviewer nominates a different registered account using its permanent ID and a private evidence reference. The provider quotes a fee. A second reviewer approves the current revision. Approval checks the reviewed account name and runs for up to 90 days from nomination. Suspension permits fresh review. Revocation is permanent in this pilot.
- Proposed defaults allow one asset/network route per provider, 1–500 basis points (0.01–5%) and a whole-number per-case deposit cap of 1–100,000 HNS including fees. Fees round half up to 0.000001 HNS. A zero fee after rounding is rejected. The HNS seller adds the fee on top. This is a ledger of simulated earnings, with no payout integration.
- The provider flow requires testing mode, an explicit Python configuration value `COMMUNITY_ESCROW_PILOT=True`, disabled external HTTP and no GFAVIP wallet API key. The simulation issues no funding addresses, holds no funds and signs no transactions. It cannot use Gems bonds. Never deploy the demo server.
- **Direct-trade safety changes are independent of the simulation flag.** A rollout would change direct rooms, review queues, reporting and bond handling. Existing offers default to direct. Existing clean matched rooms can agree on an order. Older rooms with recorded progress keep their evidence and require review rather than inferring receipt. Ambiguous bond credits stop for reconciliation. Check the wallet ledger before any manual correction.
- The schema adds nullable `p2p_offers.escrow_policy` and tables for reviews, settlements, reports and safety records. No legacy confirmations or expiry values are backfilled.

## Verification

With the environment above, run the following from the repository root. The PostgreSQL scripts require local PostgreSQL server tools and use disposable synthetic clusters. These scripts assume Homebrew PostgreSQL 18 at `/opt/homebrew/opt/postgresql@18/bin`. The safety and comparison scripts also support `PG_BIN`.

```sh
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -q
node --test tests/*.cjs
.venv/bin/python scripts/check_trade_safety_postgres.py
.venv/bin/python scripts/check_marketplace_postgres.py
.venv/bin/python scripts/check_marketplace_comparison_postgres.py
.venv/bin/python scripts/check_agent_maker_postgres.py
.venv/bin/python scripts/check_listing_inquiries_postgres.py
```

The safety suite exercises buy and sell offers, both direct sending orders, stale revisions, authority checks, reports, privacy, suspension after funding, nonresponse, fees and bond failures. The PostgreSQL rehearsal adds concurrent dispute, duplicate action and completion cases. The walkthrough tests submit rendered HTML form values using Flask's test client. Browser layout and accessibility still need a visual review.

## Before considering real funds

Obtain separate approval for any release and for each provider. Agree on route, exposure caps across cases, fee payer, dispute and refund rules, evidence retention, response times, appeals and unavailable-provider recovery. Review account security and independent identity checks, custody and applicable legal obligations, authenticated funding instructions, proof of settlement and reconciliation. Rehearse recovery and review the direct-trade rollout separately. The people operating the service must decide who qualifies and how to handle a compromised or dishonest provider. A badge cannot guarantee payment.

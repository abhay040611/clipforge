"""Schema guarantees that later phases rely on. Each test proves a constraint is enforced BY THE DATABASE."""
import uuid

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.models import Base
from tests.conftest import alembic_cfg


def ins(conn, sql, **kw):
    return conn.execute(text(sql), kw)


def user(conn, email=None):
    return ins(conn, "INSERT INTO users (email) VALUES (:e) RETURNING id",
               e=email or f"{uuid.uuid4().hex}@example.test").scalar_one()


def nested_fails(conn, exc, sql, **kw):
    sp = conn.begin_nested()
    with pytest.raises(exc):
        ins(conn, sql, **kw)
    sp.rollback()


def test_all_model_tables_exist(migrated):
    eng = create_engine(migrated)
    tables = set(inspect(eng).get_table_names())
    eng.dispose()
    assert set(Base.metadata.tables) <= tables


def test_migration_matches_models(migrated):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    eng = create_engine(migrated)
    with eng.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
    eng.dispose()
    assert diff == [], f"models and migration disagree: {diff}"


def test_email_unique_case_insensitive(conn):
    user(conn, "Creator@Example.test")
    nested_fails(conn, IntegrityError, "INSERT INTO users (email) VALUES ('creator@example.TEST')")


def test_role_check(conn):
    nested_fails(conn, IntegrityError, "INSERT INTO users (email, role) VALUES ('x@example.test', 'superuser')")


def test_webhook_event_idempotency(conn):
    sql = ("INSERT INTO payment_events (provider, provider_event_id, event_type, signature_ok, payload) "
           "VALUES ('razorpay', 'evt_1', 'payment.captured', true, '{}')")
    ins(conn, sql)
    nested_fails(conn, IntegrityError, sql)
    # same id from the other provider is a different event
    ins(conn, sql.replace("'razorpay'", "'stripe'"))


def test_payment_provider_id_unique(conn):
    u = user(conn)
    sql = ("INSERT INTO payments (user_id, provider, provider_payment_id, amount_minor, currency, status) "
           "VALUES (:u, 'razorpay', 'pay_1', 49900, 'INR', 'captured')")
    ins(conn, sql, u=u)
    nested_fails(conn, IntegrityError, sql, u=u)


def test_credit_balance_cannot_go_below_holds(conn):
    u = user(conn)
    ins(conn, "INSERT INTO credit_accounts (user_id, balance, held) VALUES (:u, 100, 0)", u=u)
    ins(conn, "UPDATE credit_accounts SET held = 100 WHERE user_id = :u", u=u)
    nested_fails(conn, IntegrityError, "UPDATE credit_accounts SET held = 101 WHERE user_id = :u", u=u)
    nested_fails(conn, IntegrityError, "UPDATE credit_accounts SET balance = 99 WHERE user_id = :u", u=u)


def test_ledger_and_audit_are_append_only(conn):
    u = user(conn)
    lid = ins(conn, "INSERT INTO credit_ledger (user_id, kind, delta, balance_after, held_after) "
                    "VALUES (:u, 'grant', 100, 100, 0) RETURNING id", u=u).scalar_one()
    nested_fails(conn, DBAPIError, "UPDATE credit_ledger SET delta = 1000 WHERE id = :i", i=lid)
    nested_fails(conn, DBAPIError, "DELETE FROM credit_ledger WHERE id = :i", i=lid)
    aid = ins(conn, "INSERT INTO audit_logs (action) VALUES ('login') RETURNING id").scalar_one()
    nested_fails(conn, DBAPIError, "UPDATE audit_logs SET action = 'x' WHERE id = :i", i=aid)
    nested_fails(conn, DBAPIError, "DELETE FROM audit_logs WHERE id = :i", i=aid)


def test_ledger_idempotency_key(conn):
    u = user(conn)
    sql = ("INSERT INTO credit_ledger (user_id, kind, delta, balance_after, held_after, idempotency_key) "
           "VALUES (:u, 'grant', 100, 100, 0, 'payment:pay_1')")
    ins(conn, sql, u=u)
    nested_fails(conn, IntegrityError, sql, u=u)


def test_one_live_subscription_per_user(conn):
    u = user(conn)
    plan = ins(conn, "INSERT INTO plans (code, name, monthly_credits, limits) "
                     "VALUES ('pro_t', 'Pro', 600, '{}') RETURNING id").scalar_one()
    sql = ("INSERT INTO subscriptions (user_id, plan_id, provider, provider_subscription_id, status) "
           "VALUES (:u, :p, 'razorpay', :s, :st)")
    ins(conn, sql, u=u, p=plan, s="sub_1", st="active")
    nested_fails(conn, IntegrityError, sql, u=u, p=plan, s="sub_2", st="active")
    ins(conn, sql, u=u, p=plan, s="sub_0", st="cancelled")  # history is fine


def test_job_progress_and_status_checks(conn):
    u = user(conn)
    nested_fails(conn, IntegrityError, "INSERT INTO jobs (user_id, kind, progress) VALUES (:u, 'analyze', 1.5)", u=u)
    nested_fails(conn, IntegrityError, "INSERT INTO jobs (user_id, kind, status) VALUES (:u, 'analyze', 'done')", u=u)
    ins(conn, "INSERT INTO jobs (user_id, kind, idempotency_key) VALUES (:u, 'analyze', 'k1')", u=u)
    nested_fails(conn, IntegrityError,
                 "INSERT INTO jobs (user_id, kind, idempotency_key) VALUES (:u, 'analyze', 'k1')", u=u)


def test_user_delete_cascades_content_but_not_billing(conn):
    u = user(conn)
    ins(conn, "INSERT INTO projects (owner_id, name) VALUES (:u, 'p')", u=u)
    ins(conn, "DELETE FROM users WHERE id = :u", u=u)
    assert ins(conn, "SELECT count(*) FROM projects WHERE owner_id = :u", u=u).scalar_one() == 0
    u2 = user(conn)
    ins(conn, "INSERT INTO payments (user_id, provider, provider_payment_id, amount_minor, currency, status) "
              "VALUES (:u, 'stripe', 'pi_9', 900, 'USD', 'captured')", u=u2)
    nested_fails(conn, IntegrityError, "DELETE FROM users WHERE id = :u", u=u2)  # billing records must be kept


def test_downgrade_then_upgrade(db_url, migrated):
    cfg = alembic_cfg(db_url)
    command.downgrade(cfg, "base")
    eng = create_engine(db_url)
    assert set(inspect(eng).get_table_names()) <= {"alembic_version"}
    eng.dispose()
    command.upgrade(cfg, "head")


def test_ledger_links_can_be_cleared_but_not_rewritten(conn):
    u = user(conn)
    j1 = ins(conn, "INSERT INTO jobs (user_id, kind) VALUES (:u, 'analyze') RETURNING id", u=u).scalar_one()
    j2 = ins(conn, "INSERT INTO jobs (user_id, kind) VALUES (:u, 'analyze') RETURNING id", u=u).scalar_one()
    lid = ins(conn, "INSERT INTO credit_ledger (user_id, kind, delta, balance_after, held_after, job_id) "
                    "VALUES (:u, 'hold', -5, 100, 5, :j) RETURNING id", u=u, j=j1).scalar_one()
    nested_fails(conn, DBAPIError, "UPDATE credit_ledger SET job_id = :j WHERE id = :i", j=j2, i=lid)
    ins(conn, "DELETE FROM jobs WHERE id = :j", j=j1)  # ON DELETE SET NULL is allowed through
    row = ins(conn, "SELECT job_id, delta FROM credit_ledger WHERE id = :i", i=lid).one()
    assert row.job_id is None and row.delta == -5


def test_user_with_credit_history_cannot_be_hard_deleted(conn):
    u = user(conn)
    ins(conn, "INSERT INTO credit_ledger (user_id, kind, delta, balance_after, held_after) "
              "VALUES (:u, 'grant', 10, 10, 0)", u=u)
    nested_fails(conn, IntegrityError, "DELETE FROM users WHERE id = :u", u=u)

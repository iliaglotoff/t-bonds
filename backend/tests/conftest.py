from decimal import Decimal

import pytest

from bond_agent import order_book


@pytest.fixture(autouse=True)
def open_order_books(monkeypatch):
    """По умолчанию в тестах каждую облигацию продают по цене подборки и в любом количестве.

    Тесты про сам стакан подменяют buyable своим ответом.
    """

    async def buyable(settings, instrument_id, last_price_pct):
        return order_book.Offer(Decimal(str(last_price_pct)), 10**6)

    monkeypatch.setattr(order_book, "buyable", buyable)


@pytest.fixture(autouse=True)
def _fresh_rating_memo():
    """Память рейтингов общая на процесс: у тестов свои рынки с теми же названиями компаний."""
    from bond_agent import portfolio_builder
    portfolio_builder._rating_memo.clear()
    yield
    portfolio_builder._rating_memo.clear()


@pytest.fixture(autouse=True)
def fresh_account_reads():
    # Separate synthetic brokers often reuse the same credentials and account IDs.
    from bond_agent import account_reads, portfolio_view
    account_reads.snapshots.clear()
    account_reads.previews.clear()
    account_reads._observations.clear()
    portfolio_view._day_archive.clear()

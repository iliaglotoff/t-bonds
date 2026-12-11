"""Stable v1 wire DTOs, deliberately independent of domain/storage/provider models.

Do not reuse mutable domain models here. Preserve extra fields and omitted optional
fields when serializing: older clients ignore extensions; profile blobs are opaque.
"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator


class WireModel(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True, allow_inf_nan=False)


class Health(WireModel):
    ok: bool
    sandbox: bool
    model: str
    mcp_url: str
    trading: str | None = None
    production_trading: bool | None = None
    max_trade_amount_rub: float | None = None


class User(WireModel):
    id: str
    username: str


class Me(WireModel):
    user: User


class Session(Me):
    token: str


class OK(WireModel):
    ok: bool


class Revision(WireModel):
    revision: int


class ProfileState(Revision):
    state: dict[str, Any] | None
    updated_at: float


class Account(WireModel):
    id: str
    name: str
    balance: float


class Accounts(WireModel):
    selected: str | None
    accounts: list[Account]
    max_pay_in: int


class SelectedAccount(WireModel):
    selected: str


class NewAccount(SelectedAccount):
    id: str


class PayIn(WireModel):
    balance: float


class MonitoringInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class MonitoringCategories(MonitoringInput):
    orders: bool = True
    portfolio_risk: bool = True
    ratings: bool = True
    issuer_news: bool = True
    payments: bool = True
    free_cash: bool = False
    data_availability: bool = True


class MonitoringSchedule(MonitoringInput):
    portfolio_minutes: Literal[5, 15, 30, 60] = 15
    orders_minutes: Literal[1, 2, 5] = 2
    news_minutes: Literal[30, 60, 180, 360] = 60
    timezone: str = Field(default="Europe/Moscow", min_length=1, max_length=64)
    digest_enabled: bool = False
    digest_time: str = Field(default="09:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    quiet_hours_enabled: bool = True
    quiet_start: str = Field(default="22:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str = Field(default="08:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Укажите существующий часовой пояс IANA")
        return value

    @model_validator(mode="after")
    def quiet_window(self):
        if self.quiet_hours_enabled and self.quiet_start == self.quiet_end:
            raise ValueError("Начало и конец тихих часов должны отличаться")
        return self


class MonitoringThresholds(MonitoringInput):
    issuer_share_pct: int = Field(default=10, ge=1, le=100)
    price_change_pct: int = Field(default=3, ge=1, le=50)
    free_cash_rub: int = Field(default=10000, ge=0, le=100000000)
    stale_after_minutes: int = Field(default=60, ge=15, le=1440)
    reminder_days: int = Field(default=7, ge=1, le=90)
    cooldown_minutes: int = Field(default=60, ge=15, le=1440)


class MonitoringPermissions(MonitoringInput):
    analyze: bool = False
    prepare_proposals: bool = False
    daily_ai_budget_rub: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def proposals_require_analysis(self):
        if self.prepare_proposals and not self.analyze:
            raise ValueError("Подготовка предложений требует разрешения на анализ")
        return self


class MonitoringSettings(MonitoringInput):
    enabled: bool = False
    categories: MonitoringCategories = Field(default_factory=MonitoringCategories)
    schedule: MonitoringSchedule = Field(default_factory=MonitoringSchedule)
    thresholds: MonitoringThresholds = Field(default_factory=MonitoringThresholds)
    permissions: MonitoringPermissions = Field(default_factory=MonitoringPermissions)
    push_enabled: bool = False
    hide_sensitive: bool = True


class MonitoringSettingsUpdate(MonitoringInput):
    revision: int = Field(ge=0)
    settings: MonitoringSettings
    start_monitoring: bool | None = None


class MonitoringSettingsResponse(WireModel):
    account_id: str
    environment: Literal["sandbox", "production"]
    revision: int
    updated_at: float
    settings: MonitoringSettings
    # Configuration is intentionally not consent to run future code automatically.
    activation_status: str = "draft"
    background_active: bool = False
    push_available: bool = False
    background_available: bool = False
    confirmation_required: Literal[True] = True
    autonomous_trading: Literal[False] = False
    note: str


class PushDeviceInput(MonitoringInput):
    installation_id: str = Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
    token: str = Field(min_length=16, max_length=512, pattern=r"^(?:[a-f0-9]{2})+$")
    environment: Literal["development", "production"]


class TestAlertInput(MonitoringInput):
    installation_id: str = Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")


class TestAlertScheduled(WireModel):
    event_id: str
    deliver_after: float


class Position(WireModel):
    instrument_uid: str | None = None
    figi: str | None = None
    ticker: str | None = None
    name: str | None = None
    instrument_type: str | None = None
    quantity: float
    current_price: float
    average_price: float
    expected_yield: float
    nkd: float = 0


class Portfolio(WireModel):
    account_id: str
    total: float
    bonds: float
    currencies: float
    expected_yield: float
    positions: list[Position]


class Point(WireModel):
    t: str
    value: float
    actual: float | None = None


class OverviewPosition(WireModel):
    uid: str | None = None
    figi: str | None = None
    ticker: str | None = None
    class_code: str | None = None
    name: str | None = None
    isin: str | None = None
    logo: str | None = None
    logo_color: str | None = None
    maturity: str | None = None
    quantity: float
    price: float
    nkd: float
    average_price: float
    value: float
    pnl: float
    pnl_pct: float
    nominal: float
    instrument_type: str | None = None
    issuer: str | None = None
    rating: str | None = None
    sector: str | None = None


class IssuerShare(WireModel):
    name: str
    value: float
    share_pct: float
    over_limit: bool


class TaxYearCoupons(WireModel):
    year: int
    coupons_rub: float


class TaxBracket(WireModel):
    from_rub: float
    to_rub: float | None = None
    rate_pct: float


class TaxPosition(WireModel):
    name: str
    instrument_id: str | None = None
    logo: str | None = None
    logo_color: str | None = None
    quantity: int
    gain_rub: float
    gain_tax_rub: float
    coupons_rub: float | None = None
    coupon_tax_rub: float | None = None
    coupons_by_year: list[TaxYearCoupons] | None = None


class TaxOperation(WireModel):
    date: str
    title: str
    amount_rub: float


class TaxSummary(WireModel):
    year: int
    withheld_rub: float
    coupon_tax_paid_rub: float
    coupons_received_rub: float
    forecast_coupons_rub: float | None = None
    forecast_tax_rub: float | None = None
    unrealized_gain_rub: float
    unrealized_tax_rub: float
    rate_pct: float
    high_rate_pct: float
    threshold_rub: float
    positions: list[TaxPosition]
    operations: list[TaxOperation]
    forecast_years: list[TaxYearCoupons] | None = None
    progressive_from_year: int | None = None
    scale: list[TaxBracket] | None = None
    agent_rate_pct: float | None = None
    law_note: str | None = None
    realized_gain_rub: float | None = None
    sale_tax_paid_rub: float | None = None


class PortfolioYield(WireModel):
    yield_pct: float | None = None
    after_tax_pct: float | None = None
    covered_pct: float


class Overview(WireModel):
    account_id: str
    period: str
    total: float
    cash: float
    free_cash: float | None = None
    bonds_value: float
    invested: float
    pnl: float
    pnl_pct: float
    change_period: float
    series: list[Point]
    positions: list[OverviewPosition]
    issuers: list[IssuerShare] | None = None
    issuer_limit_pct: float | None = None
    other_assets: list[OverviewPosition] | None = None


class DeclarationData(WireModel):
    horizon_months: int
    amount_rub: float
    max_drawdown_pct: float
    min_rating: str
    excluded_sectors: list[str]
    max_issuer_share_pct: float
    min_issues: int
    liquidity_limit_pct_of_daily_turnover: float
    coupon_policy: str
    switch_threshold_rub: float
    qualified_investor: bool
    confirmed: bool
    assumptions: list[str]
    updated_at: str


class Declaration(WireModel):
    declaration: DeclarationData | None


class DeclarationInput(BaseModel):
    # Preserve v1 defaults/coercion and payout alias independently of the domain.
    model_config = ConfigDict(extra="allow")
    horizon_months: int = Field(default=36, ge=1, le=360)
    amount_rub: float = Field(default=1_000_000, gt=0, le=1_000_000_000)
    max_drawdown_pct: float = Field(default=5, ge=0, le=100)
    min_rating: str = Field(default="A-", min_length=1, max_length=16)
    excluded_sectors: list[str] = Field(default_factory=list, max_length=50)
    max_issuer_share_pct: float = Field(default=10, gt=0, le=100)
    min_issues: int = Field(default=10, ge=1, le=1000)
    liquidity_limit_pct_of_daily_turnover: float = Field(default=10, gt=0, le=100)
    coupon_policy: Literal["reinvest", "cash", "payout"] = "reinvest"
    switch_threshold_rub: float = Field(default=1000, ge=0)
    qualified_investor: bool = False
    assumptions: list[str] = Field(default_factory=list, max_length=50)



class ModelOption(WireModel):
    id: str
    paid: bool


class ModelInfo(WireModel):
    selected: str
    options: list[ModelOption]
    fallback: list[str]


class ContextMessage(WireModel):
    role: str
    content: str


class Event(WireModel):
    id: str | None = None
    label: str | None = None
    status: str | None = None
    detail: str | None = None
    tool: str | None = None
    preview: str | None = None
    url: str | None = None


class Brand(WireModel):
    logo: str | None = None
    color: str | None = None


class Table(WireModel):
    title: str
    columns: list[str]
    rows: list[list[str | float | bool | None]]
    brands: list[Brand | None] | None = None
    instrument_ids: list[str | None] | None = None
    notes: str | None = None
    id: str | None = None
    csv: str | None = None
    markdown: str | None = None
    csv_name: str | None = None
    markdown_name: str | None = None


class Order(WireModel):
    request_id: str
    account_id: str
    instrument_id: str
    instrument_name: str
    quantity: int
    rationale: str
    status: str
    confirmation_code: str
    direction: str | None = None
    price: str | None = None  # Decimal is a JSON string, never a float.
    order_type: str | None = None
    price_type: str | None = None
    result: Any = None


class OrderWrap(WireModel):
    order: Order | None
    error: str | None = None


class BasketLeg(WireModel):
    logo: str | None = None
    logo_color: str | None = None
    instrument_id: str | None = None
    name: str | None = None
    isin: str | None = None
    rating: str | None = None
    maturity: str | None = None
    yield_pct: float | None = None
    price_pct: float | None = None
    limit_price_pct: float | None = None
    quantity: float | None = None
    amount_rub: float | None = None
    status: str | None = None
    message: str | None = None


class Basket(WireModel):
    request_id: str
    order_type: str | None = None
    status: str | None = None
    title: str | None = None
    budget_rub: float | None = None
    total_rub: float | None = None
    cash_left_rub: float | None = None
    avg_yield_pct: float | None = None
    legs: list[BasketLeg] | None = None
    warnings: list[str] | None = None
    top_up_rub: float | None = None
    price_policy: str | None = None
    # Контур, в котором собрана корзина: "sandbox" или "production". Чат общий для обоих режимов.
    environment: str | None = None


class BasketWrap(WireModel):
    basket: Basket | None


class InstructionCard(WireModel):
    kind: str
    text: str
    title: str
    value: str
    effect: str
    raw: str | None = None
    due_date: str | None = None
    amount_rub: float | None = None
    now: str | None = None


class ChatReply(WireModel):
    reply: str
    events: list[Event]
    table: Table | None = None
    order: Order | None = None
    failed: bool | None = None
    context: list[ContextMessage] | None = None
    suggestion: str | None = None
    basket: Basket | None = None
    instruction: InstructionCard | None = None
    rebalance: "RebalancePlan | None" = None


class ChatAttachment(WireModel):
    document_id: str
    filename: str
    mime_type: str
    size_bytes: int
    pages: int
    rows: int


class ChatAttachmentContent(WireModel):
    filename: str
    mime_type: str
    content_base64: str


class SavedMessage(WireModel):
    id: str
    me: bool
    text: str
    created_at: float  # Unix seconds, not ISO-8601 or milliseconds.
    attachment: ChatAttachment | None = None
    order_id: str | None = None
    events: list[Event] | None = None
    table: Table | None = None
    basket: Basket | None = None
    instruction: InstructionCard | None = None
    rebalance: "RebalancePlan | None" = None


class ChatHistory(Revision):
    messages: list[SavedMessage]
    context: list[ContextMessage]


class Suggestion(WireModel):
    suggestion: str


class StreamStatus(WireModel):
    type: Literal["status"]
    text: str


class StreamText(WireModel):
    type: Literal["text"]
    text: str  # Complete snapshot replacing the previous text, NOT a delta.


class StreamReply(ChatReply):
    events: list[Event] = Field(max_length=0)


class StreamDone(WireModel):
    type: Literal["done"]
    result: StreamReply


class StreamError(WireModel):
    type: Literal["error"]
    text: str


StreamEvent = StreamStatus | StreamText | StreamDone | StreamError
stream_event = TypeAdapter(StreamEvent)


class Estimate(WireModel):
    estimate: Any


class ProviderState(WireModel):
    state: Any


class ActiveOrder(WireModel):
    id: str
    instrument: str
    mode: str
    status: str
    lots: str
    executed: str
    price: str
    direction: str | None = None
    currency: str | None = None
    logo: str | None = None
    logo_color: str | None = None
    # Количество в штуках (лоты × размер лота) — для строки «10 шт по 32 ₽».
    quantity: int | None = None
    # "stop" — отложенная заявка (стоп-лимит, стоп-маркет, тейк-профит); None — обычная биржевая.
    kind: str | None = None
    # Цена, которую ждёт отложенная заявка, за одну бумагу в рублях.
    stop_price: str | None = None
    # Накопленный купон на весь объём заявки: карточка показывает сумму вместе с ним.
    accrued_rub: float | None = None
    # ISIN облигации или тикер другой бумаги — подпись в шторке заявки.
    code: str | None = None
    # «ТИКЕР_КЛАСС» облигации: по нему открывается её карточка.
    instrument_id: str | None = None


class OrderChangeForm(WireModel):
    order_id: str
    instrument: str
    direction: str | None = None
    # Сколько лотов ещё не исполнено: их и меняем.
    lots: int
    lot_size: int
    # Цена за бумагу в единицах ввода: проценты номинала у облигации, рубли у остальных бумаг.
    price: str
    price_type: Literal["PRICE_TYPE_POINT", "PRICE_TYPE_CURRENCY"]
    price_unit: str
    price_step: str | None = None
    nominal_rub: float | None = None
    logo: str | None = None
    logo_color: str | None = None
    # Последняя цена рынка в тех же единицах, что и price.
    last_price: str | None = None
    # Свободные деньги для покупки без учёта этой заявки; у продажи — сколько лотов можно продать.
    buy_money_rub: float | None = None
    sell_max_lots: int | None = None


class ActiveOrders(WireModel):
    orders: list[ActiveOrder]


class HistoryOrder(WireModel):
    direction: str | None = None
    logo: str | None = None
    logo_color: str | None = None
    request_id: str
    time: str
    instrument_name: str
    instrument_id: str
    mode: str
    quantity: int
    price: str | None
    status: str
    exchange_id: str
    result: Any = None


class DealTrade(WireModel):
    time: str | None = None
    quantity: int
    price: float


class Deal(WireModel):
    id: str
    time: str | None = None
    kind: str | None = None
    name: str | None = None
    logo: str | None = None
    logo_color: str | None = None
    # money_in, money_out, fee, tax — строка без бумаги со своим значком; None — логотип бумаги.
    icon: str | None = None
    quantity: int | None = None
    amount: float | None = None
    # trade, fee, tax, varmargin, income, money_in, money_out, other — раздел для фильтров экрана «Операции».
    category: str | None = None
    # bond, share, etf, currency… — вид бумаги для заголовка «Покупка 1 облигации …».
    instrument_type: str | None = None
    lots: int | None = None
    # Результат продажи без комиссий: рубли со знаком и процент от расхода на проданное (без знака).
    result_rub: float | None = None
    result_pct: float | None = None
    # Окно операции: цена за бумагу, накопленный купон в сумме, комиссия сделки и сделки на бирже.
    price: float | None = None
    accrued_rub: float | None = None
    fee_rub: float | None = None
    trades: list[DealTrade] | None = None


class OrderHistory(WireModel):
    orders: list[HistoryOrder]
    deals: list[Deal] | None = None


class Reminder(WireModel):
    id: str
    date: str | None = None
    days_left: float | None = None
    kind: str | None = None
    instrument_id: str | None = None
    name: str | None = None
    quantity: float | None = None
    title: str | None = None
    text: str | None = None
    action: str | None = None


class Reminders(WireModel):
    reminders: list[Reminder]


class KnowledgeStats(WireModel):
    documents: int
    chunks: int
    backend: str


class Knowledge(WireModel):
    stats: KnowledgeStats
    documents: list[Any]


class SearchHit(WireModel):
    title: str
    score: float
    excerpt: str
    url: str


class SearchResults(WireModel):
    results: list[SearchHit]


class Chunk(WireModel):
    id: str
    title: str
    agency: str
    excerpt: str
    url: str


class Chunks(WireModel):
    chunks: list[Chunk]


class Ingest(WireModel):
    document_id: str
    chunks: int
    pages: int | None = None
    rows: int | None = None
    columns: int | None = None


class Tool(WireModel):
    name: str
    description: str
    allowed: bool
    reason: str


class Diagnostics(WireModel):
    allowed: int
    blocked: int
    tools: list[Tool]


class TradingModeOption(WireModel):
    id: str
    label: str
    enabled: bool
    reason: str


class TradingMode(WireModel):
    selected: str
    options: list[TradingModeOption]
    production_trading: bool
    max_trade_amount_rub: float
    confirmation_required: bool


class AgentInstrument(WireModel):
    name: str
    logo: str | None = None
    logo_color: str | None = None


class AgentAction(WireModel):
    side: str
    name: str
    instrument_id: str
    quantity: float
    amount_rub: float
    logo: str | None = None
    logo_color: str | None = None
    status: str
    message: str | None = None


class AgentFact(WireModel):
    """Факт события строкой «что — сколько»: значения уже готовы к показу."""

    label: str
    value: str


class AgentEvent(WireModel):
    id: str
    created_at: str
    kind: str
    title: str
    text: str
    status: str
    instruments: list[AgentInstrument]
    actions: list[AgentAction]
    total_sell_rub: float
    total_buy_rub: float
    # Добавлено позже: старые события и старые клиенты обходятся без этих полей.
    facts: list[AgentFact] = []
    source_title: str | None = None
    source_url: str | None = None


class AgentFeed(WireModel):
    events: list[AgentEvent]
    checked_at: str | None
    new_count: int


class AgentEventWrap(WireModel):
    event: AgentEvent


class NewsArchiveIssuer(WireModel):
    """Эмитент из списка наблюдения радара и код его выпуска: по коду приложение находит бумагу на счёте."""

    name: str
    isin: str


class NewsArchiveItem(WireModel):
    id: str
    title: str
    source: str
    url: str | None
    published_at: str
    issuers: list[NewsArchiveIssuer]
    facts: list[AgentFact]


class NewsArchive(WireModel):
    """Архив раздела «Мониторинг»: публикации, которые радар связал с эмитентами. Только публичные данные."""

    items: list[NewsArchiveItem]
    checked_at: str | None
    # Сколько публикаций радар разобрал за период; в списке те, где найден эмитент.
    processed: int
    days: int


class RebalancePlan(WireModel):
    account_id: str
    event: AgentEvent


class NewsReaction(WireModel):
    from_date: str
    to_date: str
    price_change_pct: float
    benchmark_change_pct: float
    excess_change_pp: float


class NewsMarket(WireModel):
    benchmark: str
    correlation: float | None
    observations: int
    from_date: str | None
    to_date: str | None
    reaction: NewsReaction | None
    note: str


class NewsBond(WireModel):
    name: str
    ticker: str
    relation: str
    market: NewsMarket


class BondNewsArticle(WireModel):
    id: str
    title: str
    summary: str
    url: str
    source: str
    published_at: str
    topic: str
    importance_reason: str | None = None
    bonds: list[NewsBond]


class NewsSource(WireModel):
    source: str
    available: bool
    fetched_at: str | None
    error: str | None


class NewsInstrument(WireModel):
    ticker: str
    name: str


class BondNewsFeed(WireModel):
    articles: list[BondNewsArticle]
    sources: list[NewsSource]
    portfolio_note: str
    checked_at: str
    methodology: str
    instruments: list[NewsInstrument] = Field(default_factory=list)


class NewsChartPoint(WireModel):
    date: str
    price: float
    benchmark: float
    price_change_pct: float
    benchmark_change_pct: float


class NewsChartEvent(WireModel):
    id: str
    title: str
    summary: str
    url: str
    source: str
    published_at: str
    topic: str
    importance_reason: str | None = None
    date: str
    relation: str
    reaction: NewsReaction | None


class BondNewsChart(WireModel):
    ticker: str
    name: str
    points: list[NewsChartPoint]
    events: list[NewsChartEvent]
    market: NewsMarket
    sources: list[NewsSource]
    checked_at: str
    note: str
    methodology: str


class Error(WireModel):
    detail: str | list[dict[str, Any]]


class PortfolioConstructor(WireModel):
    """Диапазоны бегунков конструктора на экране сборки портфеля."""

    horizon_months: int
    term_months: int
    yield_min_pct: float | None = None
    yield_max_pct: float | None = None
    yield_profile_pct: float | None = None
    note: str | None = None
    # Что ограничивает максимум доходности: строки «что — сколько» с готовыми значениями и совет одной фразой.
    limits: list["AgentFact"] | None = None
    limits_hint: str | None = None


class Build(WireModel):
    reply: str
    cash: float | None = None
    market_closed: bool | None = None
    basket: Basket | None = None


class Readiness(WireModel):
    market_open: bool
    now_msk: str
    window_msk: str
    next_window_msk: str
    ready: bool
    checks: dict[str, bool]
    trading: str
    max_trade_amount_rub: float
    note: str


class OrderInstrument(WireModel):
    id: str
    name: str
    isin: str


class OrderInstruments(WireModel):
    instruments: list[OrderInstrument]


class CatalogBond(WireModel):
    instrument_id: str
    name: str
    issuer: str
    logo: str | None = None
    logo_color: str | None = None
    yield_pct: float
    price_pct: float
    price_rub: float
    maturity: str | None = None
    rating: str | None = None
    gov: bool


class BondCatalog(WireModel):
    picks: list[CatalogBond]
    bonds: list[CatalogBond]


class BondCoupon(WireModel):
    date: str
    amount_rub: float | None = None


class BondChartPoint(WireModel):
    t: str
    price_pct: float


class BondChart(WireModel):
    instrument_id: str
    period: str
    points: list[BondChartPoint]
    change_pct: float | None = None


class BookLevel(WireModel):
    price_pct: float
    quantity: int


class BondOrderBook(WireModel):
    instrument_id: str
    bids: list[BookLevel]
    asks: list[BookLevel]


class BondCard(WireModel):
    instrument_id: str
    name: str
    ticker: str
    isin: str
    issuer: str
    logo: str | None = None
    logo_color: str | None = None
    nominal_rub: float
    lot: int
    price_pct: float | None = None
    price_rub: float | None = None
    nkd_rub: float | None = None
    yield_pct: float | None = None
    coupon_rate_pct: float | None = None
    coupons_per_year: int | None = None
    next_coupon_date: str | None = None
    next_coupon_rub: float | None = None
    floating: bool
    amortization: bool
    maturity: str | None = None
    offer_date: str | None = None
    offer_kind: str | None = None
    qualified_only: bool
    trading: bool
    rating: str | None = None
    rating_agency: str | None = None
    rating_date: str | None = None
    held_quantity: int | None = None
    held_value_rub: float | None = None
    held_pnl_rub: float | None = None
    held_pnl_pct: float | None = None
    coupons: list[BondCoupon] | None = None


class OrderForm(WireModel):
    account_id: str
    environment: Literal["sandbox", "production"]
    instrument: OrderInstrument
    lot_size: int
    nominal_rub: float | None
    accrued_rub: float | None
    price_step: str | None
    suggested_price: str | None
    available_lots: int | None
    quoted_at: str | None
    note: str

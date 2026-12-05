from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

EventType = Literal['contract_signed', 'business_expansion', 'tax_debt', 'court_claim',
                    'foreign_trade', 'company_registered', 'support_program', 'hiring_growth',
                    'tender_awarded', 'contract_cancelled', 'sales_channel', 'capital_change',
                    'enforcement', 'insolvency', 'funding_raised', 'grant_awarded', 'business_closure',
                    'other_business_event', 'industry_change']


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class TextFact(StrictModel):
    value: str = Field(min_length=1, max_length=500)
    quote: str = Field(min_length=1, max_length=1200)


class NumberFact(StrictModel):
    value: Decimal = Field(ge=0)
    quote: str = Field(min_length=1, max_length=1200)


class DateFact(StrictModel):
    value: date
    quote: str = Field(min_length=1, max_length=1200)


class EventDetail(TextFact):
    kind: Literal['address', 'region', 'industry', 'okved', 'country', 'counterparty', 'parent_company',
                  'project', 'program_name', 'eligibility', 'application_period', 'payment_terms',
                  'case_number', 'hiring_change', 'capital_change', 'trade_direction', 'amount_basis',
                  'event_time_reference', 'object_count', 'grant_terms']


class Candidate(StrictModel):
    event_type: EventType
    event_quote: str = Field(min_length=8, max_length=1200)
    subject: TextFact
    subject_role: Literal['supplier', 'customer', 'debtor', 'claimant', 'defendant', 'company',
                          'program', 'industry', 'unknown']
    inn: TextFact | None = None
    modality: Literal['fact', 'plan', 'hypothesis']
    stage: TextFact | None = None
    event_date: DateFact | None = None
    amount: NumberFact | None = None
    currency: TextFact | None = None
    advance_percent: NumberFact | None = None
    payment_days: NumberFact | None = None
    contract_number: TextFact | None = None
    source_as_of: DateFact | None = None
    details: list[EventDetail] = Field(default_factory=list, max_length=10)


class DocumentExtraction(StrictModel):
    events: list[Candidate]


class Extraction(DocumentExtraction):
    events: list[Candidate] = Field(max_length=12)


class DocumentInput(StrictModel):
    title: str = Field(min_length=1, max_length=250)
    text: str = Field(min_length=20, max_length=200000)
    source_id: str = Field(default='manual_text', min_length=1, max_length=100)
    external_id: str | None = Field(default=None, max_length=250)
    source_version: str | None = Field(default=None, max_length=100)
    source_url: HttpUrl | None = None
    published_at: datetime | None = None


class FeedbackInput(StrictModel):
    category: Literal['useful', 'wrong_company', 'outdated', 'wrong_event', 'wrong_product', 'need_not_confirmed']
    comment: str = Field(default='', max_length=2000)

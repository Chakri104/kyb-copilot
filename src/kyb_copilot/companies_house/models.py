"""Typed views over the Companies House API responses.

Only the fields we use are modelled; everything else is ignored, so upstream
additions never break us.
"""

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field


class _CHModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Address(_CHModel):
    address_line_1: str | None = None
    address_line_2: str | None = None
    locality: str | None = None
    postal_code: str | None = None
    country: str | None = None


class CompanySearchItem(_CHModel):
    company_number: str
    title: str
    company_status: str | None = None
    company_type: str | None = None
    date_of_creation: dt.date | None = None
    address_snippet: str | None = None


class LastAccounts(_CHModel):
    made_up_to: dt.date | None = None
    type: str | None = None  # e.g. full, group, micro-entity


class AccountsInfo(_CHModel):
    overdue: bool | None = None
    next_due: dt.date | None = None
    last_accounts: LastAccounts | None = None


class ConfirmationStatement(_CHModel):
    overdue: bool | None = None
    next_due: dt.date | None = None
    last_made_up_to: dt.date | None = None


class PreviousName(_CHModel):
    name: str
    effective_from: dt.date | None = None
    ceased_on: dt.date | None = None


class CompanyProfile(_CHModel):
    company_number: str
    company_name: str
    company_status: str | None = None
    company_status_detail: str | None = None  # e.g. active-proposal-to-strike-off
    type: str | None = None
    previous_company_names: list[PreviousName] = Field(default_factory=list)
    date_of_creation: dt.date | None = None
    date_of_cessation: dt.date | None = None
    sic_codes: list[str] = Field(default_factory=list)
    registered_office_address: Address | None = None
    has_insolvency_history: bool | None = None
    has_charges: bool | None = None
    accounts: AccountsInfo | None = None
    confirmation_statement: ConfirmationStatement | None = None


class Officer(_CHModel):
    name: str
    officer_role: str | None = None
    appointed_on: dt.date | None = None
    resigned_on: dt.date | None = None
    nationality: str | None = None
    country_of_residence: str | None = None


class PersonWithSignificantControl(_CHModel):
    name: str | None = None
    kind: str | None = None
    natures_of_control: list[str] = Field(default_factory=list)
    notified_on: dt.date | None = None
    ceased_on: dt.date | None = None
    nationality: str | None = None
    country_of_residence: str | None = None


class FilingLinks(_CHModel):
    document_metadata: str | None = None  # absent for filings with no image


class Filing(_CHModel):
    transaction_id: str | None = None
    date: dt.date | None = None
    category: str | None = None
    type: str | None = None
    description: str | None = None
    pages: int | None = None
    links: FilingLinks | None = None


class DocumentResource(_CHModel):
    content_length: int | None = None


class DocumentLinks(_CHModel):
    self_: str | None = Field(default=None, alias="self")
    document: str | None = None  # the /content URL


class DocumentMetadata(_CHModel):
    """Document API metadata: which formats a filed document is available in."""

    company_number: str | None = None
    significant_date: dt.datetime | None = None
    significant_date_type: str | None = None  # "made-up-date" for accounts
    pages: int | None = None
    resources: dict[str, DocumentResource] = Field(default_factory=dict)  # MIME type -> size
    links: DocumentLinks = Field(default_factory=DocumentLinks)


class CompanySnapshot(_CHModel):
    """Everything we know about one company, gathered in a single call."""

    profile: CompanyProfile
    officers: list[Officer] = Field(default_factory=list)
    pscs: list[PersonWithSignificantControl] = Field(default_factory=list)
    filings: list[Filing] = Field(default_factory=list)

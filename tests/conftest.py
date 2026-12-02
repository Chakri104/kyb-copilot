import os

# Tests never call real services; settings just need a value to load.
os.environ.setdefault("COMPANIES_HOUSE_API_KEY", "test-key")

SAMPLE_PROFILE = {
    "company_number": "00445790",
    "company_name": "EXAMPLE TRADING LIMITED",
    "company_status": "active",
    "type": "ltd",
    "date_of_creation": "1947-11-27",
    "sic_codes": ["47110"],
    "registered_office_address": {"locality": "London", "postal_code": "EC1A 1AA"},
    "has_insolvency_history": False,
    "has_charges": True,
    "accounts": {"overdue": False},
    "unmodelled_field": "ignored",
}
SAMPLE_OFFICERS = {
    "items": [
        {"name": "SMITH, Jane", "officer_role": "director", "appointed_on": "2020-01-01"},
        {
            "name": "JONES, Bob",
            "officer_role": "director",
            "appointed_on": "2010-01-01",
            "resigned_on": "2019-12-31",
        },
    ]
}
SAMPLE_PSCS = {
    "items": [
        {
            "name": "Example Holdings PLC",
            "kind": "corporate-entity-person-with-significant-control",
            "natures_of_control": ["ownership-of-shares-75-to-100-percent"],
        }
    ]
}
SAMPLE_FILINGS = {
    "items": [{"date": "2024-06-01", "category": "accounts", "type": "AA", "description": "x"}]
}

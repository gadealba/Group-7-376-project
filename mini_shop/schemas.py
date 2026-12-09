"""Pydantic models keep form validation in Python.

Assignment 4 changes
--------------------
* CheckoutForm now validates the address as separate street, city, state,
  and ZIP fields (BL_07, EV-04, EV-06) and normalises whitespace/case.
* AddToCartForm / UpdateCartForm validate cart quantities (BL_16, BL_19).
* CatalogQuery validates search/filter/sort query-string values (BL_01-BL_06).
* friendly_errors() turns Pydantic errors into one plain-language message per
  form field so templates can show feedback beside each input (EV-35).
"""

import re
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator


MAX_QUANTITY_PER_ITEM = 10
MAX_KEYWORD_LENGTH = 100

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}

SORT_OPTIONS = {
    "name_asc": "Name: A to Z",
    "name_desc": "Name: Z to A",
    "price_asc": "Price: low to high",
    "price_desc": "Price: high to low",
}
DEFAULT_SORT = "name_asc"

NAME_PATTERN = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' .\-]*$")
STREET_PATTERN = re.compile(r"^(?=.*\d)(?=.*[A-Za-z]).+$")
CITY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z .'\-]*$")
ZIP_PATTERN = re.compile(r"^\d{5}(-\d{4})?$")


def _collapse_spaces(value):
    return " ".join(str(value).split()) if value is not None else value


# --------------------------------------------------------------------------
# Checkout
# --------------------------------------------------------------------------
class CheckoutForm(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    street: str = Field(min_length=5, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=2)
    zip_code: str = Field(min_length=5, max_length=10)

    @field_validator("name", "street", "city", "state", "zip_code", mode="before")
    @classmethod
    def clean_whitespace(cls, value):
        return _collapse_spaces(value)

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value):
        return str(value or "").strip().lower()

    @field_validator("name")
    @classmethod
    def check_name(cls, value):
        if not NAME_PATTERN.match(value):
            raise ValueError("Use letters, spaces, apostrophes, periods, or hyphens in your name.")
        return value

    @field_validator("street")
    @classmethod
    def check_street(cls, value):
        if not STREET_PATTERN.match(value):
            raise ValueError("Enter a street address with a house or building number, e.g. 4901 Evergreen Rd.")
        return value

    @field_validator("city")
    @classmethod
    def check_city(cls, value):
        if not CITY_PATTERN.match(value):
            raise ValueError("Enter a city name using letters only.")
        return value

    @field_validator("state")
    @classmethod
    def check_state(cls, value):
        value = value.upper()
        if value not in US_STATES:
            raise ValueError("Choose a US state from the list.")
        return value

    @field_validator("zip_code")
    @classmethod
    def check_zip(cls, value):
        if not ZIP_PATTERN.match(value):
            raise ValueError("Enter a 5-digit ZIP code, e.g. 48128 or 48128-1491.")
        return value

    def formatted_address(self):
        """Address stored in the existing orders.address column (no schema change)."""
        return f"{self.street}\n{self.city}, {self.state} {self.zip_code}"


# --------------------------------------------------------------------------
# Cart
# --------------------------------------------------------------------------
class AddToCartForm(BaseModel):
    quantity: int = Field(ge=1, le=MAX_QUANTITY_PER_ITEM)


class UpdateCartForm(BaseModel):
    """FR 2.5: an item in the cart never goes below 1; the Remove button deletes it."""
    quantity: int = Field(ge=1, le=MAX_QUANTITY_PER_ITEM)


# --------------------------------------------------------------------------
# Catalog
# --------------------------------------------------------------------------
class CatalogQuery(BaseModel):
    keyword: str = Field(default="", max_length=MAX_KEYWORD_LENGTH)
    category_id: int | None = None
    sort: str = DEFAULT_SORT

    @field_validator("keyword", mode="before")
    @classmethod
    def clean_keyword(cls, value):
        return _collapse_spaces(value or "")[:MAX_KEYWORD_LENGTH]

    @field_validator("category_id", mode="before")
    @classmethod
    def clean_category(cls, value):
        if value in (None, ""):
            return None
        return value

    @field_validator("sort", mode="before")
    @classmethod
    def clean_sort(cls, value):
        return value if value in SORT_OPTIONS else DEFAULT_SORT


# --------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------
class ProductForm(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    price: Decimal = Field(ge=0, decimal_places=2)
    image_url: str = Field(default="", max_length=500)
    category_id: int = Field(gt=0)
    is_active: bool = True


# --------------------------------------------------------------------------
# Customer accounts (Task 3)
# --------------------------------------------------------------------------
MIN_PASSWORD_LENGTH = 8
CUSTOMER_STATUSES = ("Active", "Disabled")


def check_password_rules(value):
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValueError("Password must include at least one letter and one number.")
    return value


class AccountFields(BaseModel):
    # Name and email rules shared by registration, profile and admin forms.
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr

    @field_validator("name", mode="before")
    @classmethod
    def clean_name(cls, value):
        return _collapse_spaces(value)

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value):
        return str(value or "").strip().lower()

    @field_validator("name")
    @classmethod
    def check_name(cls, value):
        if not NAME_PATTERN.match(value):
            raise ValueError("Use letters, spaces, apostrophes, periods, or hyphens in your name.")
        return value


class RegisterForm(AccountFields):
    password: str = Field(max_length=128)
    confirm_password: str = ""

    @field_validator("password")
    @classmethod
    def check_password(cls, value):
        return check_password_rules(value)

    @field_validator("confirm_password")
    @classmethod
    def check_match(cls, value, info):
        if "password" in info.data and value != info.data["password"]:
            raise ValueError("Passwords do not match.")
        return value


class ProfileForm(AccountFields):
    pass


class PasswordChangeForm(BaseModel):
    current_password: str
    new_password: str = Field(max_length=128)
    confirm_password: str = ""

    @field_validator("new_password")
    @classmethod
    def check_new_password(cls, value):
        return check_password_rules(value)

    @field_validator("confirm_password")
    @classmethod
    def check_match(cls, value, info):
        if "new_password" in info.data and value != info.data["new_password"]:
            raise ValueError("Passwords do not match.")
        return value


class AdminCustomerForm(AccountFields):
    # Admin create/edit. Password is required on create, optional on edit.
    status: str = "Active"
    password: str = Field(default="", max_length=128)

    @field_validator("status")
    @classmethod
    def check_status(cls, value):
        if value not in CUSTOMER_STATUSES:
            raise ValueError("Choose Active or Disabled.")
        return value

    @field_validator("password")
    @classmethod
    def check_password(cls, value):
        return check_password_rules(value) if value else value


# --------------------------------------------------------------------------
# Error formatting
# --------------------------------------------------------------------------
FIELD_MESSAGES = {
    "name": "Enter your full name (at least 2 characters).",
    "email": "Enter a valid email address, e.g. name@example.com.",
    "street": "Enter a street address with a house or building number, e.g. 4901 Evergreen Rd.",
    "city": "Enter your city.",
    "state": "Choose a US state from the list.",
    "zip_code": "Enter a 5-digit ZIP code, e.g. 48128 or 48128-1491.",
    "quantity": f"Enter a quantity from 1 to {MAX_QUANTITY_PER_ITEM}.",
    "password": f"Enter a password of {MIN_PASSWORD_LENGTH} to 128 characters.",
    "new_password": f"Enter a password of {MIN_PASSWORD_LENGTH} to 128 characters.",
    "current_password": "Enter your current password.",
    "status": "Choose Active or Disabled.",
}


def friendly_errors(error: ValidationError) -> dict[str, str]:
    """Return {field_name: message}, one clear message per field."""
    messages: dict[str, str] = {}
    for item in error.errors():
        field = str(item["loc"][0]) if item.get("loc") else "form"
        if field in messages:
            continue
        message = item.get("msg", "")
        if item.get("type") == "value_error" and message.startswith("Value error, "):
            text = message.removeprefix("Value error, ")  # our own validator messages
        else:
            text = FIELD_MESSAGES.get(field, item["msg"])
        messages[field] = text
    return messages

"""Customer accounts: registration, login, profile, and admin management (Task 3).

Covers EV-01, EV-11 to EV-15 and EV-25 to EV-29 (BL_20 to BL_34, BL_42)
Passwords are also hashed with the same pwdlib hasher the admin account uses
"""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Customer
from ..schemas import AdminCustomerForm, PasswordChangeForm, ProfileForm, RegisterForm


SESSION_CUSTOMER_KEY = "customer_id"


class AccountError(ValueError):
   #Message is safe to show on the page, field says which input it belongs to

    def __init__(self, message, field="form"):
        super().__init__(message)
        self.field = field


def find_by_email(database: Session, email: str) -> Customer | None:
    clean = (email or "").strip().lower()
    if not clean:
        return None
    return database.scalar(select(Customer).where(func.lower(Customer.email) == clean))


def email_taken(database: Session, email: str, ignore_id: int | None = None) -> bool:
    existing = find_by_email(database, email)
    return existing is not None and existing.id != ignore_id


def save(database: Session, customer: Customer):
    # Commit, turning a duplicate-email race into a normal form error.
    try:
        database.commit()
    except IntegrityError:
        database.rollback()
        raise AccountError("An account with that email already exists.", "email")


# Customer side
def register(database: Session, form: RegisterForm) -> Customer:
    if email_taken(database, form.email):
        raise AccountError("An account with that email already exists. Try logging in instead.", "email")
    customer = Customer(name=form.name, email=str(form.email), status="Active")
    customer.set_password(form.password)
    database.add(customer)
    save(database, customer)
    return customer


def authenticate(database: Session, email: str, password: str) -> Customer:
    customer = find_by_email(database, email)
    # Same message for unknown email and wrong password so emails can't be guessed
    if customer is None or not customer.check_password(password or ""):
        raise AccountError("Incorrect email or password.")
    if not customer.is_active:
        raise AccountError("This account has been disabled. Contact the store for help.")
    return customer


def update_profile(database: Session, customer: Customer, form: ProfileForm) -> Customer:
    if email_taken(database, form.email, ignore_id=customer.id):
        raise AccountError("Another account already uses that email.", "email")
    customer.name = form.name
    customer.email = str(form.email)
    save(database, customer)
    return customer


def change_password(database: Session, customer: Customer, form: PasswordChangeForm):
    if not customer.check_password(form.current_password):
        raise AccountError("Your current password is incorrect.", "current_password")
    customer.set_password(form.new_password)
    database.commit()


#Admin side
def list_customers(database: Session):
    return database.scalars(select(Customer).order_by(Customer.name, Customer.id)).all()


def admin_create(database: Session, form: AdminCustomerForm) -> Customer:
    if not form.password:
        raise AccountError("Set a starting password for the new account", "password")
    if email_taken(database, form.email):
        raise AccountError("An account with that email already exists.", "email")
    customer = Customer(name=form.name, email=str(form.email), status=form.status)
    customer.set_password(form.password)
    database.add(customer)
    save(database, customer)
    return customer


def admin_update(database: Session, customer: Customer, form: AdminCustomerForm) -> Customer:
    if email_taken(database, form.email, ignore_id=customer.id):
        raise AccountError("Another account already uses that email", "email")
    customer.name = form.name
    customer.email = str(form.email)
    customer.status = form.status
    if form.password:  # blank means keep the current password
        customer.set_password(form.password)
    save(database, customer)
    return customer


def set_status(database: Session, customer: Customer, active: bool):
    customer.status = "Active" if active else "Disabled"
    database.commit()


def delete_customer(database: Session, customer: Customer):
 #Cart and wishlist go with the account and past orders stay for the store's records.
    for order in customer.orders:
        order.customer_id = None
    database.delete(customer)
    database.commit()

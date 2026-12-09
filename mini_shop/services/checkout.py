"""Checkout and order creation (BL_07-BL_14, EV-04, EV-07-EV-10).

Rules enforced here:
* the cart is re-validated against the database (availability and current price)
  before any order is written (BL_09);
* the order and every order item are written in ONE transaction: either all rows
  are saved or none are (BL_11, EV-08);
* the cart is cleared only by the caller after this function succeeds (BL_12),
  so a failed checkout leaves the cart untouched (BL_14);
* each checkout form carries a one-time token that is stored on the order with a
  UNIQUE constraint, so a double-click, refresh, or back-button resubmission can
  never create a second order (BL_10, EV-10).
"""

import secrets
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import Order, OrderItem
from ..schemas import CheckoutForm
from .cart import Cart


SESSION_TOKEN_KEY = "checkout_token"
SESSION_ORDERS_KEY = "order_ids"
MAX_REMEMBERED_ORDERS = 20


class CheckoutError(Exception):
    """Checkout could not finish; the message is safe to show to the shopper."""

    def __init__(self, message, cart_changed=False):
        super().__init__(message)
        self.cart_changed = cart_changed


@dataclass
class CheckoutResult:
    order: Order
    created: bool  # False when the token matched an order that already exists


def new_checkout_token() -> str:
    return secrets.token_urlsafe(24)


def get_or_create_token(session) -> str:
    token = session.get(SESSION_TOKEN_KEY)
    if not token:
        token = new_checkout_token()
        session[SESSION_TOKEN_KEY] = token
    return token


def find_order_by_token(database: Session, token: str) -> Order | None:
    if not token:
        return None
    return database.scalar(select(Order).where(Order.checkout_token == token))


def place_order(
    database: Session, cart: Cart, form: CheckoutForm, token: str, customer_id: int | None = None
) -> CheckoutResult:
    existing = find_order_by_token(database, token)
    if existing is not None:
        return CheckoutResult(order=existing, created=False)

    view = cart.view(database)
    if view.removed:
        names = ", ".join(view.removed)
        raise CheckoutError(
            f"Some items are no longer available and were removed from your cart: {names}. "
            "Review your cart, then check out again.",
            cart_changed=True,
        )
    if view.is_empty:
        raise CheckoutError("Your cart is empty. Add a product before checking out.")

    order = Order(
        customer_name=form.name,
        email=str(form.email),
        address=form.formatted_address(),
        total=view.total,
        checkout_token=token,
        customer_id=customer_id,  # Task 3: links the order to order history (null for guests)
    )
    for row in view.rows:
        order.items.append(
            OrderItem(
                product_id=row.product.id,
                product_name=row.product.name,
                quantity=row.quantity,
                price_at_purchase=row.product.price,
            )
        )

    try:
        database.add(order)
        database.flush()
        if len(order.items) != len(view.rows):  # defensive consistency check
            raise SQLAlchemyError("order items were not all written")
        database.commit()
    except IntegrityError:
        database.rollback()
        duplicate = find_order_by_token(database, token)
        if duplicate is not None:
            return CheckoutResult(order=duplicate, created=False)
        raise CheckoutError(
            "We couldn't save your order. Nothing was placed and your cart is unchanged. Please try again."
        )
    except SQLAlchemyError:
        database.rollback()
        raise CheckoutError(
            "We couldn't save your order. Nothing was placed and your cart is unchanged. Please try again."
        )

    database.refresh(order)
    return CheckoutResult(order=order, created=True)


def remember_order(session, order_id: int):
    """Let this browser session view its own confirmation pages."""
    order_ids = [oid for oid in session.get(SESSION_ORDERS_KEY, []) if oid != order_id]
    order_ids.append(order_id)
    session[SESSION_ORDERS_KEY] = order_ids[-MAX_REMEMBERED_ORDERS:]


def session_owns_order(session, order_id: int) -> bool:
    return order_id in session.get(SESSION_ORDERS_KEY, [])

"""Shopping cart rules (BL_15-BL_19, EV-02, EV-04, EV-05).

The cart is stored as {"<product_id>": quantity}. Today that dictionary lives
in the Flask session (guest cart). The Cart class does not care where the data
comes from, so Assignment 5 can load/save the same structure from a
customer_cart table for registered customers and call Cart.merge() at login to
fold a guest cart into the saved one (guest-to-customer handling).
"""

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CartItem, CustomerCart, Product
from ..schemas import MAX_QUANTITY_PER_ITEM


CENT = Decimal("0.01")


class CartError(ValueError):
    """A cart change that breaks a business rule; the message is shown to the shopper."""


@dataclass
class CartRow:
    product: Product
    quantity: int

    @property
    def line_total(self) -> Decimal:
        return (self.product.price * self.quantity).quantize(CENT)


@dataclass
class CartView:
    rows: list[CartRow]
    removed: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((row.line_total for row in self.rows), Decimal("0.00")).quantize(CENT)

    @property
    def item_count(self) -> int:
        return sum(row.quantity for row in self.rows)

    @property
    def is_empty(self) -> bool:
        return not self.rows


def clean_cart_data(raw) -> dict[str, int]:
    """Drop anything in stored cart data that is not a valid product id/quantity pair."""
    cleaned: dict[str, int] = {}
    if not isinstance(raw, dict):
        return cleaned
    for key, value in raw.items():
        try:
            product_id = int(key)
            quantity = int(value)
        except (TypeError, ValueError):
            continue
        if product_id > 0 and quantity > 0:
            cleaned[str(product_id)] = min(quantity, MAX_QUANTITY_PER_ITEM)
    return cleaned


class Cart:
    def __init__(self, data=None):
        self.data = clean_cart_data(data)

    # ----- queries -------------------------------------------------------
    def quantity_of(self, product_id: int) -> int:
        return self.data.get(str(product_id), 0)

    @property
    def item_count(self) -> int:
        return sum(self.data.values())

    # ----- changes -------------------------------------------------------
    def add(self, product: Product, quantity: int) -> int:
        if not product.is_active:
            raise CartError(f"{product.name} is no longer available.")
        current = self.quantity_of(product.id)
        new_quantity = current + quantity
        if new_quantity > MAX_QUANTITY_PER_ITEM:
            room = MAX_QUANTITY_PER_ITEM - current
            if room <= 0:
                raise CartError(
                    f"You already have the maximum of {MAX_QUANTITY_PER_ITEM} × {product.name} in your cart."
                )
            raise CartError(
                f"You can add up to {room} more {product.name} "
                f"(limit {MAX_QUANTITY_PER_ITEM} per item)."
            )
        self.data[str(product.id)] = new_quantity
        return new_quantity

    def set_quantity(self, product: Product, quantity: int) -> int:
        if quantity < 1:
            raise CartError(
                f"The minimum quantity is 1. Use Remove to take {product.name} out of your cart."
            )
        if quantity > MAX_QUANTITY_PER_ITEM:
            raise CartError(f"Enter a quantity from 1 to {MAX_QUANTITY_PER_ITEM}.")
        if not product.is_active:
            self.remove(product.id)
            raise CartError(f"{product.name} is no longer available and was removed from your cart.")
        if str(product.id) not in self.data:
            raise CartError(f"{product.name} is not in your cart.")
        self.data[str(product.id)] = quantity
        return quantity

    def remove(self, product_id: int) -> bool:
        return self.data.pop(str(product_id), None) is not None

    def clear(self):
        self.data = {}

    def merge(self, other) -> "Cart":
        """Combine another cart into this one (guest cart -> customer cart at login).

        Quantities for the same product are added together and capped at the
        per-item limit, so nothing the shopper chose as a guest is lost.
        """
        for key, quantity in clean_cart_data(other).items():
            self.data[key] = min(self.data.get(key, 0) + quantity, MAX_QUANTITY_PER_ITEM)
        return self

    # ----- validation against the database --------------------------------
    def view(self, database: Session) -> CartView:
        """Load products for the cart and drop items that can no longer be bought.

        Deleted or hidden products are removed from the cart data and their names
        are returned in CartView.removed so the page can tell the shopper.
        """
        product_ids = [int(key) for key in self.data]
        products = (
            database.scalars(select(Product).where(Product.id.in_(product_ids))).all()
            if product_ids
            else []
        )
        by_id = {product.id: product for product in products}
        rows: list[CartRow] = []
        removed: list[str] = []
        for key in list(self.data):
            product = by_id.get(int(key))
            if product is None:
                removed.append("An item that is no longer sold")
                del self.data[key]
            elif not product.is_active:
                removed.append(product.name)
                del self.data[key]
            else:
                rows.append(CartRow(product=product, quantity=self.data[key]))
        rows.sort(key=lambda row: row.product.name.lower())
        return CartView(rows=rows, removed=removed)


# ---------------------------------------------------------------------------
# Saved cart for a logged-in customer (stored in the carts / cart_items tables)
# ---------------------------------------------------------------------------
def load_saved_cart(database: Session, customer_id: int) -> Cart:
    saved = database.scalar(select(CustomerCart).where(CustomerCart.customer_id == customer_id))
    if saved is None:
        return Cart()
    return Cart({str(item.product_id): item.quantity for item in saved.items})


def save_saved_cart(database: Session, customer_id: int, cart: Cart):
    saved = database.scalar(select(CustomerCart).where(CustomerCart.customer_id == customer_id))
    if saved is None:
        if not cart.data:
            return
        saved = CustomerCart(customer_id=customer_id)
        database.add(saved)
    wanted = {int(key): quantity for key, quantity in cart.data.items()}
    for item in list(saved.items):
        if item.product_id not in wanted:
            saved.items.remove(item)
        else:
            item.quantity = wanted.pop(item.product_id)
    existing_ids = {p for (p,) in database.execute(select(Product.id).where(Product.id.in_(list(wanted))))} if wanted else set()
    for product_id, quantity in wanted.items():
        if product_id in existing_ids:  # never save a product that no longer exists
            saved.items.append(CartItem(product_id=product_id, quantity=quantity))
    database.commit()

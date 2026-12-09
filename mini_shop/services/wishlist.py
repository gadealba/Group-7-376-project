# Customer wishlist (EV-18 to EV-20, BL_35 to BL_37).

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import Customer, Product, Wishlist, WishlistItem


class WishlistError(ValueError):
    #Message is safe to show to the customer.
    pass


def get_or_create(database: Session, customer: Customer) -> Wishlist:
    if customer.wishlist is None:
        customer.wishlist = Wishlist()
        database.flush()
    return customer.wishlist


def product_ids(customer: Customer | None) -> set[int]:
    if customer is None or customer.wishlist is None:
        return set()
    return {item.product_id for item in customer.wishlist.items}


def add(database: Session, customer: Customer, product: Product | None) -> bool:
    # Returns False if it was already saved (adding twice is not an error).
    if product is None or not product.is_active:
        raise WishlistError("That product is not available.")
    wishlist = get_or_create(database, customer)
    if product.id in product_ids(customer):
        return False
    wishlist.items.append(WishlistItem(product_id=product.id))
    try:
        database.commit()
    except IntegrityError:  # double click, row already exists
        database.rollback()
        return False
    return True


def remove(database: Session, customer: Customer, product_id: int) -> bool:
    if customer.wishlist is None:
        return False
    item = database.scalar(
        select(WishlistItem).where(
            WishlistItem.wishlist_id == customer.wishlist.id,
            WishlistItem.product_id == product_id,
        )
    )
    if item is None:
        return False
    database.delete(item)
    database.commit()
    return True


def visible_items(customer: Customer):
    # Saved items whose product can still be bought. Hidden or deleted products are skipped.
    if customer.wishlist is None:
        return []
    return [
        item for item in customer.wishlist.items
        if item.product is not None and item.product.is_active
    ]

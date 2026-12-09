"""Order history for customers and order management for admins.

Customer side: EV-16, EV-17 (BL_38, BL_39).
Admin side: EV-30 to EV-32 (BL_43).

"""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Customer, Order


ORDER_STATUSES = ("Placed", "Confirmed", "Processing", "Completed")
NEXT_STATUS = {
    "Placed": "Confirmed",
    "Confirmed": "Processing",
    "Processing": "Completed",
}


class OrderStatusError(ValueError):
    # Message is safe to show to the admin.
    pass


def next_status(order: Order) -> str | None:
    return NEXT_STATUS.get(order.status)


def change_status(database: Session, order: Order, new_status: str) -> Order:
    if new_status not in ORDER_STATUSES:
        raise OrderStatusError("That is not a valid order status.")
    allowed = next_status(order)
    if allowed is None:
        raise OrderStatusError(f"Order #{order.id} is already {order.status} and can't be changed.")
    if new_status != allowed:
        raise OrderStatusError(f"Order #{order.id} is {order.status}. The next step is {allowed}.")
    order.status = new_status
    database.commit()
    return order


def customer_orders(database: Session, customer: Customer):
    return database.scalars(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.customer_id == customer.id)
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).all()


def customer_order(database: Session, customer: Customer, order_id: int) -> Order | None:
    # Only returns the order if it belongs to this customer.
    order = database.get(Order, order_id)
    if order is None or order.customer_id != customer.id:
        return None
    return order


def all_orders(database: Session):
    return database.scalars(
        select(Order).options(selectinload(Order.items)).order_by(Order.created_at.desc(), Order.id.desc())
    ).all()

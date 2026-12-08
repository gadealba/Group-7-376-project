"""System tests: five complete user workflows, driven through the rendered pages.

The Browser helper only follows links and submits forms that exist on the page,
so a missing link, field or button fails exactly where a real user would get stuck.

1. Login and logout (admin)    - customer accounts are not built yet, so the admin login is used
2. Browse, search, filter, sort
3. Add, update, and remove cart items
4. Check out and verify the order
5. View the order confirmation (order details) - order history is not built yet
"""

import re
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import mini_shop.main as main_module
from mini_shop.database import Base
from mini_shop.models import Order, OrderItem
from support import (
    ACTIVE_COUNT,
    ADMIN_PASSWORD,
    ADMIN_USER,
    Browser,
    VALID_CHECKOUT,
    cart_data,
    seed,
)
from mini_shop.schemas import MAX_QUANTITY_PER_ITEM


@pytest.fixture()
def database_factory(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'system_workflows.db'}",
        connect_args={"check_same_thread": False},
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    seed(factory)
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def browser(database_factory, monkeypatch):
    monkeypatch.setattr(main_module, "SessionLocal", database_factory)
    main_module.app.config.update(TESTING=True, SECRET_KEY="test-secret-key")
    with main_module.app.test_client() as test_client:
        yield Browser(test_client)


@pytest.fixture()
def second_browser(database_factory, monkeypatch):
    monkeypatch.setattr(main_module, "SessionLocal", database_factory)
    main_module.app.config.update(TESTING=True, SECRET_KEY="test-secret-key")
    with main_module.app.test_client() as test_client:
        yield Browser(test_client)


def orders_in_db(factory):
    with factory() as database:
        return database.scalars(select(Order).order_by(Order.id)).all()


# ===========================================================================
# 1. Login and logout
# ===========================================================================
@pytest.mark.trace("WF-01", "FR 3.1", "FR 3.2", "FR 2.8", "UC-13", "UC-16")
def test_wf1_login_and_logout(browser):
    """A visitor is stopped at the admin area, fails once, logs in, keeps the cart, and logs out."""
    browser.submit(browser.visit("/").form(containing="Desk Plant"))

    page = browser.visit("/admin")
    assert page.url == "/admin/login" and "Please log in as an administrator." in page.alerts()

    page = browser.submit(page.form(), username=ADMIN_USER, password="wrong")
    assert page.url == "/admin/login" and "Invalid username or password." in page.alerts()

    page = browser.submit(page.form(), username=ADMIN_USER, password=ADMIN_PASSWORD)
    assert page.url == "/admin" and "Welcome to the admin area." in page.alerts()
    assert f"Log out ({ADMIN_USER})" in page
    assert "Desk Plant" in browser.visit("/cart")          # the cart survived the login

    page = browser.submit(browser.visit("/admin").form(action="/admin/logout"))
    assert "You have been logged out." in page.alerts()
    assert browser.visit("/admin").url == "/admin/login"


# ===========================================================================
# WF-01  Browse / search / filter / sort
# ===========================================================================
@pytest.mark.trace("WF-01", "UC-01", "UC-02", "UC-03", "UC-04", "FR 1.1", "FR 1.2", "FR 1.7", "FR 1.8", "NFR 1.2")
def test_wf2_browse_search_filter_and_sort(browser):
    """A shopper narrows the catalog step by step, hits the alternate flows, and opens a product."""
    # 1. Open the store: every active product shows title, price, description (FR 1.1).
    page = browser.visit("/")
    assert page.status == 200 and page.title.startswith("Products")
    assert len(page.product_names()) == ACTIVE_COUNT and "Retired Gadget" not in page.product_names()
    assert "$27.00" in page and "USB-C lamp, three brightness levels." in page
    assert f"{ACTIVE_COUNT} products" in page

    # 2. Search by keyword with the search form (UC-02).
    page = browser.submit(page.form(action="/"), q="lamp")
    assert page.product_names() == ["Study Lamp"] and "matching “lamp”" in page

    # 3. No matches: a helpful message and a way back (UC-02 3a).
    page = browser.submit(page.form(action="/"), q="unicorn")
    assert page.product_names() == [] and "No products match your search" in page
    page = browser.click("view all products")
    assert len(page.product_names()) == ACTIVE_COUNT

    # 4. Press Search with nothing typed: the shopper is asked for a term (UC-02 3b).
    page = browser.submit(page.form(action="/"))
    assert "Enter a search term to search" in " ".join(page.alerts())

    # 5. Filter by category from the dropdown (UC-03).
    form = browser.visit("/").form(action="/")
    books, tech = [v for v in form["options"]["category"] if v][0], [v for v in form["options"]["category"] if v][-1]
    page = browser.submit(form, category=books)
    assert sorted(page.product_names()) == ["Python Pocket Guide", "SQL Workbook"] and "in Books" in page

    # 6. Sort that filtered list by price, high to low (UC-04); the filter is kept (FR 1.8).
    page = browser.submit(page.form(action="/"), sort="price_desc")
    assert page.product_names() == ["SQL Workbook", "Python Pocket Guide"]

    # 7. Combine keyword + category + sort and check the page remembers all three.
    page = browser.submit(page.form(action="/"), q="e", category=tech, sort="price_asc")
    assert page.product_names() == ["Wireless Mouse", "Study Lamp"]
    fields = page.form(action="/")["fields"]
    assert (fields["q"], fields["category"], fields["sort"]) == ("e", tech, "price_asc")

    # 8. An invalid sort option typed into the address bar is reported (UC-04 3a).
    page = browser.visit("/?sort=cheapest")
    assert any("sort option" in a for a in page.alerts()) and len(page.product_names()) == ACTIVE_COUNT

    # 9. Name sorting both ways over the whole catalog.
    page = browser.visit("/")
    asc = browser.submit(page.form(action="/"), sort="name_asc").product_names()
    desc = browser.submit(browser.page.form(action="/"), sort="name_desc").product_names()
    assert asc == sorted(asc, key=str.lower) and desc == list(reversed(asc))

    # 10. Open a product from the list; its breadcrumb leads back to its category.
    page = browser.click("Study Lamp")
    assert page.title.startswith("Study Lamp") and "$27.00" in page
    page = browser.click("Technology")
    assert sorted(page.product_names()) == ["Study Lamp", "Wireless Mouse"]


# ===========================================================================
# WF-02  Cart management
# ===========================================================================
@pytest.mark.trace("WF-02", "UC-05", "FR 2.1", "FR 2.2", "FR 2.4", "FR 2.5", "NFR 1.2", "NFR 2.2")
def test_wf3_add_update_and_remove_cart_items(browser):
    """A shopper fills the cart, changes quantities, hits every limit, and empties it."""
    # 1. A new visitor sees an empty cart.
    browser.visit("/")
    assert "Your cart is empty" in browser.click("Cart")

    # 2. Add 2 Desk Plants from the product page using the quantity box (FR 2.1).
    page = browser.click("Browse products")
    page = browser.click("Desk Plant")
    page = browser.submit(page.form(containing="Add to cart"), quantity="2")
    assert "Added 2 items of Desk Plant to your cart." in page.alerts() and "You have 2 in your cart" in page

    # 3. Add 1 Study Lamp straight from a catalog card; the shopper stays on the catalog.
    page = browser.submit(browser.visit("/").form(containing="Study Lamp"))
    assert "Added 1 item of Study Lamp to your cart." in page.alerts() and page.title.startswith("Products")

    # 4. Cart shows items, quantities, line totals and the total (FR 2.2).
    page = browser.click("Cart")
    assert "$25.00" in page and "$27.00" in page and "Total (3 items): $52.00" in page

    # 5. + increments by one (FR 2.4); − subtracts by one (FR 2.5).
    page = browser.submit(page.cart_form("Desk Plant", "increase"))
    assert "Updated Desk Plant to 3." in page.alerts() and "Total (4 items): $64.50" in page
    page = browser.submit(page.cart_form("Desk Plant", "decrease"))
    assert "Updated Desk Plant to 2." in page.alerts() and "Total (3 items): $52.00" in page

    # 6. Type a quantity directly.
    page = browser.submit(page.cart_form("Study Lamp", "set"), quantity="4")
    assert "Updated Study Lamp to 4." in page.alerts() and "Total (6 items): $133.00" in page

    # 7. Invalid quantities are refused with a clear message; nothing changes (UC-05 3b).
    for bad in ("-1", "abc", str(MAX_QUANTITY_PER_ITEM + 1)):
        page = browser.submit(page.cart_form("Study Lamp", "set"), quantity=bad)
        assert any("Study Lamp: Enter a quantity" in a for a in page.alerts()), bad
        assert "Total (6 items): $133.00" in page

    # 8. The + button is disabled at the per-item limit.
    page = browser.submit(page.cart_form("Study Lamp", "set"), quantity=str(MAX_QUANTITY_PER_ITEM))
    with pytest.raises(AssertionError, match="disabled"):
        browser.submit(page.cart_form("Study Lamp", "increase"))

    # 9. The − button is disabled at a quantity of one, so a line can't drop below the minimum (FR 2.5).
    page = browser.submit(page.cart_form("Desk Plant", "decrease"))
    assert "Updated Desk Plant to 1." in page.alerts()
    with pytest.raises(AssertionError, match="disabled"):
        browser.submit(page.cart_form("Desk Plant", "decrease"))
    assert sorted(cart_data(browser.client).values()) == [1, MAX_QUANTITY_PER_ITEM]

    # 10. Remove deletes a whole line; removing the last line empties the cart.
    page = browser.submit(page.cart_form("Study Lamp", "remove"))
    assert "Removed Study Lamp from your cart." in page.alerts()
    with pytest.raises(AssertionError):
        page.cart_row("Study Lamp")
    page = browser.submit(page.cart_form("Desk Plant", "remove"))
    assert "Your cart is empty" in page and cart_data(browser.client) == {}


# ===========================================================================
# WF-03  Checkout and order creation
# ===========================================================================
@pytest.mark.trace("WF-03", "UC-06", "UC-07", "FR 2.3", "FR 2.7", "FR 2.9", "NFR 2.1")
def test_wf4_checkout_creates_order_and_shows_confirmation(browser, database_factory):
    """A shopper checks out; the stored order, its items, and the confirmation all match the cart."""
    # 1. Put 2 Desk Plants and 1 Study Lamp in the cart.
    page = browser.visit("/")
    browser.submit(page.form(containing="Desk Plant"))
    browser.submit(browser.page.form(containing="Desk Plant"))
    browser.submit(browser.page.form(containing="Study Lamp"))
    assert "Total (3 items): $52.00" in browser.click("Cart")

    # 2. Checkout: the summary matches the cart; the address is asked for in separate parts.
    page = browser.click("Go to checkout")
    assert page.title.startswith("Checkout")
    assert "2 × Desk Plant" in page and "1 × Study Lamp" in page and "$52.00" in page
    form = page.form(action="/checkout")
    assert {"name", "email", "street", "city", "state", "zip_code"} <= set(form["fields"])
    assert "MI" in form["options"]["state"]

    # 3. Fill in the form and place the order.
    page = browser.submit(form, **VALID_CHECKOUT)
    assert page.title.startswith("Order #") and "Order received" in page
    order_number = re.search(r"Order #(\d+)", page.title).group(1)

    # 4. The confirmation shows everything about this order (FR 2.9).
    for expected in (f"#{order_number}", "Student Tester", "student@example.edu", "4901 Evergreen Rd",
                     "Dearborn, MI 48128", "Desk Plant", "Study Lamp", "$12.50", "$25.00", "$27.00",
                     "Total (3 items)", "$52.00", "Placed"):
        assert expected in page, expected

    # 5. The database holds exactly one consistent order (NFR 2.1).
    orders = orders_in_db(database_factory)
    assert len(orders) == 1 and str(orders[0].id) == order_number
    with database_factory() as database:
        items = database.scalars(select(OrderItem).where(OrderItem.order_id == orders[0].id)).all()
    assert {(i.product_name, i.quantity, i.price_at_purchase) for i in items} == {
        ("Desk Plant", 2, Decimal("12.50")), ("Study Lamp", 1, Decimal("27.00"))}
    assert sum(i.price_at_purchase * i.quantity for i in items) == orders[0].total == Decimal("52.00")

    # 6. The cart is now empty and the menu badge shows 0.
    page = browser.click("Continue shopping")
    assert 'aria-label="Cart, 0 items"' in page.html and "Your cart is empty" in browser.visit("/cart")

    # 7. The shopper can reopen the confirmation later in this session.
    assert "Order received" in browser.visit(f"/orders/{order_number}/confirmation")

# ===========================================================================
# 5. View the order confirmation (order details)
# ===========================================================================
@pytest.mark.trace("WF-05", "UC-07", "UC-15", "FR 2.9")
def test_wf5_view_order_details(browser, second_browser, database_factory):
    """After ordering, the shopper can reopen the order; strangers cannot, an admin can."""
    page = browser.visit("/")
    browser.submit(page.form(containing="Desk Plant"))
    browser.submit(browser.page.form(containing="Study Lamp"))
    page = browser.click("Cart")
    page = browser.submit(browser.click("Go to checkout").form(action="/checkout"), **VALID_CHECKOUT)
    number = re.search(r"Order #(\d+)", page.title).group(1)
    url = f"/orders/{number}/confirmation"

    # Leave and come back later in the same session: the details are all there.
    browser.visit("/")
    page = browser.visit(url)
    assert page.status == 200
    for expected in (f"#{number}", "Student Tester", "student@example.edu", "Dearborn, MI 48128",
                     "Desk Plant", "Study Lamp", "$12.50", "$27.00", "Total (2 items)", "$39.50", "Placed"):
        assert expected in page, expected

    # Another visitor cannot read it; an admin can.
    assert second_browser.visit(url).status == 404
    second_browser.submit(second_browser.visit("/admin/login").form(), username=ADMIN_USER, password=ADMIN_PASSWORD)
    assert second_browser.visit(url).status == 200

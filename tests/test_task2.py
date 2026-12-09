"""Assignment 4 / Task 2 tests: catalog, cart, checkout & orders, UX.

Each test names the backlog item (BL_xx) and/or evolution (EV-xx) it verifies.
"""

import re
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import mini_shop.main as main_module
from mini_shop.database import Base, ensure_schema
from mini_shop.models import Admin, Category, Order, OrderItem, Product
from mini_shop.schemas import MAX_QUANTITY_PER_ITEM, CheckoutForm, friendly_errors
from mini_shop.services.cart import Cart, CartError
from pydantic import ValidationError


VALID_ADDRESS = {
    "name": "Student Tester",
    "email": "Student@Example.edu",
    "street": "4901 Evergreen Rd",
    "city": "Dearborn",
    "state": "mi",
    "zip_code": "48128",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture()
def database_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'task2.db'}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with factory() as database:
        books, home, tech = Category(name="Books"), Category(name="Home"), Category(name="Technology")
        database.add_all([books, home, tech])
        database.flush()
        database.add_all(
            [
                Product(name="Python Pocket Guide", description="Compact Python reference.", price="18.99", category=books),
                Product(name="SQL Workbook", description="Practice joins and indexes.", price="24.75", category=books),
                Product(name="Desk Plant", description="Low-maintenance plant.", price="12.50", category=home),
                Product(name="Study Lamp", description="USB-C lamp, three brightness levels.", price="27.00", category=tech),
                Product(name="Wireless Mouse", description="Quiet rechargeable mouse.", price="21.49", category=tech),
                Product(name="Retired Gadget", description="Hidden lamp product.", price="5.00", category=tech, is_active=False),
                Product(name="100% Cotton Mat", description="Literal percent in name.", price="8.00", category=home),
            ]
        )
        admin = Admin(username="admin")
        admin.set_password("test-password")
        database.add(admin)
        database.commit()
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def client(database_factory, monkeypatch):
    monkeypatch.setattr(main_module, "SessionLocal", database_factory)
    main_module.app.config.update(TESTING=True, SECRET_KEY="test-secret-key")
    with main_module.app.test_client() as test_client:
        yield test_client


def html(response):
    return response.get_data(as_text=True)


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html(response))
    assert match is not None
    return match.group(1)


def checkout_token_from(response):
    match = re.search(r'name="checkout_token" value="([^"]+)"', html(response))
    assert match is not None
    return match.group(1)


def product_id(factory, name):
    with factory() as database:
        return database.scalar(select(Product.id).where(Product.name == name))


def product_names_in_order(response):
    return re.findall(r'<h2 class="h5 mt-1"><a[^>]*>([^<]+)</a>', html(response))


def add(client, pid, quantity=1, follow=False):
    csrf = csrf_from(client.get("/"))
    return client.post(f"/cart/items/{pid}", data={"csrf_token": csrf, "quantity": quantity}, follow_redirects=follow)


def cart_data(client):
    with client.session_transaction() as saved:
        return dict(saved.get("cart", {}))


def order_count(factory):
    with factory() as database:
        return database.scalar(select(func.count(Order.id)))


def start_checkout(client):
    page = client.get("/checkout")
    return csrf_from(page), checkout_token_from(page)


def submit(client, csrf, token, **overrides):
    data = {**VALID_ADDRESS, **overrides, "csrf_token": csrf, "checkout_token": token}
    return client.post("/checkout", data=data)


# ---------------------------------------------------------------------------
# Product catalog: BL_01-BL_06 (EV-21-EV-24)
# ---------------------------------------------------------------------------
def test_catalog_has_search_filter_and_sort_controls(client):
    page = html(client.get("/"))
    assert 'name="q"' in page and 'name="category"' in page and 'name="sort"' in page


def test_keyword_search_matches_name_and_description_case_insensitive(client):
    names = product_names_in_order(client.get("/?q=LAMP"))
    assert names == ["Study Lamp"]  # hidden "Retired Gadget" lamp is excluded
    assert product_names_in_order(client.get("/?q=joins")) == ["SQL Workbook"]


def test_keyword_search_requires_every_word(client):
    assert product_names_in_order(client.get("/?q=python reference")) == ["Python Pocket Guide"]
    assert product_names_in_order(client.get("/?q=python lamp")) == []


def test_keyword_wildcards_are_treated_literally(client):
    assert product_names_in_order(client.get("/?q=%25")) == ["100% Cotton Mat"]
    assert product_names_in_order(client.get("/?q=_")) == []


def test_no_results_message(client):
    page = html(client.get("/?q=zzzz"))
    assert "No products match your search" in page


def test_category_filter(client, database_factory):
    with database_factory() as database:
        books_id = database.scalar(select(Category.id).where(Category.name == "Books"))
    assert sorted(product_names_in_order(client.get(f"/?category={books_id}"))) == ["Python Pocket Guide", "SQL Workbook"]


@pytest.mark.parametrize("bad", ["abc", "9999"])
def test_invalid_category_is_ignored_with_notice(client, bad):
    response = client.get(f"/?category={bad}")
    assert response.status_code == 200
    assert "all categories are shown" in html(response)
    assert len(product_names_in_order(response)) == 6


def test_sort_by_name_both_directions(client):
    ascending = product_names_in_order(client.get("/?sort=name_asc"))
    assert ascending == sorted(ascending)
    descending = product_names_in_order(client.get("/?sort=name_desc"))
    assert descending == sorted(ascending, reverse=True)


def test_sort_by_price_both_directions(client):
    low_high = product_names_in_order(client.get("/?sort=price_asc"))
    assert low_high[0] == "100% Cotton Mat" and low_high[-1] == "Study Lamp"
    high_low = product_names_in_order(client.get("/?sort=price_desc"))
    assert high_low[0] == "Study Lamp" and high_low[-1] == "100% Cotton Mat"


def test_unknown_sort_falls_back_to_name(client):
    names = product_names_in_order(client.get("/?sort=drop_table"))
    assert names == sorted(names)


def test_search_filter_and_sort_combine(client, database_factory):
    with database_factory() as database:
        tech_id = database.scalar(select(Category.id).where(Category.name == "Technology"))
    response = client.get(f"/?q=usb+OR&category={tech_id}&sort=price_desc")
    # "usb" AND "or" -> only Study Lamp has both in Technology
    assert product_names_in_order(response) == []
    response = client.get(f"/?q=e&category={tech_id}&sort=price_desc")
    assert product_names_in_order(response) == ["Study Lamp", "Wireless Mouse"]
    page = html(response)
    assert 'value="e"' in page and "selected" in page  # choices are kept on the page


# ---------------------------------------------------------------------------
# Shopping cart: BL_15-BL_19 (EV-02, EV-04, EV-05)
# ---------------------------------------------------------------------------
def test_add_selected_quantity(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    response = add(client, pid, 3, follow=True)
    assert "Added 3 items of Desk Plant" in html(response)
    assert cart_data(client) == {str(pid): 3}


def test_add_again_accumulates(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 2)
    add(client, pid, 1)
    assert cart_data(client) == {str(pid): 3}


@pytest.mark.parametrize("bad", ["0", "-2", "abc", "", "2.5", str(MAX_QUANTITY_PER_ITEM + 1)])
def test_add_rejects_invalid_quantity(client, database_factory, bad):
    pid = product_id(database_factory, "Desk Plant")
    response = add(client, pid, bad, follow=True)
    assert f"Enter a quantity from 1 to {MAX_QUANTITY_PER_ITEM}" in html(response)
    assert cart_data(client) == {}


def test_add_over_limit_rejected_and_cart_unchanged(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, MAX_QUANTITY_PER_ITEM - 1)
    response = add(client, pid, 5, follow=True)
    assert "You can add up to 1 more" in html(response)
    assert cart_data(client) == {str(pid): MAX_QUANTITY_PER_ITEM - 1}


@pytest.mark.parametrize("name_or_id", ["Retired Gadget", 99999])
def test_cannot_add_hidden_or_missing_product(client, database_factory, name_or_id):
    pid = name_or_id if isinstance(name_or_id, int) else product_id(database_factory, name_or_id)
    response = add(client, pid, 1, follow=True)
    assert "That product is not available" in html(response)
    assert cart_data(client) == {}


def test_add_redirects_only_to_local_pages(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    csrf = csrf_from(client.get("/"))
    response = client.post(f"/cart/items/{pid}", data={"csrf_token": csrf, "next": "https://evil.example"})
    assert response.headers["location"] == "/"
    response = client.post(f"/cart/items/{pid}", data={"csrf_token": csrf, "next": "/?q=plant"})
    assert response.headers["location"] == "/?q=plant"


def test_increase_decrease_and_set_quantity(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 2)
    csrf = csrf_from(client.get("/cart"))
    client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "increase"})
    assert cart_data(client) == {str(pid): 3}
    client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "decrease"})
    assert cart_data(client) == {str(pid): 2}
    response = client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "set", "quantity": "7"}, follow_redirects=True)
    assert cart_data(client) == {str(pid): 7}
    page = html(response)
    assert "Updated Desk Plant to 7" in page and "$87.50" in page  # total refreshed (BL_18)


def test_quantity_never_drops_below_one(client, database_factory):
    # FR 2.5: the minimum quantity is 1; only the Remove button deletes a line.
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 1)
    csrf = csrf_from(client.get("/cart"))
    response = client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "decrease"}, follow_redirects=True)
    assert cart_data(client) == {str(pid): 1}
    assert "The minimum quantity is 1" in html(response)
    client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "set", "quantity": "0"})
    assert cart_data(client) == {str(pid): 1}


@pytest.mark.parametrize("bad", ["-1", "abc", str(MAX_QUANTITY_PER_ITEM + 1)])
def test_update_rejects_invalid_quantity(client, database_factory, bad):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 2)
    csrf = csrf_from(client.get("/cart"))
    response = client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "set", "quantity": bad}, follow_redirects=True)
    assert "Desk Plant: Enter a quantity" in html(response)  # BL_19
    assert cart_data(client) == {str(pid): 2}


def test_increase_beyond_limit_is_blocked(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, MAX_QUANTITY_PER_ITEM)
    csrf = csrf_from(client.get("/cart"))
    response = client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "increase"}, follow_redirects=True)
    assert f"The limit is {MAX_QUANTITY_PER_ITEM} per item" in html(response)
    assert cart_data(client) == {str(pid): MAX_QUANTITY_PER_ITEM}


def test_update_item_not_in_cart(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    csrf = csrf_from(client.get("/"))
    response = client.post(f"/cart/items/{pid}/update", data={"csrf_token": csrf, "action": "increase"}, follow_redirects=True)
    assert "That item is not in your cart" in html(response)
    assert cart_data(client) == {}


def test_remove_item(client, database_factory):
    plant, lamp = product_id(database_factory, "Desk Plant"), product_id(database_factory, "Study Lamp")
    add(client, plant, 1)
    add(client, lamp, 1)
    csrf = csrf_from(client.get("/cart"))
    response = client.post(f"/cart/items/{plant}/remove", data={"csrf_token": csrf}, follow_redirects=True)
    assert "Removed Desk Plant from your cart" in html(response)
    assert cart_data(client) == {str(lamp): 1}


def test_cart_drops_products_that_became_unavailable(client, database_factory):
    plant, lamp = product_id(database_factory, "Desk Plant"), product_id(database_factory, "Study Lamp")
    add(client, plant, 1)
    add(client, lamp, 2)
    with database_factory() as database:
        database.get(Product, plant).is_active = False
        database.commit()
    page = html(client.get("/cart"))
    assert "no longer available: Desk Plant" in page
    assert cart_data(client) == {str(lamp): 2}


def test_corrupt_session_cart_is_cleaned(client, database_factory):
    lamp = product_id(database_factory, "Study Lamp")
    with client.session_transaction() as saved:
        saved["cart"] = {"x": 1, str(lamp): "2", "5": -3, "6": "abc"}
    response = client.get("/cart")
    assert response.status_code == 200
    assert cart_data(client) == {str(lamp): 2}


def test_cart_survives_admin_login(client, database_factory):
    """EV-05: previously the cart was reset to 0 when logging in."""
    lamp = product_id(database_factory, "Study Lamp")
    add(client, lamp, 2)
    csrf = csrf_from(client.get("/admin/login"))
    client.post("/admin/login", data={"csrf_token": csrf, "username": "admin", "password": "test-password"})
    assert cart_data(client) == {str(lamp): 2}


def test_cart_merge_for_guest_to_customer():
    """Service-level rule ready for Assignment 5 customer login."""
    saved_customer_cart = Cart({"1": 2, "2": 9})
    saved_customer_cart.merge({"1": 1, "2": 5, "3": 4, "bad": 1})
    assert saved_customer_cart.data == {"1": 3, "2": MAX_QUANTITY_PER_ITEM, "3": 4}


def test_cart_service_rejects_inactive_product():
    product = Product(id=1, name="Hidden", price=Decimal("1.00"), is_active=False)
    with pytest.raises(CartError):
        Cart().add(product, 1)


# ---------------------------------------------------------------------------
# Checkout validation: BL_07, BL_08, BL_10, BL_14 (EV-04, EV-06, EV-10)
# ---------------------------------------------------------------------------
def test_checkout_form_has_separate_address_fields(client, database_factory):
    add(client, product_id(database_factory, "Desk Plant"))
    page = html(client.get("/checkout"))
    for field in ("street", "city", "state", "zip_code"):
        assert f'name="{field}"' in page
    assert 'autocomplete="postal-code"' in page


def test_checkout_with_empty_cart_redirects(client):
    response = client.get("/checkout", follow_redirects=True)
    assert "Your cart is empty" in html(response)


@pytest.mark.parametrize(
    "field,value,message",
    [
        ("name", "", "Enter your full name"),
        ("name", "J", "Enter your full name"),
        ("name", "R2D2!", "Use letters"),
        ("email", "not-an-email", "Enter a valid email address"),
        ("street", "Main Street", "house or building number"),
        ("street", "12", "house or building number"),
        ("city", "", "Enter your city"),
        ("city", "48128", "city name using letters"),
        ("state", "ZZ", "Choose a US state"),
        ("state", "", "Choose a US state"),
        ("zip_code", "4812", "5-digit ZIP"),
        ("zip_code", "ABCDE", "5-digit ZIP"),
        ("zip_code", "48128-12", "5-digit ZIP"),
    ],
)
def test_invalid_checkout_shows_field_error_and_saves_nothing(client, database_factory, field, value, message):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 2)
    csrf, token = start_checkout(client)
    response = submit(client, csrf, token, **{field: value})
    page = html(response)
    assert response.status_code == 422
    assert message in page
    assert f'id="{field}-error"' in page  # error shown beside the field (EV-35)
    assert "is-invalid" in page
    assert order_count(database_factory) == 0  # BL_10
    assert cart_data(client) == {str(pid): 2}  # BL_14


def test_invalid_checkout_keeps_what_the_user_typed(client, database_factory):
    add(client, product_id(database_factory, "Desk Plant"))
    csrf, token = start_checkout(client)
    page = html(submit(client, csrf, token, zip_code="bad"))
    assert 'value="4901 Evergreen Rd"' in page and 'value="Dearborn"' in page
    assert '<option value="MI" selected>' in page


def test_checkout_rejects_stale_token(client, database_factory):
    add(client, product_id(database_factory, "Desk Plant"))
    csrf, _ = start_checkout(client)
    response = submit(client, csrf, "forged-token")
    assert response.status_code == 303
    assert order_count(database_factory) == 0


def test_checkout_requires_csrf(client, database_factory):
    add(client, product_id(database_factory, "Desk Plant"))
    _, token = start_checkout(client)
    response = client.post("/checkout", data={**VALID_ADDRESS, "checkout_token": token})
    assert response.status_code == 400
    assert order_count(database_factory) == 0


def test_checkout_form_normalises_values():
    form = CheckoutForm(**{**VALID_ADDRESS, "street": "  4901   Evergreen Rd ", "zip_code": "48128-1491"})
    assert form.email == "student@example.edu"
    assert form.state == "MI"
    assert form.street == "4901 Evergreen Rd"
    assert form.formatted_address() == "4901 Evergreen Rd\nDearborn, MI 48128-1491"


def test_friendly_errors_returns_one_message_per_field():
    with pytest.raises(ValidationError) as caught:
        CheckoutForm(name="", email="x", street="", city="", state="", zip_code="")
    errors = friendly_errors(caught.value)
    assert set(errors) == {"name", "email", "street", "city", "state", "zip_code"}
    assert all(not message.startswith("Value error") for message in errors.values())


# ---------------------------------------------------------------------------
# Order creation & consistency: BL_09, BL_11, BL_12, BL_13 (EV-07-EV-10)
# ---------------------------------------------------------------------------
def test_successful_checkout_creates_order_and_items(client, database_factory):
    plant, lamp = product_id(database_factory, "Desk Plant"), product_id(database_factory, "Study Lamp")
    add(client, plant, 2)
    add(client, lamp, 1)
    csrf, token = start_checkout(client)
    response = submit(client, csrf, token)
    assert response.status_code == 303
    with database_factory() as database:
        order = database.scalar(select(Order))
        assert order.total == Decimal("52.00")
        assert order.email == "student@example.edu"
        assert order.address == "4901 Evergreen Rd\nDearborn, MI 48128"
        assert order.checkout_token == token
        items = {item.product_name: (item.quantity, item.price_at_purchase) for item in order.items}
        assert items == {"Desk Plant": (2, Decimal("12.50")), "Study Lamp": (1, Decimal("27.00"))}
        assert sum(item.line_total for item in order.items) == order.total
    assert cart_data(client) == {}  # BL_12


def test_order_uses_current_database_price(client, database_factory):
    plant = product_id(database_factory, "Desk Plant")
    add(client, plant, 1)
    csrf, token = start_checkout(client)
    with database_factory() as database:
        database.get(Product, plant).price = Decimal("15.00")
        database.commit()
    submit(client, csrf, token)
    with database_factory() as database:
        assert database.scalar(select(Order.total)) == Decimal("15.00")


def test_unavailable_item_at_checkout_blocks_order(client, database_factory):
    """BL_09: availability is checked before the order is written."""
    plant, lamp = product_id(database_factory, "Desk Plant"), product_id(database_factory, "Study Lamp")
    add(client, plant, 1)
    add(client, lamp, 1)
    csrf, token = start_checkout(client)
    with database_factory() as database:
        database.get(Product, plant).is_active = False
        database.commit()
    response = submit(client, csrf, token)
    assert order_count(database_factory) == 0
    assert cart_data(client) == {str(lamp): 1}  # rest of the cart preserved
    page = html(client.get(response.headers["location"]))
    assert "Desk Plant" in page and "no longer available" in page


def test_database_failure_rolls_back_and_keeps_cart(client, database_factory, monkeypatch):
    plant = product_id(database_factory, "Desk Plant")
    add(client, plant, 2)
    csrf, token = start_checkout(client)

    original_commit = main_module.SessionLocal.class_.commit

    def failing_commit(self):
        raise SQLAlchemyError("disk full")

    monkeypatch.setattr(main_module.SessionLocal.class_, "commit", failing_commit)
    response = submit(client, csrf, token)
    monkeypatch.setattr(main_module.SessionLocal.class_, "commit", original_commit)

    assert response.status_code == 409
    assert "couldn&#39;t save your order" in html(response) or "couldn't save your order" in html(response)
    assert order_count(database_factory) == 0
    with database_factory() as database:
        assert database.scalar(select(func.count(OrderItem.id))) == 0  # no partial order items
    assert cart_data(client) == {str(plant): 2}


def test_resubmitting_same_checkout_does_not_duplicate(client, database_factory):
    """BL_10 / EV-10: refresh, back button or double click."""
    add(client, product_id(database_factory, "Desk Plant"), 1)
    csrf, token = start_checkout(client)
    first = submit(client, csrf, token)
    second = submit(client, csrf, token)
    assert order_count(database_factory) == 1
    assert first.headers["location"] == second.headers["location"]
    assert "already placed" in html(client.get(second.headers["location"]))


def test_new_checkout_after_order_gets_new_token(client, database_factory):
    pid = product_id(database_factory, "Desk Plant")
    add(client, pid, 1)
    csrf, first_token = start_checkout(client)
    submit(client, csrf, first_token)
    add(client, pid, 1)
    _, second_token = start_checkout(client)
    assert second_token != first_token
    submit(client, csrf, second_token)
    assert order_count(database_factory) == 2


def test_confirmation_shows_order_details(client, database_factory):
    """BL_13 / EV-09."""
    add(client, product_id(database_factory, "Desk Plant"), 2)
    add(client, product_id(database_factory, "Study Lamp"), 1)
    csrf, token = start_checkout(client)
    page = html(client.get(submit(client, csrf, token).headers["location"]))
    for expected in ("Order received", "Desk Plant", "Study Lamp", "$25.00", "$52.00",
                     "student@example.edu", "Dearborn, MI 48128", "Placed", "3 items"):
        assert expected in page


def test_confirmation_is_private_to_the_ordering_session(client, database_factory):
    add(client, product_id(database_factory, "Desk Plant"), 1)
    csrf, token = start_checkout(client)
    location = submit(client, csrf, token).headers["location"]
    with main_module.app.test_client() as stranger:
        assert stranger.get(location).status_code == 404


def test_ensure_schema_upgrades_old_orders_table(tmp_path):
    from sqlalchemy import inspect, text

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_name VARCHAR(120) NOT NULL, "
            "email VARCHAR(200) NOT NULL, address TEXT NOT NULL, total NUMERIC(10,2) NOT NULL, "
            "status VARCHAR(40) NOT NULL, created_at DATETIME)"
        ))
    ensure_schema(engine)
    ensure_schema(engine)  # idempotent
    assert "checkout_token" in {c["name"] for c in inspect(engine).get_columns("orders")}
    engine.dispose()


# ---------------------------------------------------------------------------
# User experience: EV-33-EV-36
# ---------------------------------------------------------------------------
def test_navigation_is_responsive_and_marks_current_page(client):
    page = html(client.get("/"))
    assert 'class="navbar-toggler"' in page and 'name="viewport"' in page
    assert 'aria-current="page" href="/"' in page
    cart_page = html(client.get("/cart"))
    assert 'aria-current="page" href="/cart"' in cart_page


def test_flash_messages_are_dismissible_and_announced(client, database_factory):
    page = html(add(client, product_id(database_factory, "Desk Plant"), 1, follow=True))
    assert "alert-dismissible" in page and 'aria-live="polite"' in page
def test_bang_search(client):
    assert product_names_in_order(client.get("/?q=!")) == []

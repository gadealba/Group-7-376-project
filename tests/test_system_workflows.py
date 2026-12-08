"""System tests: 28 user scenarios (five complete workflows + 23 everyday actions), driven through the rendered pages.

The Browser helper only follows links and submits forms that exist on the page,
so a missing link, field or button fails exactly where a real user would get stuck.

1. Login and logout (admin)    - customer accounts are not built yet, so the admin login is used
2. Browse, search, filter, sort
3. Add, update, and remove cart items
4. Check out and verify the order
5. View the order confirmation (order details) - order history is not built yet

Tests 6-28 are single everyday actions: browsing (6-12), cart (13-20), checkout (21-26), admin (27-28).
"""

# Self-contained: the helpers and fixtures this file needs are included below,
# so it runs on its own (no conftest.py or support.py required).
import html as html_lib
import re
import time
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import mini_shop.main as main_module
from mini_shop.database import Base
from mini_shop.models import Admin, Category, Order, OrderItem, Product
from mini_shop.schemas import MAX_QUANTITY_PER_ITEM


def trace(*ids):
    """Label a test with the requirement / use case it verifies (documentation only)."""
    return lambda function: function


# ===========================================================================
# Helpers: sample data and a simulated shopper (Browser)
# ===========================================================================
ADMIN_USER = "admin"
ADMIN_PASSWORD = "test-password"

VALID_CHECKOUT = {
    "name": "Student Tester",
    "email": "student@example.edu",
    "street": "4901 Evergreen Rd",
    "city": "Dearborn",
    "state": "MI",
    "zip_code": "48128",
}

SAMPLE_PRODUCTS = [
    # name, description, price, category, active, image_url
    ("Python Pocket Guide", "Compact Python reference.", "18.99", "Books", True, ""),
    ("SQL Workbook", "Practice joins and indexes.", "24.75", "Books", True, ""),
    ("Desk Plant", "Low-maintenance plant.", "12.50", "Home", True, "https://img.example/plant.png"),
    ("Study Lamp", "USB-C lamp, three brightness levels.", "27.00", "Technology", True, ""),
    ("Wireless Mouse", "Quiet rechargeable mouse.", "21.49", "Technology", True, ""),
    ("Retired Gadget", "Hidden lamp product.", "5.00", "Technology", False, ""),
    ("100% Cotton Mat", "Literal percent in name.", "8.00", "Home", True, ""),
]
ACTIVE_COUNT = sum(1 for p in SAMPLE_PRODUCTS if p[4])


def seed(factory, products=SAMPLE_PRODUCTS):
    with factory() as database:
        categories = {}
        for _, _, _, category_name, _, _ in products:
            if category_name not in categories:
                categories[category_name] = Category(name=category_name)
                database.add(categories[category_name])
        database.flush()
        for name, description, price, category_name, active, image in products:
            database.add(Product(name=name, description=description, price=price, image_url=image,
                                 category=categories[category_name], is_active=active))
        admin = Admin(username=ADMIN_USER)
        admin.set_password(ADMIN_PASSWORD)
        database.add(admin)
        database.commit()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
INLINE_TAGS = r"strong|em|b|i|span|a|small|code|label|u|mark"


def visible_text(markup):
    """Text a reader sees: inline tags join their text, block tags separate it."""
    markup = re.sub(r"<(script|style|title)\b.*?</\1>", " ", markup, flags=re.S | re.I)
    markup = re.sub(rf"</?(?:{INLINE_TAGS})\b[^>]*>", "", markup, flags=re.I)
    markup = re.sub(r"<[^>]+>", " ", markup)
    return " ".join(html_lib.unescape(markup).split())


def html(response):
    return response.get_data(as_text=True)


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html(response))
    assert match is not None, "page has no CSRF token"
    return match.group(1)


def checkout_token_from(response):
    match = re.search(r'name="checkout_token" value="([^"]+)"', html(response))
    assert match is not None, "page has no checkout token"
    return match.group(1)


def product_id(factory, name):
    with factory() as database:
        return database.scalar(select(Product.id).where(Product.name == name))


def category_id(factory, name):
    with factory() as database:
        return database.scalar(select(Category.id).where(Category.name == name))


def product_names_in_order(response):
    return re.findall(r'<h2 class="h5 mt-1"><a[^>]*>([^<]+)</a>', html(response))


def cart_data(test_client):
    with test_client.session_transaction() as saved:
        return dict(saved.get("cart", {}))


def order_count(factory):
    with factory() as database:
        return database.scalar(select(func.count(Order.id)))


def add(test_client, pid, quantity=1, follow=False):
    csrf = csrf_from(test_client.get("/"))
    return test_client.post(f"/cart/items/{pid}", data={"csrf_token": csrf, "quantity": quantity},
                            follow_redirects=follow)


def start_checkout(test_client):
    page = test_client.get("/checkout")
    return csrf_from(page), checkout_token_from(page)


def submit_checkout(test_client, csrf, token, **overrides):
    data = {**VALID_CHECKOUT, **overrides, "csrf_token": csrf, "checkout_token": token}
    return test_client.post("/checkout", data=data)


# ---------------------------------------------------------------------------
# Browser: drives the app only through what is on the rendered page
# ---------------------------------------------------------------------------
class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.links = [], []
        self._form = self._select = self._textarea = self._link = None
        self.title, self._in_title = "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": a.get("method", "get").lower(),
                          "fields": {}, "options": {}, "buttons": [], "attrs": {}, "text": []}
            self.forms.append(self._form)
        elif tag == "a" and a.get("href"):
            self._link = {"href": a["href"], "text": []}
            self.links.append(self._link)
        if self._form is None:
            return
        if tag == "input":
            kind, name = a.get("type", "text"), a.get("name")
            if name:
                self._form["attrs"][name] = a
            if kind in ("submit", "button"):
                self._form["buttons"].append(a)
            elif kind == "checkbox":
                if name and "checked" in a:
                    self._form["fields"][name] = a.get("value", "on")
                elif name:
                    self._form["fields"].setdefault(name, None)
                    self._form["options"].setdefault(name, ["on"])
            elif name:
                self._form["fields"][name] = a.get("value", "")
        elif tag == "select" and a.get("name"):
            self._select = a["name"]
            self._form["attrs"][self._select] = a
            self._form["fields"].setdefault(self._select, None)
            self._form["options"][self._select] = []
        elif tag == "option" and self._select:
            value = a.get("value", "")
            self._form["options"][self._select].append(value)
            if "selected" in a or self._form["fields"][self._select] is None:
                self._form["fields"][self._select] = value
        elif tag == "textarea" and a.get("name"):
            self._textarea = a["name"]
            self._form["attrs"][self._textarea] = a
            self._form["fields"][self._textarea] = ""
        elif tag == "button":
            self._form["buttons"].append({**a, "disabled": "disabled" in a})

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "form":
            self._form = None
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._textarea = None
        elif tag == "a":
            self._link = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._textarea and self._form is not None:
            self._form["fields"][self._textarea] += data
        if self._link is not None:
            self._link["text"].append(data)
        if self._form is not None:
            self._form["text"].append(data)


class Page:
    def __init__(self, response, url):
        self.response = response
        self.url = url
        self.status = response.status_code
        self.html = response.get_data(as_text=True)
        parser = _FormParser()
        parser.feed(self.html)
        self.forms = parser.forms
        self.links = [{"href": l["href"], "text": " ".join("".join(l["text"]).split())} for l in parser.links]
        self.title = parser.title.strip()
        self.text = visible_text(self.html)

    def __contains__(self, text):
        return text in self.text

    def form(self, action=None, containing=None):
        """Find a form by its action path and/or the visible text inside it."""
        matches = [
            f for f in self.forms
            if (action is None or f["action"] == action)
            and (containing is None or containing in " ".join("".join(f["text"]).split()))
        ]
        assert matches, f"no form action={action!r} containing={containing!r} on {self.url}"
        return matches[0]

    def link(self, text):
        for link in self.links:
            if link["text"] == text or link["text"].startswith(text):
                return link["href"]
        raise AssertionError(f"no link {text!r} on {self.url}; links: {[l['text'] for l in self.links]}")

    def product_names(self):
        return re.findall(r'<h2 class="h5 mt-1"><a[^>]*>([^<]+)</a>', self.html)

    def alerts(self):
        return [visible_text(m) for m in re.findall(r'<div class="alert[^"]*"[^>]*>(.*?)</div>', self.html, re.S)]

    def cart_row(self, product_name):
        for block in re.findall(r'<li class="list-group-item py-3">.*?</li>', self.html, re.S):
            if f">{product_name}</a>" in block:
                return block
        raise AssertionError(f"{product_name} is not a line in the cart on {self.url}")

    def cart_form(self, product_name, kind):
        """kind: increase | decrease | set | remove — the form in that product's cart line."""
        block = self.cart_row(product_name)
        for action in re.findall(r'action="(/cart/items/\d+/(?:update|remove))"', block):
            for form in self.forms:
                if form["action"] != action:
                    continue
                if kind == "remove" and action.endswith("/remove"):
                    return form
                if kind != "remove" and form["fields"].get("action") == kind and action.endswith("/update"):
                    return form
        raise AssertionError(f"no {kind!r} form for {product_name}")

    def table_row(self, text):
        for block in re.findall(r"<tr>.*?</tr>", self.html, re.S):
            if text in block:
                return block
        raise AssertionError(f"no table row with {text!r}")


class Browser:
    """A simulated shopper. Follows redirects, links and forms like a real browser would."""

    def __init__(self, test_client):
        self.client = test_client
        self.page = None
        self.timings = []

    def _load(self, response, url):
        hops = 0
        while response.status_code in (301, 302, 303, 307, 308):
            hops += 1
            assert hops < 10, "redirect loop"
            url = response.headers["location"]
            response = self.client.get(url)
        self.page = Page(response, url)
        return self.page

    def visit(self, url):
        start = time.perf_counter()
        page = self._load(self.client.get(url), url)
        self.timings.append((url, time.perf_counter() - start))
        return page

    def click(self, link_text):
        return self.visit(self.page.link(link_text))

    def submit(self, form, **values):
        """Fill the named fields (they must exist on the form) and submit it."""
        data = {k: v for k, v in form["fields"].items() if v is not None}
        for name, value in values.items():
            assert name in form["fields"] or name in form["options"], (
                f"form {form['action']!r} has no field {name!r}; fields: {sorted(form['fields'])}")
            options = form["options"].get(name)
            if options and value is not None and value not in options:
                raise AssertionError(f"{value!r} is not an option of {name!r}: {options}")
            if value is None:
                data.pop(name, None)
            else:
                data[name] = value
        buttons = [b for b in form["buttons"] if b.get("type", "submit") == "submit"]
        assert not buttons or not all(b.get("disabled") for b in buttons), "submit button is disabled"
        action = form["action"] or urlsplit(self.page.url).path
        start = time.perf_counter()
        if form["method"] == "get":
            url = action + ("?" + urlencode(data) if data else "")
            response = self.client.get(url)
        else:
            url = action
            response = self.client.post(action, data=data)
        page = self._load(response, url)
        self.timings.append((f"{form['method'].upper()} {action}", time.perf_counter() - start))
        return page

    def resubmit(self, action, data):
        """Re-send a POST exactly as before (refresh / back button / double click)."""
        return self._load(self.client.post(action, data=data), action)


# ===========================================================================
# Fixtures
# ===========================================================================
def _make_database(tmp_path, name, products=None):
    engine = create_engine(f"sqlite:///{tmp_path / name}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    seed(factory) if products is None else seed(factory, products)
    return engine, factory


@pytest.fixture()
def database_factory(tmp_path):
    engine, factory = _make_database(tmp_path, "shop.db")
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def app(database_factory, monkeypatch):
    monkeypatch.setattr(main_module, "SessionLocal", database_factory)
    main_module.app.config.update(TESTING=True, SECRET_KEY="test-secret-key", PROPAGATE_EXCEPTIONS=None)
    return main_module.app


@pytest.fixture()
def client(app):
    with app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def browser(app):
    # No "with" block: several shoppers can be active at once without sharing a request context.
    return Browser(app.test_client())


@pytest.fixture()
def second_browser(app):
    return Browser(app.test_client())


def orders_in_db(factory):
    with factory() as database:
        return database.scalars(select(Order).order_by(Order.id)).all()


def put_in_cart(browser, product, quantity="1"):
    """Open the product page and add it to the cart with the quantity box."""
    browser.visit("/")
    page = browser.click(product)
    return browser.submit(page.form(containing="Add to cart"), quantity=quantity)


def open_checkout(browser):
    browser.click("Cart")
    return browser.click("Go to checkout")


def admin_login(browser):
    page = browser.visit("/admin/login")
    return browser.submit(page.form(), username=ADMIN_USER, password=ADMIN_PASSWORD)


# ===========================================================================
# 1. Login and logout
# ===========================================================================
@trace("WF-01", "FR 3.1", "FR 3.2", "FR 2.8", "UC-13", "UC-16")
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
@trace("WF-01", "UC-01", "UC-02", "UC-03", "UC-04", "FR 1.1", "FR 1.2", "FR 1.7", "FR 1.8", "NFR 1.2")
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
@trace("WF-02", "UC-05", "FR 2.1", "FR 2.2", "FR 2.4", "FR 2.5", "NFR 1.2", "NFR 2.2")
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
    for bad in ("0", "-1", "abc", str(MAX_QUANTITY_PER_ITEM + 1)):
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
@trace("WF-03", "UC-06", "UC-07", "FR 2.3", "FR 2.7", "FR 2.9", "NFR 2.1")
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
@trace("WF-05", "UC-07", "UC-15", "FR 2.9")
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


# ===========================================================================
# 6-12. Browsing
# ===========================================================================
@trace("UC-01", "FR 1.1")
def test_06_home_page_lists_active_products_only(browser):
    page = browser.visit("/")
    assert page.status == 200
    assert len(page.product_names()) == ACTIVE_COUNT and "Retired Gadget" not in page.product_names()


@trace("UC-01", "FR 1.1")
def test_07_product_page_shows_price_and_description(browser):
    browser.visit("/")
    page = browser.click("Study Lamp")
    assert page.status == 200 and "$27.00" in page and "USB-C lamp, three brightness levels." in page


@trace("UC-01", "NFR 1.2")
def test_08_unknown_product_shows_friendly_not_found(browser):
    page = browser.visit("/products/99999")
    assert page.status == 404 and "Products" in page


@trace("UC-02", "FR 1.2")
def test_09_search_finds_matching_product_ignoring_case(browser):
    page = browser.visit("/")
    page = browser.submit(page.form(action="/"), q="WIRELESS")
    assert page.product_names() == ["Wireless Mouse"]


@trace("UC-02", "NFR 1.2")
def test_10_search_with_no_match_says_so(browser):
    page = browser.submit(browser.visit("/").form(action="/"), q="unicorn")
    assert page.product_names() == [] and "No products match your search" in page


@trace("UC-03", "FR 1.2")
def test_11_category_filter_shows_only_that_category(browser):
    form = browser.visit("/").form(action="/")
    page = browser.submit(form, category=[v for v in form["options"]["category"] if v][0])
    assert sorted(page.product_names()) == ["Python Pocket Guide", "SQL Workbook"]


@trace("UC-04", "FR 1.7")
def test_12_sort_by_price_low_to_high(browser):
    page = browser.submit(browser.visit("/").form(action="/"), sort="price_asc")
    assert page.product_names()[0] == "100% Cotton Mat" and page.product_names()[-1] == "Study Lamp"


# ===========================================================================
# 13-20. Shopping cart
# ===========================================================================
@trace("UC-05", "FR 2.1")
def test_13_add_to_cart_with_chosen_quantity(browser):
    page = put_in_cart(browser, "Desk Plant", "3")
    assert "Added 3 items of Desk Plant to your cart." in page.alerts()
    assert "Total (3 items): $37.50" in browser.click("Cart")


@trace("UC-05", "FR 2.1", "FR 2.4")
def test_14_adding_the_same_product_twice_adds_up(browser):
    put_in_cart(browser, "Desk Plant", "2")
    put_in_cart(browser, "Desk Plant", "1")
    assert "Total (3 items): $37.50" in browser.click("Cart")


@trace("UC-05", "FR 2.4")
def test_15_plus_button_adds_one(browser):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.submit(browser.click("Cart").cart_form("Desk Plant", "increase"))
    assert "Updated Desk Plant to 2." in page.alerts() and "$25.00" in page


@trace("UC-05", "FR 2.5", "DEF-10")
def test_16_minus_button_stops_at_one(browser):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.click("Cart")
    with pytest.raises(AssertionError, match="disabled"):
        browser.submit(page.cart_form("Desk Plant", "decrease"))
    assert "Total (1 item): $12.50" in browser.visit("/cart")


@trace("UC-05", "FR 2.5")
def test_17_remove_item_empties_the_cart(browser):
    put_in_cart(browser, "Desk Plant", "2")
    page = browser.submit(browser.click("Cart").cart_form("Desk Plant", "remove"))
    assert "Removed Desk Plant from your cart." in page.alerts() and "Your cart is empty" in page


@trace("UC-05", "NFR 1.2")
def test_18_quantity_over_the_limit_is_refused(browser):
    put_in_cart(browser, "Desk Plant", "2")
    page = browser.submit(browser.click("Cart").cart_form("Desk Plant", "set"), quantity=str(MAX_QUANTITY_PER_ITEM + 1))
    assert page.alerts() and "Total (2 items): $25.00" in page


@trace("UC-05", "FR 2.2")
def test_19_cart_total_adds_up_several_products(browser):
    put_in_cart(browser, "Desk Plant", "2")
    put_in_cart(browser, "Study Lamp", "1")
    page = browser.click("Cart")
    assert "$25.00" in page and "$27.00" in page and "Total (3 items): $52.00" in page


@trace("UC-06", "NFR 1.2")
def test_20_checkout_with_empty_cart_is_blocked(browser):
    browser.visit("/")
    page = browser.visit("/checkout")
    assert page.url == "/cart" and "Your cart is empty. Add a product before checking out." in page.alerts()


# ===========================================================================
# 21-26. Checkout
# ===========================================================================
@trace("UC-06", "FR 2.10", "FR 2.7")
def test_21_missing_name_shows_error_and_keeps_cart(browser, database_factory):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.submit(open_checkout(browser).form(action="/checkout"), **{**VALID_CHECKOUT, "name": ""})
    assert page.status == 422 and "Enter your full name" in page
    assert orders_in_db(database_factory) == [] and "Desk Plant" in browser.visit("/cart")


@trace("UC-06", "FR 2.10")
def test_22_invalid_email_is_explained(browser):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.submit(open_checkout(browser).form(action="/checkout"), **{**VALID_CHECKOUT, "email": "not-an-email"})
    assert page.status == 422 and "Enter a valid email address" in page


@trace("UC-06", "FR 2.7", "DEF-02")
def test_23_zip_code_must_be_five_digits(browser):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.submit(open_checkout(browser).form(action="/checkout"), **{**VALID_CHECKOUT, "zip_code": "4812"})
    assert page.status == 422 and "5-digit ZIP" in page


@trace("UC-06", "FR 2.7", "DEF-02")
def test_24_street_needs_a_house_number(browser):
    put_in_cart(browser, "Desk Plant", "1")
    page = browser.submit(open_checkout(browser).form(action="/checkout"), **{**VALID_CHECKOUT, "street": "Evergreen Road"})
    assert page.status == 422 and "house or building number" in page


@trace("UC-06", "NFR 2.1", "DEF-09")
def test_25_double_submit_creates_only_one_order(browser, database_factory):
    put_in_cart(browser, "Desk Plant", "1")
    form = open_checkout(browser).form(action="/checkout")
    browser.submit(form, **VALID_CHECKOUT)
    browser.resubmit("/checkout", {**form["fields"], **VALID_CHECKOUT})
    assert len(orders_in_db(database_factory)) == 1


@trace("UC-06", "UC-07", "FR 2.9")
def test_26_confirmation_shows_order_number_and_total(browser):
    put_in_cart(browser, "Study Lamp", "2")
    page = browser.submit(open_checkout(browser).form(action="/checkout"), **VALID_CHECKOUT)
    assert page.title.startswith("Order #") and "Order received" in page and "$54.00" in page


# ===========================================================================
# 27-28. Admin catalog changes
# ===========================================================================
@trace("UC-16", "FR 1.3")
def test_27_admin_adds_product_and_shoppers_see_it(browser, second_browser):
    page = admin_login(browser)
    page = browser.click("Add product")
    category = [v for v in page.form(containing="Name")["options"]["category_id"] if v][0]
    page = browser.submit(page.form(containing="Name"), name="Camping Lantern", description="Rechargeable LED lantern.",
                          price="34.50", category_id=category)
    assert "Product created." in page.alerts()
    shop = second_browser.visit("/?q=lantern")
    assert shop.product_names() == ["Camping Lantern"] and "$34.50" in shop


@trace("UC-16", "FR 1.4")
def test_28_admin_hides_product_and_it_leaves_the_catalog(browser, second_browser):
    admin_login(browser)
    page = browser.visit("/admin")
    edit_url = re.search(r'href="(/admin/products/\d+/edit)"', page.table_row("Study Lamp")).group(1)
    form = browser.visit(edit_url).form(containing="Name")
    page = browser.submit(form, is_active=None)
    assert "Product updated." in page.alerts()
    assert "Study Lamp" not in second_browser.visit("/").product_names()

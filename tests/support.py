"""Helpers shared by every test level: sample data, request helpers, and Browser."""

import html as html_lib
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit

from sqlalchemy import func, select

from mini_shop.models import Admin, Category, Order, Product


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

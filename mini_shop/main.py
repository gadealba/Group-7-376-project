"""Flask routes for the server-rendered customer and admin pages.

Assignment 4 (Task 2) - core modifications to the inherited system. Routes are
kept thin; the rules live in mini_shop/services/ (catalog, cart, checkout) and
form validation lives in mini_shop/schemas.py.
"""

import os
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    flash,
    g,
    get_flashed_messages,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from pydantic import ValidationError
from sqlalchemy import select

from .database import SessionLocal
from .models import Admin, Category, Order, Product
from .schemas import (
    MAX_QUANTITY_PER_ITEM,
    SORT_OPTIONS,
    US_STATES,
    AddToCartForm,
    CheckoutForm,
    ProductForm,
    UpdateCartForm,
    friendly_errors,
)
from .services import catalog as catalog_service
from .services import checkout as checkout_service
from .services.cart import Cart, CartError


app = Flask(
    __name__,
    template_folder="../templates",
    static_folder="../static",
)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY", "dev-only-change-me"),
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False,  # Change to True when deployed with HTTPS.
)


def get_db():
    """Open one database session for the current web request."""
    if "database" not in g:
        g.database = SessionLocal()
    return g.database


@app.teardown_appcontext
def close_db(error=None):
    database = g.pop("database", None)
    if database is not None:
        database.close()


@app.before_request
def prepare_session():
    session.permanent = True
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)


@app.context_processor
def shared_page_values():
    messages = [
        {"category": category, "text": text}
        for category, text in get_flashed_messages(with_categories=True)
    ]
    return {
        "csrf_token": session.get("csrf_token", ""),
        "messages": messages,
        "cart_count": load_cart().item_count,
        "current_admin": session.get("admin_username"),
        "max_quantity": MAX_QUANTITY_PER_ITEM,
    }


def check_csrf():
    saved_token = session.get("csrf_token", "")
    submitted_token = request.form.get("csrf_token", "")
    if not saved_token or not secrets.compare_digest(saved_token, submitted_token):
        abort(400, description="Invalid form security token")


def require_admin():
    if "admin_id" not in session:
        flash("Please log in as an administrator.", "danger")
        return redirect(url_for("admin_login"), code=303)
    return None


def find_or_404(model, item_id):
    item = get_db().get(model, item_id)
    if item is None:
        abort(404)
    return item


def safe_next_url(default_endpoint="catalog"):
    """Only follow redirects back to pages on this site."""
    target = request.form.get("next", "") or ""
    parsed = urlparse(target)
    if target.startswith("/") and not target.startswith("//") and not parsed.netloc:
        return target
    return url_for(default_endpoint)


# ---------------------------------------------------------------------------
# Cart storage. Guest carts live in the session; see services/cart.py for how
# registered-customer carts plug in during Assignment 5.
# ---------------------------------------------------------------------------
def load_cart() -> Cart:
    return Cart(session.get("cart", {}))


def save_cart(cart: Cart):
    session["cart"] = cart.data


def load_cart_view():
    """Validate the cart against the database and tell the shopper about removals."""
    raw = session.get("cart", {})
    cart = Cart(raw)
    view = cart.view(get_db())
    if cart.data != raw:
        save_cart(cart)  # store the cleaned/validated cart
    if view.removed:
        flash(
            "Removed from your cart because it is no longer available: " + ", ".join(view.removed) + ".",
            "warning",
        )
    return cart, view


def parse_quantity(schema, default=None):
    raw = request.form.get("quantity", default)
    try:
        return schema(quantity=raw).quantity, None
    except ValidationError as error:
        return None, friendly_errors(error)["quantity"]


@app.route("/api/health")
def health_check():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Catalog (BL_01-BL_06)
# ---------------------------------------------------------------------------
@app.route("/")
def catalog():
    query, notices = catalog_service.parse_query(request.args)
    result = catalog_service.search_products(get_db(), query, notices)
    return render_template(
        "catalog.html",
        products=result.products,
        result=result,
        query=result.query,
        categories=catalog_service.list_categories(get_db()),
        sort_options=SORT_OPTIONS,
    )


@app.route("/products/<int:product_id>")
def product_detail(product_id):
    product = find_or_404(Product, product_id)
    if not product.is_active:
        abort(404)
    return render_template(
        "product_detail.html",
        product=product,
        in_cart=load_cart().quantity_of(product.id),
    )


# ---------------------------------------------------------------------------
# Cart (BL_15-BL_19)
# ---------------------------------------------------------------------------
@app.route("/cart/items/<int:product_id>", methods=["POST"])
def add_to_cart(product_id):
    check_csrf()
    next_url = safe_next_url()
    product = get_db().get(Product, product_id)
    if product is None or not product.is_active:
        flash("That product is not available.", "danger")
        return redirect(next_url, code=303)

    quantity, error = parse_quantity(AddToCartForm, default="1")
    if error:
        flash(error, "danger")
        return redirect(next_url, code=303)

    cart = load_cart()
    try:
        cart.add(product, quantity)
    except CartError as cart_error:
        flash(str(cart_error), "danger")
        return redirect(next_url, code=303)
    save_cart(cart)
    item_word = "item" if quantity == 1 else "items"
    flash(f"Added {quantity} {item_word} of {product.name} to your cart.", "success")
    return redirect(next_url, code=303)


@app.route("/cart")
def view_cart():
    _, view = load_cart_view()
    return render_template("cart.html", rows=view.rows, total=view.total, view=view)


@app.route("/cart/items/<int:product_id>/update", methods=["POST"])
def update_cart_item(product_id):
    check_csrf()
    cart = load_cart()
    if not cart.quantity_of(product_id):
        flash("That item is not in your cart.", "warning")
        return redirect(url_for("view_cart"), code=303)
    product = get_db().get(Product, product_id)
    if product is None:
        cart.remove(product_id)
        save_cart(cart)
        flash("That item is no longer sold and was removed from your cart.", "warning")
        return redirect(url_for("view_cart"), code=303)

    action = request.form.get("action", "set")
    current = cart.quantity_of(product_id)
    if action == "increase":
        quantity = current + 1
        if quantity > MAX_QUANTITY_PER_ITEM:
            flash(f"The limit is {MAX_QUANTITY_PER_ITEM} per item.", "warning")
            return redirect(url_for("view_cart"), code=303)
    elif action == "decrease":
        quantity = current - 1
    else:
        quantity, error = parse_quantity(UpdateCartForm)
        if error:
            flash(f"{product.name}: {error} Use 0 to remove it.", "danger")
            return redirect(url_for("view_cart"), code=303)

    try:
        new_quantity = cart.set_quantity(product, quantity)
    except CartError as cart_error:
        save_cart(cart)
        flash(str(cart_error), "danger")
        return redirect(url_for("view_cart"), code=303)
    save_cart(cart)
    if new_quantity == 0:
        flash(f"Removed {product.name} from your cart.", "success")
    else:
        flash(f"Updated {product.name} to {new_quantity}.", "success")
    return redirect(url_for("view_cart"), code=303)


@app.route("/cart/items/<int:product_id>/remove", methods=["POST"])
def remove_from_cart(product_id):
    check_csrf()
    cart = load_cart()
    product = get_db().get(Product, product_id)
    if cart.remove(product_id):
        save_cart(cart)
        name = product.name if product else "The item"
        flash(f"Removed {name} from your cart.", "success")
    else:
        flash("That item was already removed from your cart.", "info")
    return redirect(url_for("view_cart"), code=303)


# ---------------------------------------------------------------------------
# Checkout and orders (BL_07-BL_14)
# ---------------------------------------------------------------------------
CHECKOUT_FIELDS = ("name", "email", "street", "city", "state", "zip_code")


def render_checkout(view, values=None, errors=None, status=200):
    return (
        render_template(
            "checkout.html",
            rows=view.rows,
            total=view.total,
            form=values or {},
            errors=errors or {},
            states=US_STATES,
            checkout_token=checkout_service.get_or_create_token(session),
        ),
        status,
    )


@app.route("/checkout")
def checkout_page():
    _, view = load_cart_view()
    if view.is_empty:
        flash("Your cart is empty. Add a product before checking out.", "warning")
        return redirect(url_for("view_cart"), code=303)
    return render_checkout(view)


@app.route("/checkout", methods=["POST"])
def submit_checkout():
    check_csrf()
    database = get_db()
    submitted_token = request.form.get("checkout_token", "")

    # A resubmitted form (refresh, back button, double click) finds the order it
    # already created instead of creating another one.
    already_placed = checkout_service.find_order_by_token(database, submitted_token)
    if already_placed is not None:
        checkout_service.remember_order(session, already_placed.id)
        flash(f"Order #{already_placed.id} was already placed. It was not placed twice.", "info")
        return redirect(url_for("order_confirmation", order_id=already_placed.id), code=303)

    session_token = session.get(checkout_service.SESSION_TOKEN_KEY, "")
    if not session_token or not secrets.compare_digest(session_token, submitted_token):
        flash("Your checkout page was out of date. Review your order and place it again.", "warning")
        return redirect(url_for("checkout_page"), code=303)

    cart, view = load_cart_view()
    if view.removed:
        # Availability changed since the shopper saw the summary (BL_09): no order
        # is created; the rest of the cart is kept so they can review it.
        return redirect(url_for("view_cart"), code=303)
    if view.is_empty:
        flash("Your cart is empty. Add a product before checking out.", "warning")
        return redirect(url_for("view_cart"), code=303)

    values = {field: request.form.get(field, "") for field in CHECKOUT_FIELDS}
    try:
        form = CheckoutForm(**values)
    except ValidationError as error:
        # Invalid input: nothing is written and the cart is preserved (BL_10, BL_14).
        return render_checkout(view, values, friendly_errors(error), 422)

    try:
        result = checkout_service.place_order(database, cart, form, session_token)
    except checkout_service.CheckoutError as checkout_error:
        save_cart(cart)  # keeps the cart; only unavailable items are dropped
        flash(str(checkout_error), "danger")
        if checkout_error.cart_changed:
            return redirect(url_for("view_cart"), code=303)
        return render_checkout(view, values, status=409)

    # Order saved: only now is the cart cleared (BL_12).
    session["cart"] = {}
    session.pop(checkout_service.SESSION_TOKEN_KEY, None)
    checkout_service.remember_order(session, result.order.id)
    if result.created:
        flash(f"Order #{result.order.id} placed. A summary is below.", "success")
    return redirect(url_for("order_confirmation", order_id=result.order.id), code=303)


@app.route("/orders/<int:order_id>/confirmation")
def order_confirmation(order_id):
    # Only the browser session that placed the order (or an admin) may view it.
    if not (checkout_service.session_owns_order(session, order_id) or "admin_id" in session):
        abort(404)
    order = find_or_404(Order, order_id)
    return render_template("confirmation.html", order=order)


@app.route("/admin/login")
def admin_login_page():
    return render_template("admin/login.html")


@app.route("/admin/login", methods=["POST"])
def admin_login():
    check_csrf()
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    admin = get_db().scalar(select(Admin).where(Admin.username == username))
    if admin and admin.check_password(password):
        kept_cart = session.get("cart", {})
        kept_orders = session.get(checkout_service.SESSION_ORDERS_KEY, [])
        session.clear()  # new session on login (prevents session fixation)
        session["csrf_token"] = secrets.token_urlsafe(32)
        session["cart"] = kept_cart  # EV-05: cart contents survive login
        session[checkout_service.SESSION_ORDERS_KEY] = kept_orders
        session["admin_id"] = admin.id
        session["admin_username"] = admin.username
        flash("Welcome to the admin area.", "success")
        return redirect(url_for("admin_dashboard"), code=303)
    flash("Invalid username or password.", "danger")
    return redirect(url_for("admin_login_page"), code=303)


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    check_csrf()
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("catalog"), code=303)


@app.route("/admin")
def admin_dashboard():
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    products = get_db().scalars(select(Product).order_by(Product.name)).all()
    categories = get_db().scalars(select(Category).order_by(Category.name)).all()
    return render_template(
        "admin/dashboard.html",
        products=products,
        categories=categories,
    )


def product_form_page(product=None, values=None, errors=None):
    categories = get_db().scalars(select(Category).order_by(Category.name)).all()
    return (
        render_template(
            "admin/product_form.html",
            product=product,
            categories=categories,
            form=values or {},
            errors=errors or [],
        ),
        422 if errors else 200,
    )


def validate_product(values):
    try:
        return ProductForm(**values), []
    except ValidationError as error:
        return None, [item["msg"] for item in error.errors()]


def product_form_values():
    return {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "price": request.form.get("price", ""),
        "image_url": request.form.get("image_url", ""),
        "category_id": request.form.get("category_id", ""),
        "is_active": request.form.get("is_active") == "on",
    }


def category_is_valid(category_id):
    return category_id.isdigit() and get_db().get(Category, int(category_id)) is not None


@app.route("/admin/products/new")
def admin_product_new_page():
    return require_admin() or product_form_page()


@app.route("/admin/products/new", methods=["POST"])
def admin_product_new():
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    values = product_form_values()
    form, errors = validate_product(values)
    if not category_is_valid(values["category_id"]):
        errors.append("Choose an existing category.")
    if errors:
        return product_form_page(values=values, errors=errors)
    get_db().add(Product(**form.model_dump()))
    get_db().commit()
    flash("Product created.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/products/<int:product_id>/edit")
def admin_product_edit_page(product_id):
    return require_admin() or product_form_page(product=find_or_404(Product, product_id))


@app.route("/admin/products/<int:product_id>/edit", methods=["POST"])
def admin_product_edit(product_id):
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    product = find_or_404(Product, product_id)
    values = product_form_values()
    form, errors = validate_product(values)
    if not category_is_valid(values["category_id"]):
        errors.append("Choose an existing category.")
    if errors:
        return product_form_page(product=product, values=values, errors=errors)
    for field, value in form.model_dump().items():
        setattr(product, field, value)
    get_db().commit()
    flash("Product updated.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
def admin_product_delete(product_id):
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    get_db().delete(find_or_404(Product, product_id))
    get_db().commit()
    flash("Product deleted.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/categories", methods=["POST"])
def admin_category_new():
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    clean_name = request.form.get("name", "").strip()
    existing = get_db().scalar(select(Category).where(Category.name == clean_name))
    if not clean_name:
        flash("Category name is required.", "danger")
    elif existing:
        flash("That category already exists.", "danger")
    else:
        get_db().add(Category(name=clean_name))
        get_db().commit()
        flash("Category created.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/categories/<int:category_id>/rename", methods=["POST"])
def admin_category_rename(category_id):
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    category = find_or_404(Category, category_id)
    clean_name = request.form.get("name", "").strip()
    duplicate = get_db().scalar(
        select(Category).where(Category.name == clean_name, Category.id != category.id)
    )
    if not clean_name or duplicate:
        flash("Enter a unique category name.", "danger")
    else:
        category.name = clean_name
        get_db().commit()
        flash("Category renamed.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.route("/admin/categories/<int:category_id>/delete", methods=["POST"])
def admin_category_delete(category_id):
    login_redirect = require_admin()
    if login_redirect:
        return login_redirect
    check_csrf()
    category = find_or_404(Category, category_id)
    if category.products:
        flash("Move or delete this category's products first.", "danger")
    else:
        get_db().delete(category)
        get_db().commit()
        flash("Category deleted.", "success")
    return redirect(url_for("admin_dashboard"), code=303)


@app.errorhandler(404)
def not_found(error):
    return render_template("404.html"), 404


@app.errorhandler(400)
def bad_request(error):
    flash("Your form expired or was incomplete. Please try again.", "warning")
    return render_template("404.html", status_title="400"), 400

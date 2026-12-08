# Assignment 4 – Task 2: Core modifications to the inherited system

Source of requirements: `Jason_Snyder_Updated_Backlog_Task9.xlsx` (ASIS-TOBE and Back_Log sheets).
Scope: backlog items BL_01–BL_19 (Assignment 4) and evolutions EV-02, 04, 05, 06, 07, 08, 09, 10, 21–24, 33–36.
Customer accounts (BL_20+ / EV-01, EV-11…) remain Assignment 5 work.

## Structure

The routes in `mini_shop/main.py` stay thin. Business rules moved into a service layer so they can be
unit-tested without a browser:

| Layer | File | Responsibility |
|---|---|---|
| Presentation | `templates/*.html`, `static/styles.css` | Display only; no business rules |
| Controller | `mini_shop/main.py` | Read request → call service → choose template/redirect |
| Validation | `mini_shop/schemas.py` | Pydantic forms: checkout, cart quantity, catalog query; `friendly_errors()` |
| Service | `mini_shop/services/catalog.py` | Search, filter, sort |
| Service | `mini_shop/services/cart.py` | Cart rules: add, set quantity, remove, validate, merge |
| Service | `mini_shop/services/checkout.py` | Re-validate cart, create order + items in one transaction, duplicate prevention |
| Data | `mini_shop/models.py`, `mini_shop/database.py` | `Order.checkout_token` (unique); `ensure_schema()` upgrade |

## Traceability

| Backlog / EV | What changed | Tests (`tests/test_task2.py`) |
|---|---|---|
| BL_01 / EV-21 | Search box on catalog | `test_catalog_has_search_filter_and_sort_controls` |
| BL_02, BL_03 / EV-21, EV-22 | Case-insensitive keyword search across name, description, category; every word must match; `%`/`_` treated literally; category filter; invalid category ignored with notice | `test_keyword_*`, `test_category_filter`, `test_invalid_category_*` |
| BL_04, BL_05 / EV-23 | Sort by name A–Z/Z–A and price low–high/high–low; unknown values fall back to A–Z | `test_sort_*`, `test_unknown_sort_*` |
| BL_06 / EV-24 | Search + category + sort applied in one query; choices stay selected; result summary line | `test_search_filter_and_sort_combine` |
| BL_15, BL_16 / EV-02 | Quantity field on product page; product must exist and be active; quantity 1–10; per-item limit 10 | `test_add_*`, `test_cannot_add_*` |
| BL_17 / EV-02 | −/+ buttons and editable quantity on cart; 0 removes | `test_increase_decrease_and_set_quantity`, `test_decrease_to_zero_*` |
| BL_18 | Cart and total recalculated after every change | `test_increase_decrease_and_set_quantity` |
| BL_19 | Clear message naming the product and valid range | `test_update_rejects_invalid_quantity` |
| EV-04 (cart validation) | Hidden/deleted products and corrupt session data removed from the cart with a message | `test_cart_drops_*`, `test_corrupt_session_*` |
| EV-05 | Cart kept when logging in (previously reset to 0); `Cart.merge()` ready for customer login in Assignment 5 | `test_cart_survives_admin_login`, `test_cart_merge_*` |
| BL_07 / EV-04, EV-06 | Address split into street, city, state (US list), ZIP (`12345` or `12345-6789`) | `test_checkout_form_has_separate_address_fields`, `test_invalid_checkout_*` |
| BL_08 | Name and email rules; values trimmed; email lower-cased | `test_invalid_checkout_*`, `test_checkout_form_normalises_values` |
| BL_09 | Availability and current price re-checked before writing the order | `test_unavailable_item_*`, `test_order_uses_current_database_price` |
| BL_10 / EV-10 | Invalid input writes nothing; one-time checkout token stored on the order with a UNIQUE constraint blocks refresh/back/double-click duplicates; submit button disabled after click | `test_resubmitting_same_checkout_*`, `test_checkout_rejects_stale_token`, `test_checkout_requires_csrf` |
| BL_11 / EV-07, EV-08 | Order and all order items saved in a single transaction; rollback on any error | `test_successful_checkout_*`, `test_database_failure_rolls_back_*` |
| BL_12 | Cart cleared only after the commit succeeds | `test_successful_checkout_*` |
| BL_13 / EV-09 | Confirmation shows number, date, status, email, ship-to, items, quantities, prices, total; only viewable by the session that placed it (or an admin) | `test_confirmation_*` |
| BL_14 | Cart and typed values preserved after invalid or failed checkout | `test_invalid_checkout_*`, `test_database_failure_*` |
| EV-33 | Collapsing navbar, mobile cart button, stacked cart rows, summary above form on phones | `test_navigation_is_responsive_*` |
| EV-34 | Same nav on every page, current page highlighted, breadcrumbs, footer links, skip link | `test_navigation_is_responsive_*` |
| EV-35 | Error summary plus a message beside each invalid field; inputs marked invalid | `test_invalid_checkout_shows_field_error_*` |
| EV-36 | Specific success/warning/error wording; dismissible, screen-reader-announced alerts | `test_flash_messages_*` |

## Database change

`orders.checkout_token VARCHAR(64) UNIQUE NULL` was added. Because the starter has no migration tool,
`ensure_schema()` in `mini_shop/database.py` adds the column to an existing SQLite or MySQL database
without deleting data. It runs from both `python seed.py` and `python app.py`, and is safe to run repeatedly.
If the team starts Flask with `flask --app mini_shop.main run`, run `python seed.py` once first.

Addresses are still stored in the existing `orders.address` column (formatted as two lines), so no other
schema change was needed.

## Running

```bash
python seed.py     # upgrades the schema and adds sample products if the table is empty
python app.py
pytest
```

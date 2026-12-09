"""Product catalog: keyword search, category filter, sorting (BL_01-BL_06, EV-21-EV-24)."""

from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from ..models import Category, Product
from ..schemas import DEFAULT_SORT, SORT_OPTIONS, CatalogQuery


SORT_COLUMNS = {
    "name_asc": (Product.name.asc(), Product.id.asc()),
    "name_desc": (Product.name.desc(), Product.id.asc()),
    "price_asc": (Product.price.asc(), Product.name.asc(), Product.id.asc()),
    "price_desc": (Product.price.desc(), Product.name.asc(), Product.id.asc()),
}


@dataclass
class CatalogResult:
    products: list
    query: CatalogQuery
    category: Category | None = None
    notices: list[str] = field(default_factory=list)

    @property
    def is_filtered(self):
        return bool(self.query.keyword or self.query.category_id)


LIKE_ESCAPE = "!"  # portable between SQLite and MySQL (backslash is special in MySQL)


def _escape_like(text: str) -> str:
    """Treat %, _ and ! typed by a shopper as ordinary characters."""
    return text.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def parse_query(args) -> tuple[CatalogQuery, list[str]]:
    """Build a CatalogQuery from request.args, ignoring values that are invalid."""
    notices = []
    raw_category = (args.get("category") or "").strip()
    category_id = None
    if raw_category:
        if raw_category.isdigit():
            category_id = int(raw_category)
        else:
            notices.append("That category was not recognised, so all categories are shown.")
    raw_sort = (args.get("sort") or "").strip()
    if raw_sort and raw_sort not in SORT_OPTIONS:  # UC-04 3a
        notices.append("That sort option isn't available, so products are sorted A to Z. Choose one from the list.")
    query = CatalogQuery(
        keyword=args.get("q", ""),
        category_id=category_id,
        sort=raw_sort,
    )
    # UC-02 3b: the search form was submitted with nothing filled in.
    if "q" in args and not query.keyword and category_id is None and raw_sort in ("", DEFAULT_SORT):
        notices.append("Enter a search term to search. Showing all products.")
    return query, notices


def search_products(database: Session, query: CatalogQuery, notices=None) -> CatalogResult:
    """Apply keyword, category, and sort together; only active products are returned."""
    notices = list(notices or [])
    statement = (
        select(Product)
        .options(joinedload(Product.category))
        .where(Product.is_active.is_(True))
    )

    # Keyword search: every word must appear in the name, description or category.
    if query.keyword:
        statement = statement.join(Product.category)
        for word in query.keyword.split():
            pattern = f"%{_escape_like(word)}%"
            statement = statement.where(
                or_(
                    Product.name.ilike(pattern, escape=LIKE_ESCAPE),
                    Product.description.ilike(pattern, escape=LIKE_ESCAPE),
                    Category.name.ilike(pattern, escape=LIKE_ESCAPE),
                )
            )

    category = None
    if query.category_id is not None:
        category = database.get(Category, query.category_id)
        if category is None:
            notices.append("That category no longer exists, so all categories are shown.")
            query = query.model_copy(update={"category_id": None})
        else:
            statement = statement.where(Product.category_id == category.id)

    statement = statement.order_by(*SORT_COLUMNS[query.sort])
    products = database.scalars(statement).unique().all()
    return CatalogResult(products=products, query=query, category=category, notices=notices)


def list_categories(database: Session):
    return database.scalars(select(Category).order_by(Category.name)).all()

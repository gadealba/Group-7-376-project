"""Database configuration shared by the application and seed script."""

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./instance/mini_shop.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    database = SessionLocal()
    try:
        yield database
    finally:
        database.close()



def ensure_schema(target_engine=None):
    """Create missing tables and add columns introduced after the handover.

    The starter has no migration tool, so this small, idempotent upgrade lets an
    existing SQLite or MySQL database pick up Assignment 4 changes without being
    dropped. It is safe to run on every start.
    """
    from . import models  # noqa: F401  (registers the models on Base)

    target_engine = target_engine or engine
    Base.metadata.create_all(bind=target_engine)
    columns = {column["name"] for column in inspect(target_engine).get_columns("orders")}
    if "checkout_token" not in columns:
        with target_engine.begin() as connection:
            connection.execute(text("ALTER TABLE orders ADD COLUMN checkout_token VARCHAR(64)"))
            connection.execute(
                text("CREATE UNIQUE INDEX ix_orders_checkout_token ON orders (checkout_token)")
            )

    # Task 3: orders now link to the customer who placed them (null for guests)
    if "customer_id" not in columns:
        with target_engine.begin() as connection:
            if target_engine.dialect.name == "mysql":
                connection.execute(text(
                    "ALTER TABLE orders ADD COLUMN customer_id INTEGER NULL, "
                    "ADD CONSTRAINT fk_orders_customer FOREIGN KEY (customer_id) "
                    "REFERENCES customers (id) ON DELETE SET NULL"
                ))
            else:
                connection.execute(text(
                    "ALTER TABLE orders ADD COLUMN customer_id INTEGER "
                    "REFERENCES customers (id) ON DELETE SET NULL"
                ))
            connection.execute(text("CREATE INDEX ix_orders_customer_id ON orders (customer_id)"))

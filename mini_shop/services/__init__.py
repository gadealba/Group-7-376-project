"""Service layer (business logic) used by the Flask routes in main.py.

Routes stay thin: they read the request, call a service, and pick a template.
Services hold the rules for the catalog, the cart, and checkout so they can be
unit tested without a browser.
"""

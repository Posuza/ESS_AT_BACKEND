"""Database-first, deny-by-default policy evaluation primitives.

This package does not wire itself to production endpoints. All inputs must be
loaded from the authenticated server's database connection, never from a UI.
"""

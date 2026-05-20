"""Database connection helpers."""
import os
import sys

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()


def get_conn():
    """Return a new psycopg2 connection using DATABASE_URL from environment."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("ERROR: DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
        sys.exit(1)
    try:
        return psycopg2.connect(url)
    except psycopg2.OperationalError as exc:
        print(f"ERROR: Could not connect to the database.\n  {exc}")
        print("  Make sure the Docker container is running: make up")
        sys.exit(1)


def get_cursor(conn):
    """Return a RealDictCursor for the given connection."""
    return conn.cursor(cursor_factory=RealDictCursor)

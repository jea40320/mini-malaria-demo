import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "charity_data.db"


def get_db_connection():

    conn = sqlite3.connect(DB_PATH)

    # Enforce foreign key relationships
    conn.execute("PRAGMA foreign_keys = ON")

    # Return rows that can be accessed by column name
    conn.row_factory = sqlite3.Row

    return conn
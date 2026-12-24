import sqlite3


def migrate(db: sqlite3.Connection):
    db.execute("""DELETE FROM users
                  WHERE id NOT IN (SELECT MIN(id) FROM users GROUP BY email)""")
    db.execute("CREATE UNIQUE INDEX users_email ON users (lower(email))")
    db.commit()

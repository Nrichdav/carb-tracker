"""Admin commands. Run from the server directory:

  python -m app.manage add-user --name Sam --role user
  python -m app.manage add-user --name Alex --role caretaker
  python -m app.manage list-users
  python -m app.manage reset-password --name Alex
  python -m app.manage seed-demo        # fake data, for trying the dashboard
"""
import argparse
import getpass
import json
import random
import sys
import time
from datetime import datetime

from . import db
from .security import hash_password


def _password(args) -> str:
    if args.password:
        return args.password
    pw = getpass.getpass("Password: ")
    if len(pw) < 8:
        sys.exit("Use at least 8 characters.")
    if pw != getpass.getpass("Again: "):
        sys.exit("Passwords didn't match.")
    return pw


def add_user(args):
    conn = db.connect()
    if args.role == "user" and conn.execute("SELECT 1 FROM users WHERE role='user'").fetchone():
        sys.exit("There is already a 'user' account. This app tracks one person; add others as --role caretaker.")
    conn.execute("INSERT INTO users(name, role, pw_hash, created_at) VALUES(?,?,?,?)",
                 (args.name, args.role, hash_password(_password(args)), int(time.time())))
    conn.commit()
    print(f"Created {args.role} '{args.name}'.")


def list_users(args):
    for r in db.connect().execute("SELECT name, role, created_at FROM users ORDER BY id"):
        print(f"{r['name']:20} {r['role']:10} {time.strftime('%Y-%m-%d', time.localtime(r['created_at']))}")


def reset_password(args):
    conn = db.connect()
    row = conn.execute("SELECT id FROM users WHERE name = ?", (args.name,)).fetchone()
    if not row:
        sys.exit("No such user.")
    conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(_password(args)), row["id"]))
    conn.execute("DELETE FROM tokens WHERE user_id = ?", (row["id"],))
    conn.commit()
    print("Password changed and existing sessions signed out.")


def seed_demo(args):
    """Fake week of data so the dashboard has something to show. Not for real use."""
    conn = db.connect()
    rnd = random.Random(7)
    now = int(time.time())
    meals = [("breakfast", 8, "Oatmeal and banana", 52), ("lunch", 12, "Chicken, rice and broccoli", 58),
             ("snack", 15, "Apple", 25), ("dinner", 19, "Pasta and salad", 70)]
    for d in range(7, -1, -1):
        # Local midnight, so demo meals land at sensible local times.
        local = datetime.fromtimestamp(now - d * 86400).astimezone()
        day0 = int(local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        for kind, hour, name, carbs in meals:
            ts = day0 + hour * 3600 + rnd.randint(0, 1800)
            if ts > now:
                continue
            c = max(10, carbs + rnd.randint(-15, 25))
            conn.execute(
                "INSERT OR IGNORE INTO meals(client_id, ts, meal_type, name, items, carbs, carbs_low, carbs_high,"
                " confidence, source, edited) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (f"demo-{ts}", ts, kind, name, json.dumps([]), c, c * 0.85, c * 1.15, "medium", "photo", rnd.randint(0, 1)))
        v = 110
        for step in range(0, 288):
            ts = day0 + step * 300
            if ts > now:
                break
            v += rnd.randint(-9, 9) + (4 if 96 < step < 110 else 0) - (3 if 110 <= step < 125 else 0)
            v += int((120 - v) * 0.06)  # drift back toward a typical value
            v = max(55, min(220, v))
            conn.execute("INSERT OR IGNORE INTO glucose(ts, mgdl, source) VALUES(?,?, 'cgm')", (ts, v))
        conn.execute("INSERT INTO mood(ts, level, tags, note) VALUES(?,?,?,?)",
                     (day0 + 9 * 3600, rnd.randint(2, 5), "[]", None))
    conn.commit()
    print("Demo data added.")


def main():
    db.init()
    p = argparse.ArgumentParser(prog="manage")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add-user")
    a.add_argument("--name", required=True)
    a.add_argument("--role", choices=["user", "caretaker"], required=True)
    a.add_argument("--password")
    a.set_defaults(fn=add_user)
    sub.add_parser("list-users").set_defaults(fn=list_users)
    r = sub.add_parser("reset-password")
    r.add_argument("--name", required=True)
    r.add_argument("--password")
    r.set_defaults(fn=reset_password)
    sub.add_parser("seed-demo").set_defaults(fn=seed_demo)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()

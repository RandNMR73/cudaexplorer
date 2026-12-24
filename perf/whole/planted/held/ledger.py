"""Books each payment in a transaction of its own."""
import os
import sqlite3
import tempfile

with tempfile.TemporaryDirectory() as folder:
    db = sqlite3.connect(os.path.join(folder, "book.db"))
    db.execute("pragma fullfsync=1")
    db.execute("create table pay (who text, cents integer)")
    for i in range(80):
        db.execute("insert into pay values (?, ?)", ("a%d" % (i % 7), i))
        db.commit()
    print(db.execute("select sum(cents) from pay").fetchone()[0])
    db.close()

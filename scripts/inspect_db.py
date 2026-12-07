import sqlite3
c=sqlite3.connect('marches_publics_burkina.db')
print(c.execute("select name from sqlite_master where type='table'").fetchall())
print(c.execute('pragma table_info(annonces_avis)').fetchall())

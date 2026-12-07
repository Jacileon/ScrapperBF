import os, psycopg2
c = psycopg2.connect(os.environ['DATABASE_URL'], connect_timeout=20)
cur = c.cursor()
cur.execute("SELECT pid, usename, state, wait_event_type, wait_event, query FROM pg_stat_activity WHERE datname=current_database() AND pid <> pg_backend_pid()")
for row in cur.fetchall(): print(row)
for pid in (825127, 822770):
    cur.execute("SELECT pg_terminate_backend(%s)", (pid,))
    print('terminated', pid, cur.fetchone())
c.close()

from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from finding_alphas.db import Jsonb, now
from finding_alphas.research.service import canonical,RESEARCH_VERSION


MAX_ATTEMPTS = 5
LEASE_SECONDS = 300
FINANCIAL_MODEL_LEASE_SECONDS = 1800


class Queue:
    def __init__(self, db):
        self.db = db

    def enqueue(self, kind, payload, key=None, *, priority=0, connection=None, reuse_running=False, due_at=None):
        if kind=="research" and payload.get("automatic"):
            payload = payload | {"research_version":RESEARCH_VERSION}
        key = key or f"{kind}:{sha256(canonical(payload).encode()).hexdigest()}:{int(now().timestamp())//60}"
        if connection is None:
            with self.db.transaction() as conn:
                return self.enqueue(kind,payload,key,priority=priority,connection=conn,reuse_running=reuse_running,due_at=due_at)
        if kind=="research" and reuse_running and not payload.get("automatic"):
            # A manual calculation can span several minute-based idempotency windows.
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("research:"+payload["symbol"],))
            active = connection.execute("""SELECT id,state,payload,due_at FROM job
                WHERE kind='research' AND payload=%s AND state IN ('QUEUED','RUNNING','RETRY')
                ORDER BY created_at LIMIT 1 FOR UPDATE""",(Jsonb(payload),)).fetchone()
            if active:
                return active
        if kind=="manage":
            connection.execute("SELECT pg_advisory_xact_lock(hashtext('job.manage'))")
            states = ["QUEUED","RUNNING","RETRY"] if reuse_running else ["QUEUED"]
            pending = connection.execute("""SELECT id,state,payload FROM job
                WHERE kind='manage' AND state=ANY(%s)
                ORDER BY (state='RUNNING') DESC,(state='QUEUED') DESC,created_at LIMIT 1 FOR UPDATE""",(states,)).fetchone()
            if pending:
                connection.execute("UPDATE job SET priority=greatest(priority,%s) WHERE id=%s",(priority,pending["id"]))
                return pending
        if kind=="mark_batch":
            connection.execute("SELECT pg_advisory_xact_lock(hashtext('job.mark_batch'))")
            active = connection.execute("""SELECT id,state,payload FROM job WHERE kind='mark_batch'
                AND state IN ('QUEUED','RUNNING','RETRY') ORDER BY created_at LIMIT 1 FOR UPDATE""").fetchone()
            if active:
                return active
        if kind=="research" and payload.get("automatic") and payload.get("symbol"):
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("research:"+payload["symbol"],))
            exact = connection.execute("SELECT id,state,payload FROM job WHERE key=%s",(key,)).fetchone()
            if exact:
                return exact
            active = connection.execute("""SELECT id,state,payload FROM job WHERE kind='research'
                AND payload->>'symbol'=%s AND payload->>'automatic'='true'
                AND coalesce(payload->'model','{}'::jsonb)=%s AND state IN ('QUEUED','RUNNING','RETRY')
                ORDER BY created_at LIMIT 1""",(payload["symbol"],Jsonb(payload.get("model") or {}))).fetchone()
            if active:
                connection.execute("UPDATE job SET priority=greatest(priority,%s) WHERE id=%s",(priority,active["id"]))
                return active
        return connection.execute("""
            INSERT INTO job(id,kind,payload,key,state,priority,due_at)
            VALUES(%s,%s,%s,%s,'QUEUED',%s,coalesce(%s,now()))
            ON CONFLICT(key) DO UPDATE SET key=excluded.key RETURNING id,state,payload,due_at
        """, (uuid4(),kind,Jsonb(payload),key,priority,due_at)).fetchone()

    def claim(self,kinds=None,*,age_priority=False):
        with self.db.transaction() as conn:
            conn.execute("""
                UPDATE job SET state='FAILED',error='Se agotaron los intentos tras interrupciones',
                    lease_until=NULL,lease_token=NULL
                WHERE state='RUNNING' AND lease_until<now() AND attempts>=%s
            """, (MAX_ATTEMPTS,))
            return conn.execute("""
                WITH candidate AS (
                    SELECT id FROM job
                    WHERE attempts<%s AND (%s::text[] IS NULL OR kind=ANY(%s)) AND ((state IN ('QUEUED','RETRY') AND due_at<=now())
                        OR (state='RUNNING' AND lease_until<now()))
                    ORDER BY CASE WHEN %s AND priority<7 THEN
                        least(7,priority+floor(greatest(0,extract(epoch FROM now()-due_at))/60))
                        ELSE priority END DESC,due_at,created_at
                    LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE job j SET state='RUNNING',attempts=j.attempts+1,
                    lease_until=now()+CASE WHEN j.kind='financial_models' THEN %s ELSE %s END,lease_token=%s
                FROM candidate WHERE j.id=candidate.id RETURNING j.*
            """, (MAX_ATTEMPTS,kinds,kinds,age_priority,timedelta(seconds=FINANCIAL_MODEL_LEASE_SECONDS),
                  timedelta(seconds=LEASE_SECONDS),uuid4())).fetchone()

    def renew(self, job):
        duration = FINANCIAL_MODEL_LEASE_SECONDS if job["kind"] == "financial_models" else LEASE_SECONDS
        with self.db.transaction() as conn:
            conn.execute("SET LOCAL statement_timeout = '8s'")
            return conn.execute("""
                UPDATE job SET lease_until=now()+%s
                WHERE id=%s AND lease_token=%s AND state='RUNNING' AND lease_until>now()
            """, (timedelta(seconds=duration),job["id"],job["lease_token"])).rowcount

    def finish(self, job, result):
        return self.db.execute("""
            UPDATE job SET state='DONE',result=%s,error=NULL,lease_until=NULL,lease_token=NULL
            WHERE id=%s AND lease_token=%s AND state='RUNNING' AND lease_until>clock_timestamp()
        """, (Jsonb(result),job["id"],job["lease_token"]))

    def defer_busy(self, job, error):
        # A busy worker is not a failed calculation. Bound waiting even if the
        # external runtime never releases its slot.
        if now()-job["created_at"]>=timedelta(hours=2):
            return self.fail(job,error,error.retry_after)
        return self.db.execute("""
            UPDATE job SET state='RETRY',attempts=attempts-1,due_at=now()+%s,error=%s,
                lease_until=NULL,lease_token=NULL
            WHERE id=%s AND lease_token=%s AND state='RUNNING' AND lease_until>clock_timestamp()
        """,(timedelta(seconds=error.retry_after+job["id"].int%11),str(error)[:420],
             job["id"],job["lease_token"]))

    def fail(self, job, error, retry_after=None):
        retry = retry_after is not None and job["attempts"]<MAX_ATTEMPTS
        delay = max(retry_after or 0, 15*2**(job["attempts"]-1))
        jitter = int(job["id"].int % 11)
        return self.db.execute("""
            UPDATE job SET state=%s,due_at=now()+%s,error=%s,lease_until=NULL,lease_token=NULL
            WHERE id=%s AND lease_token=%s AND state='RUNNING' AND lease_until>clock_timestamp()
        """, ("RETRY" if retry else "FAILED",timedelta(seconds=delay+jitter),str(error)[:420],
              job["id"],job["lease_token"]))

    def get(self, identifier):
        return self.db.one("""
            SELECT id,kind,payload,state,created_at,due_at,attempts,result,error FROM job WHERE id=%s
        """, (identifier,))

"""Poll EXIT preparation state; persist each complete movement once, never auto-print."""
import logging
import time
from contextlib import contextmanager
from sqlalchemy import select,text
from .db import SessionLocal,engine
from .models import InterchangeLabelPolicy,InterchangeLabelJob
from .interchange_labels import warehouse_delegations,enrich,automatic_key,create_job,policy
from . import interchange_label_source as source

logger=logging.getLogger(__name__)
LOCK=731801429


@contextmanager
def worker_lock():
    with engine.connect() as connection:
        acquired=engine.dialect.name!='postgresql' or connection.scalar(text('SELECT pg_try_advisory_lock(:key)'),{'key':LOCK})
        connection.commit()
        try:yield acquired
        finally:
            if acquired and engine.dialect.name=='postgresql':
                connection.execute(text('SELECT pg_advisory_unlock(:key)'),{'key':LOCK});connection.commit()


def scan(db):
    policies=db.scalars(select(InterchangeLabelPolicy).where(InterchangeLabelPolicy.enabled.is_(True),
        InterchangeLabelPolicy.automatic.is_(True),InterchangeLabelPolicy.deleted_at.is_(None))).all()
    if not policies:return
    configured={(p.company_code,p.delegation_code) for p in policies}
    mapping=warehouse_delegations(db)
    for (company,warehouse),seats in mapping.items():
        if len(seats)!=1:continue  # Ambiguous ownership cannot authorize automatic generation.
        if (company,seats[0].code) not in configured:continue
        formats={kind:policy(db,company,seats[0].code,kind) for kind in ('DETAIL','PACKING')}
        if not any(p['enabled'] and p['automatic'] for p in formats.values()):continue
        page=1
        while True:
            try:rows=source.fetch_headers(company,warehouse,page=page,preparation=True,page_size=200)
            except Exception:
                logger.exception('INTERCHANGE_LABEL_SOURCE_FAILED company=%s warehouse=%s',company,warehouse);break
            for row in rows[:200]:
                # Defence in depth: only the order header state can trigger this worker.
                if source.clean(row['state']).casefold()!='preparación':continue
                if db.scalar(select(InterchangeLabelJob.id).where(
                    InterchangeLabelJob.automatic_key==automatic_key(row,'DOCUMENT_V2'))):continue
                try:
                    header=enrich(row,mapping);lines=source.fetch_lines(header)
                    create_job(db,header,lines,automatic=True)
                    db.commit()
                except Exception:
                    db.rollback();logger.exception('INTERCHANGE_LABEL_GENERATION_FAILED company=%s movement=%s',company,row['movement'])
            if len(rows)<=200:break
            page+=1


def run_once():
    with worker_lock() as acquired:
        if acquired:
            with SessionLocal() as db:scan(db)


def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:run_once()
        except Exception:logger.exception('INTERCHANGE_LABEL_WORKER_CYCLE_FAILED')
        time.sleep(10)


if __name__=='__main__':main()

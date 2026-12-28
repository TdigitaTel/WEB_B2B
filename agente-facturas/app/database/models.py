from sqlalchemy import create_engine, Column, Integer, String, DateTime, UniqueConstraint, func
from sqlalchemy.orm import declarative_base, sessionmaker

Base=declarative_base()
class Document(Base):
    __tablename__='documents'
    id=Column(Integer,primary_key=True)
    mailbox=Column(String(320),nullable=False)
    message_id=Column(String(1024),nullable=False)
    attachment_id=Column(String(1024),nullable=False)
    filename=Column(String(500),nullable=False)
    sha256=Column(String(64),nullable=False)
    supplier=Column(String(200))
    invoice_number=Column(String(120))
    invoice_date=Column(String(30))
    destination=Column(String(1024))
    status=Column(String(50),nullable=False)
    created_at=Column(DateTime,server_default=func.now())
    __table_args__=(UniqueConstraint('mailbox','message_id','attachment_id',name='uq_attachment'),)

def session_factory(url):
    # Keep the older document registry in the same schema as the agent.
    options={'options':'-c search_path=bu_pipeline'} if url.startswith(('postgresql:', 'postgresql+')) else {}
    engine=create_engine(url,pool_pre_ping=True,connect_args=options)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)

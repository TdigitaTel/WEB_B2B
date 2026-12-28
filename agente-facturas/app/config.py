import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Settings:
    tenant_id: str = os.getenv('TENANT_ID', '')
    client_id: str = os.getenv('CLIENT_ID', '')
    client_secret: str = os.getenv('CLIENT_SECRET', '')
    mailboxes: tuple[str, ...] = tuple(x.strip() for x in os.getenv('MAILBOXES', '').split(',') if x.strip())
    sharepoint_host: str = os.getenv('SHAREPOINT_HOST', '')
    sharepoint_site_path: str = os.getenv('SHAREPOINT_SITE_PATH', '')
    sharepoint_library: str = os.getenv('SHAREPOINT_LIBRARY', 'Facturas Proveedores')
    database_url: str = os.getenv('DATABASE_URL', 'sqlite:///./bu_mail.sqlite3')
    poll_seconds: int = int(os.getenv('POLL_SECONDS', '300'))
    dry_run: bool = os.getenv('DRY_RUN', 'true').lower() != 'false'
    max_attachment_mb: int = int(os.getenv('MAX_ATTACHMENT_MB', '15'))

    def validate(self):
        missing = [k for k, v in [('TENANT_ID',self.tenant_id),('CLIENT_ID',self.client_id),('CLIENT_SECRET',self.client_secret),('MAILBOXES',self.mailboxes),('SHAREPOINT_HOST',self.sharepoint_host),('SHAREPOINT_SITE_PATH',self.sharepoint_site_path)] if not v]
        if missing: raise ValueError('Configuración incompleta: ' + ', '.join(missing))

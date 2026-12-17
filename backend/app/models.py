import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from .db import Base


def public_uuid() -> str:
    return str(uuid.uuid4())


class SyncStatus(str, enum.Enum):
    pending = "PENDING"
    synced = "SYNCED"
    error = "ERROR"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class Customer(Base, TimestampMixin):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    erp_id: Mapped[str] = mapped_column(String(40), unique=True)
    legal_name: Mapped[str] = mapped_column(String(200))
    trade_name: Mapped[str] = mapped_column(String(160))
    tax_id: Mapped[str] = mapped_column(String(20), unique=True)
    email: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(40))
    billing_address: Mapped[str] = mapped_column(Text)
    price_list: Mapped[str] = mapped_column(String(30), default="PROFESIONAL")
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    company_code: Mapped[int | None] = mapped_column(Integer)
    delegation_code: Mapped[str | None] = mapped_column(String(40))
    usual_store_id = synonym("delegation_code")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sync_status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.pending)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (CheckConstraint("(delegation_code IS NULL) = (company_code IS NULL)", name="ck_customers_delegation_company"),)


class CustomerDeliverySetting(Base, TimestampMixin):
    __tablename__ = "customer_delivery_settings"
    customer_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    delivery_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class CustomerCatalogSetting(Base, TimestampMixin):
    __tablename__ = "customer_catalog_settings"
    customer_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    highlight_price_without_tax: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    full_name: Mapped[str] = mapped_column(String(160))
    access_code: Mapped[str | None] = mapped_column(String(40), unique=True, index=True)
    contact_phone: Mapped[str | None] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(40), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    erp_customer_code: Mapped[str | None] = mapped_column(String(40), index=True)
    company_code: Mapped[int | None] = mapped_column(Integer)
    delegation_code: Mapped[str | None] = mapped_column(String(40))
    store_id = synonym("delegation_code")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    show_delivery_note_images: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    show_order_images: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    initial_password_ciphertext: Mapped[str | None] = mapped_column(Text)
    initial_password_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parent_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    can_view_prices: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    can_view_delivery_notes: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    can_view_invoices: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    can_manage_preferences: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    own_orders_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    customer: Mapped[Customer | None] = relationship()

    __table_args__ = (CheckConstraint("(delegation_code IS NULL) = (company_code IS NULL)", name="ck_users_delegation_company"),)


class ProfessionalRegistrationRequest(Base, TimestampMixin):
    __tablename__ = "professional_registration_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    legal_name: Mapped[str] = mapped_column(String(200))
    tax_id: Mapped[str] = mapped_column(String(20), index=True)
    contact_name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(200), index=True)
    phone: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30), default="PENDIENTE", index=True)
    accepted_terms: Mapped[bool] = mapped_column(Boolean)


class Brand(Base, TimestampMixin):
    __tablename__ = "brands"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class Category(Base, TimestampMixin):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)


class MaterialArea(Base, TimestampMixin):
    __tablename__ = "material_areas"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)


class MaterialAreaImage(Base, TimestampMixin):
    __tablename__ = "material_area_images"
    area_id: Mapped[int] = mapped_column(ForeignKey("material_areas.id"), primary_key=True)
    filename: Mapped[str] = mapped_column(String(200))
    mime_type: Mapped[str] = mapped_column(String(40))
    image_data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))


class MaterialFamily(Base, TimestampMixin):
    __tablename__ = "material_families"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    area_id: Mapped[int] = mapped_column(ForeignKey("material_areas.id"), index=True)
    __table_args__ = (UniqueConstraint("area_id", "name"),)


class MaterialSubfamily(Base, TimestampMixin):
    __tablename__ = "material_subfamilies"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    family_id: Mapped[int] = mapped_column(ForeignKey("material_families.id"), index=True)
    __table_args__ = (UniqueConstraint("family_id", "name"),)


class MaterialProductType(Base, TimestampMixin):
    __tablename__ = "material_product_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    subfamily_id: Mapped[int] = mapped_column(ForeignKey("material_subfamilies.id"), index=True)
    __table_args__ = (UniqueConstraint("subfamily_id", "name"),)


class ProductTypeSynonyms(Base, TimestampMixin):
    __tablename__ = "product_type_synonyms"
    product_type_id: Mapped[int] = mapped_column(ForeignKey("material_product_types.id"), primary_key=True)
    synonyms: Mapped[list] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=0)


class ProductTypeNameSynonyms(Base, TimestampMixin):
    __tablename__ = "product_type_name_synonyms"
    type_name_key: Mapped[str] = mapped_column(String(500), primary_key=True)
    synonyms: Mapped[list] = mapped_column(JSON, default=list)
    # NULL preserves the inherited general-word behaviour until explicitly configured.
    is_general: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=0)


class Product(Base, TimestampMixin):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    erp_id: Mapped[str | None] = mapped_column(String(50), unique=True)
    sku: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    manufacturer_reference: Mapped[str] = mapped_column(String(80), index=True)
    ean: Mapped[str] = mapped_column(String(14), unique=True, index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    material_area_id: Mapped[int | None] = mapped_column(ForeignKey("material_areas.id"), index=True)
    material_family_id: Mapped[int | None] = mapped_column(ForeignKey("material_families.id"), index=True)
    material_subfamily_id: Mapped[int | None] = mapped_column(ForeignKey("material_subfamilies.id"), index=True)
    material_product_type_id: Mapped[int | None] = mapped_column(ForeignKey("material_product_types.id"), index=True)
    family: Mapped[str] = mapped_column(String(100), index=True)
    subfamily: Mapped[str] = mapped_column(String(100), index=True)
    short_description: Mapped[str] = mapped_column(String(240))
    original_description: Mapped[str | None] = mapped_column(Text)
    commercial_description: Mapped[str] = mapped_column(Text)
    technical_description: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(20), default="UD")
    pack_size: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=1)
    list_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=21)
    attributes: Mapped[dict] = mapped_column(JSON, default=dict)
    normalized_search: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sync_status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.pending)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    classification_status: Mapped[str | None] = mapped_column(String(50), index=True)
    classification_reason: Mapped[str | None] = mapped_column(Text)
    classification_confidence: Mapped[str | None] = mapped_column(String(30), index=True)
    source_system: Mapped[str | None] = mapped_column(String(40), index=True)
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    image_media_type: Mapped[str | None] = mapped_column(String(80))
    image_source_url: Mapped[str | None] = mapped_column(Text)
    image_source_provider: Mapped[str | None] = mapped_column(String(160))
    image_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    brand: Mapped[Brand] = relationship()
    category: Mapped[Category] = relationship()
    __table_args__ = (Index("ix_products_family_active", "family", "active"),)


class ProductImageMissing(Base, TimestampMixin):
    """Cola auditable de materiales cuya imagen aún no está en PostgreSQL."""

    __tablename__ = "product_image_missing"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True, index=True
    )
    sku: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="PENDIENTE", index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)


class MaterialImportRow(Base, TimestampMixin):
    """Copia auditable de cada fila del Excel, incluidos duplicados."""
    __tablename__ = "material_import_rows"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_file: Mapped[str] = mapped_column(String(240))
    source_sheet: Mapped[str] = mapped_column(String(120))
    source_row: Mapped[int] = mapped_column(Integer)
    article_code: Mapped[str] = mapped_column(String(80), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), index=True)
    raw_data: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("source_file", "source_sheet", "source_row"),)


class Cart(Base, TimestampMixin):
    __tablename__ = "carts"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_code: Mapped[str | None] = mapped_column(String(40), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    company_code: Mapped[int | None] = mapped_column(Integer)
    delegation_code: Mapped[str | None] = mapped_column(String(40))
    store_id = synonym("delegation_code")

    __table_args__ = (CheckConstraint("(delegation_code IS NULL) = (company_code IS NULL)", name="ck_carts_delegation_company"),)


class CartItem(Base, TimestampMixin):
    __tablename__ = "cart_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    cart_id: Mapped[int] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    __table_args__ = (UniqueConstraint("cart_id", "product_id"),)


class Order(Base, TimestampMixin):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    order_number: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_code: Mapped[str | None] = mapped_column(String(40), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    company_code: Mapped[int] = mapped_column(Integer)
    delegation_code: Mapped[str] = mapped_column(String(40), index=True)
    store_id = synonym("delegation_code")
    principal_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    principal_user_name: Mapped[str | None] = mapped_column(String(160))
    creator_user_name: Mapped[str | None] = mapped_column(String(160))
    exit_company_code = synonym("company_code")
    exit_order_year: Mapped[int | None] = mapped_column(Integer)
    exit_series: Mapped[str | None] = mapped_column(String(100))
    exit_order_number: Mapped[str | None] = mapped_column(String(80))
    reconciliation_hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconciliation_reason: Mapped[str | None] = mapped_column(String(40))
    nro_pedido_exit: Mapped[str | None] = mapped_column(String(80), index=True)
    fecha_registro_exit: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fulfillment_method: Mapped[str] = mapped_column(String(20), default="PICKUP", server_default="PICKUP", nullable=False)
    delivery_address: Mapped[str | None] = mapped_column(String(500))
    pickup_date: Mapped[date | None] = mapped_column(Date)
    pickup_slot_start: Mapped[str | None] = mapped_column(String(5))
    pickup_slot_end: Mapped[str | None] = mapped_column(String(5))
    attention_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    preparation_minutes_snapshot: Mapped[int | None] = mapped_column(Integer)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pickup_managed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    origen_pedido: Mapped[str] = mapped_column(String(20), default="B2B", index=True)
    estado_registro_exit: Mapped[str] = mapped_column(String(80), default="PENDIENTE", index=True)
    customer_reference: Mapped[str | None] = mapped_column(String(100))
    job_name: Mapped[str | None] = mapped_column(String(160), index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    tax_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    sync_status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.pending)
    __table_args__ = (
        CheckConstraint("(delegation_code IS NULL) = (company_code IS NULL)", name="ck_orders_delegation_company"),
        Index("ix_orders_store_created", "company_code", "delegation_code", "created_at"),
        Index("ix_orders_exit_key", "company_code", "exit_order_year", "exit_series", "exit_order_number", unique=True),
    )


class OrderTrackingLink(Base):
    __tablename__ = "order_tracking_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrderItem(Base, TimestampMixin):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    exit_line_number: Mapped[str | None] = mapped_column(String(40))
    exit_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_in_web: Mapped[bool | None] = mapped_column(Boolean)
    exit_entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_commercial_snapshot: Mapped[dict | None] = mapped_column(JSON)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    sku: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit: Mapped[str] = mapped_column(String(20))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    fulfillment_zone: Mapped[str | None] = mapped_column(String(20), index=True)
    served_quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    pending_quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    estado_registro_exit: Mapped[str] = mapped_column(String(80), index=True)
    changed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(20), default="WEB")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_code: Mapped[str | None] = mapped_column(String(40), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(160))
    message: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(80))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IntegrationOutbox(Base):
    __tablename__ = "integration_outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    aggregate_type: Mapped[str] = mapped_column(String(50))
    aggregate_id: Mapped[str] = mapped_column(String(80))
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    sync_status: Mapped[SyncStatus] = mapped_column(Enum(SyncStatus), default=SyncStatus.pending, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class ExitApiCallLog(Base):
    __tablename__ = "exit_api_call_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(Integer, index=True)
    order_number: Mapped[str] = mapped_column(String(40), index=True)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    request_body: Mapped[dict] = mapped_column(JSON, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    response_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="INICIADA", nullable=False)


class ExitApiSettings(Base):
    __tablename__ = "exit_api_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)


class CatalogAreaVisibility(Base):
    __tablename__ = "catalog_area_visibility"
    area_id: Mapped[int] = mapped_column(ForeignKey("material_areas.id"), primary_key=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(160))
    visible: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

class PickupSettings(Base):
    __tablename__ = "pickup_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    preparation_minutes: Mapped[int] = mapped_column(Integer, default=60)
    schedules: Mapped[dict | None] = mapped_column(JSON)


class CustomerQrAccess(Base):
    __tablename__ = "customer_qr_access"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=public_uuid)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    secret_ciphertext: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SearchSettings(Base):
    __tablename__ = "search_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    config: Mapped[dict] = mapped_column(JSON)


class ReplenishmentPolicy(Base, TimestampMixin):
    __tablename__ = "replenishment_policies"
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(24))
    scope_key: Mapped[str] = mapped_column(String(100))
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (UniqueConstraint("scope", "scope_key"),)


class ReplenishmentScenario(Base, TimestampMixin):
    __tablename__ = "replenishment_scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    name: Mapped[str] = mapped_column(String(160), default="Simulación sin guardar")
    saved: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    source_snapshot: Mapped[dict] = mapped_column(JSON)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    filters: Mapped[dict] = mapped_column(JSON)
    policies_snapshot: Mapped[list] = mapped_column(JSON)
    temporary_parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)


class ReplenishmentDelegationCalculation(Base):
    """One shared, published calculation per operational delegation."""
    __tablename__ = "replenishment_delegation_calculations"
    delegation: Mapped[str] = mapped_column(String(2), primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("replenishment_scenarios.id", ondelete="CASCADE"), index=True)


class ReplenishmentResult(Base):
    __tablename__ = "replenishment_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("replenishment_scenarios.id"), index=True)
    sku: Mapped[str] = mapped_column(String(50), index=True)
    delegation: Mapped[str] = mapped_column(String(2))
    payload: Mapped[dict] = mapped_column(JSON)
    filter_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (UniqueConstraint("scenario_id", "sku", "delegation"),
        Index("ix_replenishment_results_scenario_delegation_sku", "scenario_id", "delegation", "sku"),)


class ReplenishmentJob(Base, TimestampMixin):
    __tablename__ = "replenishment_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", index=True)
    phase: Mapped[str] = mapped_column(String(200), default="Esperando turno de cálculo")
    request: Mapped[dict] = mapped_column(JSON)
    article_limit: Mapped[int] = mapped_column(Integer)
    total_articles: Mapped[int] = mapped_column(Integer, default=0)
    processed_articles: Mapped[int] = mapped_column(Integer, default=0)
    total_batches: Mapped[int] = mapped_column(Integer, default=0)
    completed_batches: Mapped[int] = mapped_column(Integer, default=0)
    scenario_id: Mapped[int | None] = mapped_column(ForeignKey("replenishment_scenarios.id"), unique=True)
    worker_token: Mapped[str | None] = mapped_column(String(36))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class ReplenishmentBatch(Base):
    __tablename__ = "replenishment_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("replenishment_jobs.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    codes: Mapped[list] = mapped_column(JSON)
    source: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint("job_id", "number"),)


class ReplenishmentAdjustment(Base):
    __tablename__ = "replenishment_adjustments"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("replenishment_scenarios.id"), index=True)
    result_id: Mapped[int] = mapped_column(ForeignKey("replenishment_results.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(String(500))
    previous: Mapped[dict] = mapped_column(JSON)
    changes: Mapped[dict] = mapped_column(JSON)


class LoginAppearance(Base):
    __tablename__ = "login_appearance"
    id: Mapped[int] = mapped_column(primary_key=True)
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary)
    revision: Mapped[str] = mapped_column(String(36), default=public_uuid)


class ReplenishmentSettings(Base, TimestampMixin):
    __tablename__ = "replenishment_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    article_limit: Mapped[int] = mapped_column(Integer, default=20000)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class OperatorAccess(Base, TimestampMixin):
    __tablename__ = "operator_access"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    exit_code: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    permissions: Mapped[dict] = mapped_column(JSON, default=dict)


class OrderLinePlanning(Base, TimestampMixin):
    __tablename__ = "order_line_planning"
    order_key: Mapped[str] = mapped_column(String(180), primary_key=True)
    lines: Mapped[dict] = mapped_column(JSON, default=dict)


class LinePlanningSettings(Base):
    __tablename__ = "line_planning_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_days: Mapped[int] = mapped_column(Integer, default=1)


class SalesOrderSeriesAssignment(Base, TimestampMixin):
    __tablename__ = "sales_order_series_assignments"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_code: Mapped[int] = mapped_column(Integer)
    delegation_code: Mapped[str] = mapped_column(String(2))
    document_type: Mapped[str] = mapped_column(String(10), default="PedV")
    series_code: Mapped[str] = mapped_column(String(100))
    series_description: Mapped[str] = mapped_column(Text, default="")
    delegation_name: Mapped[str] = mapped_column(String(200), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    __table_args__ = (
        UniqueConstraint("company_code", "delegation_code", "document_type", "series_code"),
        CheckConstraint("document_type = 'PedV'", name="ck_sales_order_series_document_type"),
        CheckConstraint("length(delegation_code) = 2", name="ck_sales_order_series_delegation_code"),
        Index("uq_active_sales_order_series_delegation", "company_code", "delegation_code", "document_type",
            unique=True, postgresql_where=text("active = true"), sqlite_where=text("active = 1")),
    )


class ScreenRefreshSettings(Base):
    __tablename__ = "screen_refresh_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=5, nullable=False)


class OrderDeliveryNote(Base):
    __tablename__ = "order_delivery_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    company_code: Mapped[int] = mapped_column(Integer)
    year: Mapped[int] = mapped_column(Integer)
    series: Mapped[str] = mapped_column(String(100))
    number: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40))
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("company_code", "year", "series", "number"),)


class OrderDeliveryNoteLine(Base):
    __tablename__ = "order_delivery_note_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_note_id: Mapped[int] = mapped_column(ForeignKey("order_delivery_notes.id"), index=True)
    line_number: Mapped[str] = mapped_column(String(40))
    order_item_id: Mapped[int | None] = mapped_column(ForeignKey("order_items.id"), index=True)
    sku: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    warning: Mapped[str | None] = mapped_column(String(300))
    __table_args__ = (UniqueConstraint("delivery_note_id", "line_number"),)


class OrderPickup(Base):
    __tablename__ = "order_pickups"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    confirmed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observation: Mapped[str | None] = mapped_column(String(1000))


class OrderPickupLine(Base):
    __tablename__ = "order_pickup_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    pickup_id: Mapped[int] = mapped_column(ForeignKey("order_pickups.id"), index=True)
    delivery_line_id: Mapped[int] = mapped_column(ForeignKey("order_delivery_note_lines.id"), unique=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class OrderEmailSettings(Base, TimestampMixin):
    __tablename__ = "order_email_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    configuration: Mapped[dict] = mapped_column(JSON, default=dict)
    password_ciphertext: Mapped[str | None] = mapped_column(Text)


class CustomerOrderEmailSetting(Base, TimestampMixin):
    __tablename__ = "customer_order_email_settings"
    customer_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    email1_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email2_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class OrderEmailCheckpoint(Base):
    __tablename__ = "order_email_checkpoints"
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[str] = mapped_column(String(120))
    revision: Mapped[int] = mapped_column(Integer, default=0)


class OrderEmailDelivery(Base):
    __tablename__ = "order_email_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    completed_slots: Mapped[list] = mapped_column(JSON, default=list)
    diagnostic: Mapped[dict | None] = mapped_column(JSON)
    tracking_token_ciphertext: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("order_id", "revision", name="uq_order_email_revision"),)


# Keep the light read projection in the same transaction as manual result changes.
from .replenishment_read_model import install_events
install_events(ReplenishmentResult)


class HomeBannerSettings(Base):
    __tablename__ = 'home_banner_settings'
    id: Mapped[int] = mapped_column(primary_key=True)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=5)
    revision: Mapped[str] = mapped_column(String(36), default=public_uuid)


class HomeBannerSlide(Base):
    __tablename__ = 'home_banner_slides'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=public_uuid)
    position: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    alt: Mapped[str] = mapped_column(String(200), default='Información de Bermúdez Ulloa')
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary)


class IncidentType(Base):
    __tablename__ = 'logistics_incident_types'
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    configuration: Mapped[dict] = mapped_column(JSON)


class IncidentFlowVersion(Base):
    __tablename__='logistics_incident_flow_versions'
    __table_args__=(UniqueConstraint('type_code','number'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    type_code: Mapped[str] = mapped_column(String(40),index=True)
    number: Mapped[int] = mapped_column(Integer)
    configuration: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())
    note: Mapped[str] = mapped_column(Text,default='')
    legacy: Mapped[bool] = mapped_column(Boolean,default=False)


class IncidentFlowChange(Base):
    __tablename__='logistics_incident_flow_changes'
    id: Mapped[int] = mapped_column(primary_key=True)
    type_code: Mapped[str] = mapped_column(String(40),index=True)
    flow_version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(30))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())


class IncidentSequence(Base):
    __tablename__ = 'logistics_incident_sequences'
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class LogisticsIncident(Base):
    __tablename__ = 'logistics_incidents'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=public_uuid)
    number: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    type_code: Mapped[str] = mapped_column(String(40), index=True)
    delegation_id: Mapped[str] = mapped_column(String(80), index=True)
    delegation_name: Mapped[str] = mapped_column(String(160))
    destination_id: Mapped[str | None] = mapped_column(String(80))
    document: Mapped[str] = mapped_column(String(160), default='')
    description: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(160))
    priority: Mapped[str] = mapped_column(String(20), default='NORMAL')
    needed_on: Mapped[date | None] = mapped_column(Date)
    creator_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), index=True)
    status: Mapped[str] = mapped_column(String(20), default='DRAFT', index=True)
    stage_index: Mapped[int] = mapped_column(Integer, default=-1)
    assignment_version: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    workflow: Mapped[dict] = mapped_column(JSON)
    lines: Mapped[list] = mapped_column(JSON)
    resolution_document: Mapped[str] = mapped_column(String(160), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class IncidentEvent(Base):
    __tablename__ = 'logistics_incident_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey('logistics_incidents.id'), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    action: Mapped[str] = mapped_column(String(30))
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentAttachment(Base):
    __tablename__ = 'logistics_incident_attachments'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=public_uuid)
    incident_id: Mapped[str] = mapped_column(ForeignKey('logistics_incidents.id'), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey('users.id'))
    stage_index: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(180))
    media_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentEmail(Base):
    __tablename__ = 'logistics_incident_emails'
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey('logistics_incidents.id'), index=True)
    assignment_version: Mapped[int] = mapped_column(Integer)
    recipient_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    recipient: Mapped[str] = mapped_column(String(254))
    stage: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(30), default='PENDING', index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    diagnostic: Mapped[dict | None] = mapped_column(JSON)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint('incident_id','assignment_version','recipient_id'),)


class RedistributionJob(Base, TimestampMixin):
    __tablename__ = 'redistribution_jobs'
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=public_uuid)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    status: Mapped[str] = mapped_column(String(16), default='QUEUED', index=True)
    phase: Mapped[str] = mapped_column(String(200), default='Esperando turno de redistribución')
    request: Mapped[dict] = mapped_column(JSON)
    snapshot: Mapped[list] = mapped_column(JSON)
    initialized: Mapped[bool] = mapped_column(Boolean, default=False)
    total_articles: Mapped[int] = mapped_column(Integer, default=0)
    processed_articles: Mapped[int] = mapped_column(Integer, default=0)
    total_batches: Mapped[int] = mapped_column(Integer, default=0)
    completed_batches: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    result_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    worker_token: Mapped[str | None] = mapped_column(String(36))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class RedistributionBatch(Base):
    __tablename__ = 'redistribution_batches'
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey('redistribution_jobs.id'), index=True)
    number: Mapped[int] = mapped_column(Integer)
    codes: Mapped[list] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (UniqueConstraint('job_id', 'number'),)


class DelegationWarehouse(Base, TimestampMixin):
    __tablename__ = 'delegation_warehouses'
    company_code: Mapped[int] = mapped_column(Integer, primary_key=True)
    delegation_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    warehouse_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    delegation_name: Mapped[str] = mapped_column(String(200))
    warehouse_name: Mapped[str] = mapped_column(String(200))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    use_for_stock: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    __table_args__ = (Index('uq_delegation_warehouses_primary','company_code','delegation_code',unique=True,
        postgresql_where=text('is_primary = true'),sqlite_where=text('is_primary = 1')),)


class LabelPrinterPreference(Base, TimestampMixin):
    __tablename__ = 'label_printer_preferences'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    printer_name: Mapped[str] = mapped_column(String(240), default='')
    dpi: Mapped[int] = mapped_column(Integer, default=203)


class LabelArticleSettings(Base, TimestampMixin):
    __tablename__ = "label_article_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    exclude_kardex: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class LabelArticleRule(Base, TimestampMixin):
    __tablename__ = "label_article_rules"
    scope: Mapped[str] = mapped_column(String(10), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class LabelMovementSetting(Base, TimestampMixin):
    __tablename__ = 'label_movement_settings'
    movement_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    configuration: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)


class LabelUserPrinter(Base, TimestampMixin):
    __tablename__ = 'label_user_printers'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    movement_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    printer_name: Mapped[str] = mapped_column(String(240), default='')
    dpi: Mapped[int] = mapped_column(Integer, default=203)


class InterchangeLabelPolicy(Base, TimestampMixin):
    __tablename__ = 'interchange_label_policies'
    company_code: Mapped[int] = mapped_column(Integer, primary_key=True)
    delegation_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    zone: Mapped[str] = mapped_column(String(10), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    automatic: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)


class InterchangeLabelJob(Base, TimestampMixin):
    __tablename__ = 'interchange_label_jobs'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=public_uuid)
    automatic_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    company_code: Mapped[int] = mapped_column(Integer, index=True)
    warehouse_code: Mapped[str] = mapped_column(String(40))
    delegation_code: Mapped[str] = mapped_column(String(40))
    zone: Mapped[str] = mapped_column(String(10))
    document: Mapped[dict] = mapped_column(JSON)
    pdf: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(20), default='PENDING', index=True)
    error: Mapped[str | None] = mapped_column(Text)
    copies: Mapped[int] = mapped_column(Integer, default=1)
    label_count: Mapped[int] = mapped_column(Integer, default=0)

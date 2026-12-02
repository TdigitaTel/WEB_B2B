"""Resolve label images consistently from the configured product-image source."""
import logging
from sqlalchemy import select
from .models import Product
from .config import settings

logger=logging.getLogger(__name__)


def load_images(db,skus,fetch_product_image):
    thumbnails={}
    for sku in dict.fromkeys(skus):
        product=db.scalar(select(Product).where(Product.sku==sku))
        image=product.image_data if product and settings.product_image_source!='sqlserver' else None
        if not image and settings.product_image_source!='postgres':
            try:image=fetch_product_image(sku)
            except Exception:logger.warning('Miniatura no disponible para etiqueta %s',sku)
        thumbnails[sku]=image
    return thumbnails

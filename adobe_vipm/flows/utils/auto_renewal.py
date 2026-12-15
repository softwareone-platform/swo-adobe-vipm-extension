"""
Which items of an order turn on auto-renewal that Adobe cannot apply.

Adobe refuses with error 3120 any update that enables auto-renewal for an item that
cannot auto-renew. Support per item comes from the ``auto_renew_supported`` flag of the
Airtable SKU mapping. Configuration orders are checked both at validation and at
fulfilment, so the order is refused before any update reaches Adobe.
"""

from typing import Any

from adobe_vipm.adobe.client import get_adobe_client
from adobe_vipm.airtable.models import get_adobe_product_by_marketplace_sku


def get_auto_renewal_unsupported_items(
    order: dict[str, Any],
    authorization_id: str,
    adobe_customer_id: str,
    market_segment: str,
) -> list[str]:
    """
    Return the names of the items whose auto-renewal the order turns on but Adobe cannot.

    A subscription whose Adobe auto-renewal is already enabled is not changed by the
    order and is skipped. An item missing from the SKU mapping raises
    ``AdobeProductNotFoundError``.

    Args:
        order: MPT Configuration order with its subscriptions and their lines.
        authorization_id: MPT authorization id of the order.
        adobe_customer_id: Adobe customer id of the agreement.
        market_segment: Adobe market segment of the product.

    Returns:
        The item names, in order; empty when the order can be applied.
    """
    adobe_client = get_adobe_client()
    unsupported_items: list[str] = []
    for subscription in order["subscriptions"]:
        if not subscription["autoRenew"]:
            continue
        adobe_subscription = adobe_client.get_subscription(
            authorization_id, adobe_customer_id, subscription["externalIds"]["vendor"]
        )
        if adobe_subscription["autoRenewal"]["enabled"]:
            continue
        unsupported_items.extend(
            line["item"]["name"]
            for line in subscription["lines"]
            if not get_adobe_product_by_marketplace_sku(
                line["item"]["externalIds"]["vendor"], market_segment
            ).auto_renew_supported
        )
    return unsupported_items

import datetime as dt
import logging

from mpt_extension_sdk.mpt_http.utils import find_first

from adobe_vipm.adobe.constants import AdobeSubscriptionStatus
from adobe_vipm.adobe.utils import get_item_by_subcription_id
from adobe_vipm.flows.constants import (
    TEMPLATE_SUBSCRIPTION_AUTORENEWAL_DISABLE,
    TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE,
    TEMPLATE_SUBSCRIPTION_EXPIRED,
)
from adobe_vipm.flows.utils.customer import (
    get_customer_consumables_discount_level,
    get_customer_licenses_discount_level,
)
from adobe_vipm.flows.utils.notification import notify_discount_level_error
from adobe_vipm.utils import get_partial_sku

logger = logging.getLogger(__name__)


def get_subscription_by_line_and_item_id(
    subscriptions: list[dict],
    item_id: str,
    line_id: str,
) -> dict | None:
    """
    Return a subscription by line id and sku.

    Args:
        subscriptions: a list of subscription objects.
        item_id: the item SKU
        line_id: the id of the order line that should contain the given SKU.

    Returns:
        The corresponding subscription if it is found, None otherwise.
    """
    for subscription in subscriptions:
        item = find_first(
            lambda line: line["id"] == line_id and line["item"]["id"] == item_id,
            subscription["lines"],
        )

        if item:
            return subscription

    return None


def get_adobe_subscription_id(subscription: dict) -> str | None:
    """
    Return the value of the subscription id from the subscription.

    Args:
        subscription: the subscription object from which extract the adobe subscription id.

    Returns:
        The value of the subscription id parameter if found, None otherwise.
    """
    return subscription.get("externalIds", {}).get("vendor")


def is_transferring_item_expired(item: dict) -> bool:
    """
    Checks if the transferring item is expired.

    Args:
        item: Adobe transfer item.

    Returns:
        True if the item is expired.
    """
    if "status" in item and item["status"] == AdobeSubscriptionStatus.INACTIVE:
        return True

    renewal_date = dt.date.fromisoformat(item["renewalDate"])
    return dt.datetime.now(tz=dt.UTC).date() > renewal_date


def are_all_transferring_items_expired(adobe_items: list[dict]) -> bool:
    """
    Check if all Adobe subscriptions to be transferred are expired.

    Args:
        adobe_items: List of adobe items to be transferred. must be extracted.

    Returns:
        True if all Adobe subscriptions are expired, False otherwise.
    """
    return all(is_transferring_item_expired(item) for item in adobe_items)


def is_adobe_subscription_inactive(subscriptions: dict, subscription_id: str | None) -> bool:
    """
    Checks that Adobe lists the given subscription as inactive.

    Args:
        subscriptions: Adobe subscriptions of the customer.
        subscription_id: Adobe subscription id.

    Returns:
        True if the subscription is listed and inactive, False otherwise.
    """
    adobe_subscription = get_item_by_subcription_id(subscriptions["items"], subscription_id)
    return adobe_subscription.get("status") == AdobeSubscriptionStatus.INACTIVE


def get_transfer_item_sku_by_subscription(trf: dict, sub_id: str) -> str | None:
    """
    Retrieves item Adobe sku from transfer related to subscription.

    Args:
        trf: Adobe transfer.
        sub_id: Adobe subscription id.

    Returns:
        Adobe offer id
    """
    item = find_first(lambda sub: sub["subscriptionId"] == sub_id, trf["lineItems"])
    return item.get("offerId") if item else None


def is_consumables_sku(sku: str) -> bool:
    """
    Checks if Adobe sku is consumable.

    Args:
        sku: Adobe sku.

    Returns:
        If is consumable.
    """
    return sku[10] == "T"


def get_sku_with_discount_level(sku: str, customer: dict, *, notify: bool = True) -> str:
    """
    Converts cutted sku (MPT Item sku) to Adobe sku with discount level.

    Args:
        sku: cutted Adobe sku without discount level.
        customer: Adobe customer
        notify: Whether to notify operations when the customer has no discount
            level and the base level is assumed. Best-effort callers that run on
            every draft validation pass False to avoid repeated alerts.

    Returns:
        Sku with proper discount level based on Adobe customer's discount level.
    """
    is_consumable = is_consumables_sku(sku)
    discount_level = (
        get_customer_consumables_discount_level(customer)
        if is_consumable
        else get_customer_licenses_discount_level(customer)
    )
    # FIXME: Workaround for MPT-18860. Adobe does not always return the discount level
    #  (e.g. consumables when 3YC is applied only for licenses). Default to the base level for
    #  the offer type ("T1" for consumables, "01" for licenses) so the agreement sync does not
    #  fail. Should be removed after Adobe side fix the issue.
    if not discount_level:
        discount_level = "T1" if is_consumable else "01"
        logger.warning(
            "Customer %s has no discount level, defaulting to level %s",
            customer.get("customerId"),
            discount_level,
        )
        if notify:
            notify_discount_level_error(sku, customer)

    return f"{sku[0:10]}{discount_level}{sku[12:]}"


def get_price_item_by_line_sku(prices: dict, line_sku: str) -> dict | None:
    """
    Retrives price item related to the Adobe sku.

    Args:
        prices: Price items.
        line_sku: Item sku to search for.

    Returns:
        Price item.
    """
    return find_first(
        lambda price_item: price_item[0].startswith(line_sku),
        list(prices.items()),
    )


def get_subscription_by_line_subs_id(subscriptions, line):
    """
    Get the subscription by line subscription id.

    Args:
        subscriptions: The subscriptions of the agreement.
        line: The line of the order.
    """
    subscription = find_first(
        lambda subscription: subscription["id"] == line["subscription"]["id"], subscriptions
    )
    return subscription and subscription["externalIds"]["vendor"]


def get_template_name_by_subscription(adobe_subscription):
    """
    Get the template name by subscription.

    Args:
        adobe_subscription: The Adobe subscription.

    Returns:
        The template name.
    """
    if adobe_subscription.get("status") == AdobeSubscriptionStatus.INACTIVE:
        return TEMPLATE_SUBSCRIPTION_EXPIRED

    if adobe_subscription.get("autoRenewal", {}).get("enabled"):
        return TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE
    return TEMPLATE_SUBSCRIPTION_AUTORENEWAL_DISABLE


def is_same_product(offer_id: str | None, other_offer_id: str | None) -> bool:
    """
    Tell whether two Adobe offerIds are for the same product (same partial SKU).

    Args:
        offer_id: Adobe offerId, or None.
        other_offer_id: Adobe offerId to compare with, or None.

    Returns:
        False when either offerId is missing, otherwise whether their partial SKUs match.
    """
    if not offer_id or not other_offer_id:
        return False
    return get_partial_sku(offer_id) == get_partial_sku(other_offer_id)


def get_offer_id_at_customer_level(offer_id: str, customer: dict | None) -> str | None:
    """
    Return offer_id at the customer's discount level for its offer type, or None if unknown.

    Unlike get_sku_with_discount_level, a level Adobe does not return is not
    defaulted to the base level (MPT-18860), so callers comparing levels never
    report an unknown level as a difference.

    Args:
        offer_id: Full Adobe offerId, including its discount level.
        customer: Adobe customer, or None when it was not retrieved.

    Returns:
        The offerId with the customer's discount level, or None when the customer,
        its discounts or level, or the offerId's level position is missing.
    """
    if not customer or not customer.get("discounts") or len(offer_id) < 12:
        return None
    discount_level = (
        get_customer_consumables_discount_level(customer)
        if is_consumables_sku(offer_id)
        else get_customer_licenses_discount_level(customer)
    )
    if not discount_level:
        return None
    return f"{offer_id[:10]}{discount_level}{offer_id[12:]}"

import copy
import functools
from collections.abc import Collection
from typing import Any

from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.mpt import get_product_onetime_items_by_ids
from mpt_extension_sdk.mpt_http.utils import find_first

from adobe_vipm.adobe.dataclasses import ReturnableOrderInfo
from adobe_vipm.flows.constants import ItemTermsModel, OrderType
from adobe_vipm.flows.utils.customer import is_new_customer
from adobe_vipm.utils import get_partial_sku

type MPTOrder = dict[str, Any]
type OrderLine = dict[str, Any]
type OrderLines = list[OrderLine]


def get_adobe_order_id(order: MPTOrder) -> str | None:
    """
    Retrieve the Adobe order identifier from the order vendor external id.

    Args:
        order: The order from which the Adobe order id should be retrieved.

    Returns:
        The Adobe order identifier or None if it is not set.
    """
    adobe_order_id: str | None = order.get("externalIds", {}).get("vendor")
    return adobe_order_id


def set_adobe_order_id(order: MPTOrder, adobe_order_id: str) -> MPTOrder:
    """
    Set Adobe order identifier as the order vendor external id attribute.

    Args:
        order: The order for which the Adobe order id should be set.
        adobe_order_id: Adobe order id.

    Returns:
        Updated MPT order.
    """
    updated_order = copy.deepcopy(order)
    updated_order["externalIds"] = updated_order.get("externalIds", {}) | {"vendor": adobe_order_id}
    return updated_order


def is_purchase_order(order: MPTOrder) -> bool:
    """
    Check if the order is a real purchase order or a subscriptions transfer order.

    Args:
        order: The order to check.

    Returns:
        True if it is a real purchase order, False otherwise.
    """
    return order["type"] == OrderType.PURCHASE and is_new_customer(order)


def is_transfer_order(order: MPTOrder) -> bool:
    """
    Check if the order is a subscriptions transfer order.

    Args:
        order: The order to check.

    Returns:
        True if it is a subscriptions transfer order, False otherwise.
    """
    return order["type"] == OrderType.PURCHASE and not is_new_customer(order)


def is_change_order(order: MPTOrder) -> bool:
    """
    Cheks if it is a change MPT order.

    Args:
        order: MPT order.

    Returns:
        True if MPT order has type Change.
    """
    return bool(order["type"] == OrderType.CHANGE)


def is_termination_order(order: MPTOrder) -> bool:
    """
    Cheks if it is a termination MPT order.

    Args:
        order: MPT order.

    Returns:
        True if MPT order has type Terminate.
    """
    return bool(order["type"] == OrderType.TERMINATION)


def is_configuration_order(order: MPTOrder) -> bool:
    """
    Cheks if it is a configuration MPT order.

    Args:
        order: MPT order.

    Returns:
        True if MPT order has type Configuration.
    """
    return bool(order["type"] == OrderType.CONFIGURATION)


def is_administrative_item(catalog_item: dict[str, Any]) -> bool:
    """
    Checks if the MPT item is an administrative one-time item with no quantity.

    Such items, for example the renewal marker without line changes or Reseller
    Transfer, have no counterpart in the Adobe SKU catalog.

    Args:
        catalog_item: MPT catalog item, including its terms and quantityNotApplicable.

    Returns:
        True if the item is one-time and has no quantity, False otherwise.
    """
    is_one_time = catalog_item["terms"]["model"] == ItemTermsModel.ONE_TIME
    return bool(is_one_time and catalog_item.get("quantityNotApplicable"))


def get_administrative_item_ids(
    client: MPTClient, product_id: str, lines: list[dict[str, Any]]
) -> set[str]:
    """
    Returns the ids of the administrative one-time items referenced by the lines.

    Order and agreement lines do not carry the item terms, so the items are read
    from the catalog in one call. No call is made when there are no lines.

    Args:
        client: The client to consume the MPT API.
        product_id: MPT product id the items belong to.
        lines: MPT order or agreement lines.

    Returns:
        Ids of the line items that are administrative one-time items.
    """
    item_ids = sorted({line["item"]["id"] for line in lines})
    if not item_ids:
        return set()

    one_time_items = get_product_onetime_items_by_ids(client, product_id, item_ids)
    return {
        catalog_item["id"]
        for catalog_item in one_time_items
        if is_administrative_item(catalog_item)
    }


def _is_line_excluded(line: dict[str, Any], excluded_item_ids: Collection[str]) -> bool:
    return line["item"]["id"] in excluded_item_ids


def split_downsizes_upsizes_new(
    order: MPTOrder, excluded_item_ids: Collection[str] = ()
) -> tuple[OrderLines, OrderLines, OrderLines]:
    """
    Splits MPT order lines to lines that are dowsizes, upsizes and net new.

    Lines whose item is in excluded_item_ids are left out, so administrative items
    that are not Adobe products are never resolved against the SKU catalog.

    Args:
        order: The order which lines must be split.
        excluded_item_ids: Ids of the items whose lines are left out.

    Returns:
        A tuple where the first element is a list of items to downsize, the second
        a list of items to upsize and third is a list of new lines.
    """
    downsize_lines, upsize_lines, new_lines = [], [], []

    lines = [line for line in order["lines"] if not _is_line_excluded(line, excluded_item_ids)]
    for line in lines:
        if line["quantity"] < line["oldQuantity"]:
            downsize_lines.append(line)
        elif line["oldQuantity"] and line["oldQuantity"] > 0:
            upsize_lines.append(line)
        else:
            new_lines.append(line)

    return downsize_lines, upsize_lines, new_lines


def get_order_line_by_sku(order: MPTOrder, sku: str) -> OrderLine | None:
    """
    Returns an order line object by sku or None if not found.

    Args:
        order: The order from which the line must be retrieved.
        sku: Full Adobe Item SKU, including discount level

    Returns:
        The line object or None if not found.
    """
    # important to have `in` here, since line items contain cut Adobe Item SKU
    # and sku is a full Adobe Item SKU including discount level
    order_line: OrderLine | None = find_first(
        lambda line: line["item"]["externalIds"]["vendor"] in sku,
        order["lines"],
    )
    return order_line


def has_order_line_updated(
    order_lines: list[dict[str, Any]],
    adobe_items: list[dict[str, Any]],
    quantity_field: str,
) -> bool:
    """
    Compare order lines and Adobe items to be transferred.

    Args:
        order_lines: List of order lines
        adobe_items: List of adobe items to be transferred.
        quantity_field: The name of the field that contains the quantity depending on the
        provided `adobe_object` argument.

    Returns:
        True if order line is not equal to adobe items, False otherwise.
    """
    order_line_map = {
        order_line["item"]["externalIds"]["vendor"]: order_line["quantity"]
        for order_line in order_lines
    }

    adobe_items_map = {
        get_partial_sku(adobe_item["offerId"]): adobe_item[quantity_field]
        for adobe_item in adobe_items
    }
    return order_line_map != adobe_items_map


def set_order_error(order: MPTOrder, error: dict[str, Any]) -> MPTOrder:
    """
    Sets error in MPT order.

    Args:
        order: MPT order.
        error: error (id, message).

    Returns:
        Updated MPT order.
    """
    updated_order = copy.deepcopy(order)
    updated_order["error"] = error
    return updated_order


def reset_order_error(order: MPTOrder) -> MPTOrder:
    """
    Resets error in MPT order.

    Args:
        order: MPT order.

    Returns:
        Updated MPT order.
    """
    updated_order = copy.deepcopy(order)
    updated_order["error"] = None
    return updated_order


def set_template(order: MPTOrder, template: dict[str, Any]) -> MPTOrder:
    """
    Sets template in MPT order.

    Args:
        order: MPT order.
        template: MPT tempate to setup. Contains id property

    Returns:
        Updated MPT order.
    """
    updated_order = copy.deepcopy(order)
    updated_order["template"] = template
    return updated_order


def get_one_time_skus(client: MPTClient, order: MPTOrder) -> list[str]:
    """
    Get tge SKUs from the order lines that correspond to One-Time items.

    Args:
        client: The client to consume the MPT API.
        order: The order from which the One-Time items SKUs must be extracted.

    Returns:
        List of One-Time SKUs.
    """
    one_time_items = get_product_onetime_items_by_ids(
        client,
        order["agreement"]["product"]["id"],
        [line["item"]["id"] for line in order["lines"]],
    )
    return [catalog_item["externalIds"]["vendor"] for catalog_item in one_time_items]


def _has_reference_order(reference_order_id: str, return_order: dict[str, Any]) -> bool:
    return bool(return_order["referenceOrderId"] == reference_order_id)


def map_returnable_to_return_orders(
    returnable_orders: list[ReturnableOrderInfo], return_orders: list[dict[str, Any]]
) -> list[tuple[ReturnableOrderInfo, dict[str, Any] | None]]:
    """
    Maps Adobe returnable orders to Adobe return order.

    Args:
        returnable_orders: Adobe returnable orders.
        return_orders: Adobe return orders.

    Returns:
        Pairs of each returnable order and its return order, or None when it has none.
    """
    mapped = []
    for returnable_order in returnable_orders:
        return_order = find_first(
            functools.partial(_has_reference_order, returnable_order.order["orderId"]),
            return_orders,
        )
        mapped.append((returnable_order, return_order))

    return mapped

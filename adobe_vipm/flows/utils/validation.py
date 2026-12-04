from adobe_vipm.flows.constants import (
    MARKET_SEGMENT_GOVERNMENT,
    MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY,
    PARAM_REQUIRED_CUSTOMER_ORDER,
    AgreementType,
    Param,
    RenewalPath,
)
from adobe_vipm.flows.errors import GovernmentLGANotValidOrderError, GovernmentNotValidOrderError
from adobe_vipm.flows.utils.market_segment import (
    get_market_segment,
    is_large_government_agency_type,
)
from adobe_vipm.flows.utils.parameter import (
    get_ordering_parameter,
    get_renewal_payload,
    get_switch_payload,
    is_ordering_param_required,
)
from adobe_vipm.flows.utils.subscription import is_adobe_subscription_inactive


def validate_subscription_and_returnable_orders(
    adobe_client, context, line, subscription_id, return_orders=None
):
    """
    Validates if the subscription is active and has valid returnable orders.

    Returnable orders are the orders that has been created in a period
    of 2 weeks before the current date. Their returnable quantity is Adobe's current
    ``remainingQuantity`` (or what the MPT order already returned from them), and
    together they must cover the whole quantity of the subscription.

    Args:
        adobe_client (MPTClient): The Adobe client instance
        context (Context): The context object
        line (dict): The order line to validate
        subscription_id (str): Subscription ID to validate
        return_orders (list[dict] | None): Optional return orders to pass to
        get_returnable_orders_by_sku

    Returns:
        tuple: (is_valid, returnable_orders)
        - is_valid: True if validation passed, False otherwise
        - returnable_orders: List of returnable orders if validation passed, None otherwise
    """
    subscriptions = adobe_client.get_subscriptions(
        context.authorization_id,
        context.adobe_customer_id,
    )

    if is_adobe_subscription_inactive(subscriptions, subscription_id):
        return True, []

    returnable_orders = adobe_client.get_returnable_orders_by_subscription_id(
        context.authorization_id,
        context.adobe_customer_id,
        subscription_id,
        context.adobe_customer["cotermDate"],
        return_orders=return_orders,
    )

    if not returnable_orders:
        return False, []

    if not _has_valid_returnable_quantity(line, returnable_orders):
        return False, []

    return True, returnable_orders


def _has_valid_returnable_quantity(line, returnable_orders):
    delta = line["oldQuantity"] - line["quantity"]
    total_quantity_returnable = sum(roi.quantity for roi in returnable_orders)
    return delta == total_quantity_returnable


# TODO: rename it? doesn't make sense the naming, since it check that parameters are marked as
# required
def is_purchase_validation_enabled(order: dict) -> bool:
    """
    Checks if customer parameters are marked as required.

    Args:
        order: MPT Order

    Returns:
        if all customer parameters marked as required
    """
    return all(
        is_ordering_param_required(order, param_external_id)
        for param_external_id in PARAM_REQUIRED_CUSTOMER_ORDER
    )


def is_migrate_customer(order: dict) -> bool:
    """
    Checks if order is a VIP -> VIPM migration order.

    Args:
        order: MPT order

    Returns:
        if parameter of Agreement Type is marked as 'Migrate'
    """
    agreement_type = get_ordering_parameter(order, Param.AGREEMENT_TYPE.value).get("value")
    return agreement_type == AgreementType.MIGRATE.value and is_ordering_param_required(
        order, Param.MEMBERSHIP_ID
    )


def is_reseller_change(order: dict) -> bool:
    """
    Checks if order is a transfer order from another distributor.

    Args:
        order: MPT order

    Returns:
        if parameter of Agreement Type is marked as 'Transfer'
    """
    agreement_type = get_ordering_parameter(order, Param.AGREEMENT_TYPE).get("value")
    return agreement_type == AgreementType.TRANSFER.value and is_ordering_param_required(
        order, Param.CHANGE_RESELLER_CODE
    )


def is_switch_order(order: dict) -> bool:
    """
    Checks if order is a change order for a mid-term upgrade (SWITCH).

    Args:
        order: MPT order.

    Returns:
        if the switch payload ordering parameter is set.
    """
    return bool(get_switch_payload(order))


def is_renewal_order(order: dict) -> bool:
    """
    Checks if order is a change order for an at-anniversary renewal.

    Args:
        order: MPT order.

    Returns:
        if the renewal payload ordering parameter is set.
    """
    return bool(get_renewal_payload(order))


def is_renew_now_order(order: dict) -> bool:
    """
    Checks if order is a change order for a renew-now (early) renewal.

    Args:
        order: MPT order.

    Returns:
        if the renewal payload ordering parameter is set with renewalPath "now".
    """
    payload = get_renewal_payload(order)
    return bool(payload) and payload.get("renewalPath") == RenewalPath.NOW


def validate_government_lga_data(order: dict, adobe_data: dict):
    """
    Validates the government order with adobe data.

    Args:
        order (dict): MPT order containing product and order information.
        adobe_data (dict): Customer information obtained from Adobe.

    Returns:
        None: If the validation is successful.

    Raises:
        GovernmentLGANotValidOrderError: If the product is LGA but the Adobe data is not.
        GovernmentNotValidOrderError: If the product is NOT LGA but the Adobe data is.
    """
    product_id = order["product"]["id"]
    market_segment = get_market_segment(product_id)
    if market_segment not in {MARKET_SEGMENT_GOVERNMENT, MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY}:
        return

    benefits_type = next(
        (benefit.get("type") for benefit in adobe_data.get("benefits", []) if "type" in benefit),
        None,
    )
    is_large_government_agency_data = benefits_type == "LARGE_GOVERNMENT_AGENCY"
    is_lga_product = is_large_government_agency_type(product_id)

    if is_lga_product == is_large_government_agency_data:
        return

    raise GovernmentLGANotValidOrderError if is_lga_product else GovernmentNotValidOrderError

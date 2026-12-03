"""This module contains shared functions used by the different fulfillment flows."""

import datetime as dt
import json
import logging
from collections import Counter

from django.conf import settings
from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.mpt import (
    complete_order,
    create_order_asset,
    create_subscription,
    fail_order,
    get_asset_template_by_name,
    get_order_asset_by_external_id,
    get_order_subscription_by_external_id,
    get_product_template_or_default,
    get_template_by_name,
    query_order,
    set_processing_template,
    update_agreement,
    update_agreement_subscription,
    update_order,
    update_order_asset,
    update_subscription,
)
from mpt_extension_sdk.mpt_http.wrap_http_error import MPTError as SDKMPTError
from requests.exceptions import RequestException

from adobe_vipm.adobe.client import get_adobe_client
from adobe_vipm.adobe.constants import (
    FLEX_DISCOUNT_RESULT_SUCCESS,
    MANUAL_RENEWAL_ACTION,
    ORDER_STATUS_DESCRIPTION,
    ORDER_TYPE_PREVIEW_RENEWAL,
    ORDER_TYPE_RENEWAL,
    UNRECOVERABLE_ORDER_STATUSES,
    AdobeErrorCode,
    AdobeOrderStatus,
    AdobeSubscriptionStatus,
)
from adobe_vipm.adobe.dataclasses import FlexDiscountCascade
from adobe_vipm.adobe.errors import AdobeAPIError, AdobeError
from adobe_vipm.adobe.mixins.errors import AdobeCreatePreviewError
from adobe_vipm.adobe.utils import (
    get_3yc_commitment_request,
    sanitize_company_name,
    sanitize_first_last_name,
)
from adobe_vipm.flows.constants import (
    ERR_COTERM_DATE_IN_LAST_24_HOURS,
    ERR_DUE_DATE_REACHED,
    ERR_DUPLICATED_ITEMS,
    ERR_EXISTING_ITEMS,
    ERR_FLEX_DISCOUNT_CODE_LIMIT,
    ERR_MANUAL_RENEWAL_ORDER_FAILED,
    ERR_MANUAL_RENEWAL_PREVIEW_FAILED,
    ERR_RENEWAL_SUBSCRIPTION_NOT_FOUND,
    ERR_UNEXPECTED_ADOBE_ERROR_STATUS,
    ERR_UNRECOVERABLE_ADOBE_ORDER_STATUS,
    ERR_VIPM_UNHANDLED_EXCEPTION,
    MPT_ORDER_STATUS_COMPLETED,
    MPT_ORDER_STATUS_PROCESSING,
    MPT_ORDER_STATUS_QUERYING,
    TEMPLATE_ASSET_DEFAULT,
    TEMPLATE_CONFIGURATION_AUTORENEWAL_DISABLE,
    TEMPLATE_CONFIGURATION_AUTORENEWAL_ENABLE,
    TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE,
    Param,
)
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.pipeline import Step
from adobe_vipm.flows.sync.agreement import sync_agreements_by_agreement_ids
from adobe_vipm.flows.utils import (
    get_address,
    get_adobe_customer_id,
    get_coterm_date,
    get_deployment_id,
    get_due_date,
    get_one_time_skus,
    get_order_line_by_sku,
    get_renewal_payload,
    get_subscription_by_line_and_item_id,
    is_coterm_date_within_order_creation_window,
    map_returnable_to_return_orders,
    reset_due_date,
    set_adobe_3yc_commitment_request_status,
    set_adobe_3yc_end_date,
    set_adobe_3yc_enroll_status,
    set_adobe_3yc_start_date,
    set_adobe_customer_id,
    set_adobe_order_id,
    set_coterm_date,
    set_customer_data,
    set_due_date,
    set_order_error,
    set_template,
    split_phone_number,
)
from adobe_vipm.flows.utils.customer import has_coterm_date, set_agency_type
from adobe_vipm.flows.utils.flex_discounts import (
    select_flex_discounts,
    select_renewal_flex_discounts,
)
from adobe_vipm.flows.utils.parameter import (
    get_flex_discounts_parameter,
    get_ordering_parameter,
    get_requested_flex_discount_codes,
    set_adobe_order_ids_created_parameter,
    set_flex_discounts_parameter,
    set_ordering_parameter_error,
    set_renewal_flex_discounts_parameter,
    update_agreement_params_visibility,
    update_fulfillment_parameter_value,
    update_ordering_parameter_value,
)
from adobe_vipm.flows.utils.template import get_template_data_by_adobe_subscription
from adobe_vipm.flows.utils.three_yc import set_adobe_3yc
from adobe_vipm.notifications import mpt_notify, send_exception, send_warning
from adobe_vipm.utils import get_3yc_commitment, get_partial_sku

logger = logging.getLogger(__name__)

MPT_REQUEST_ERRORS = (SDKMPTError, RequestException)


def save_adobe_order_id_and_customer_data(client, order, order_id, customer):
    """
    Save the customer data retrieved from Adobe into the corresponding ordering parameters.

    Save the Adobe order ID as the order's vendor external ID.

    Args:
        client (MPTClient): The client used to consume the MPT API.
        order (dict): The order into which the data must be saved.
        order_id (str): The Adobe order ID to store.
        customer (_type_): The Adobe customer object from which the customer
        data must be taken.

    Returns:
        dict: The updated order.
    """
    # This function is used by VIP -> VIPM transfer only so it should be moved to
    # transfer module.
    order = set_adobe_order_id(order, order_id)
    order = set_adobe_customer_id(order, customer["customerId"])

    order = set_agency_type(order, customer)

    address = customer["companyProfile"].get("address", {})
    contact = customer["companyProfile"]["contacts"][0]
    commitment = get_3yc_commitment(customer)

    customer_data = {
        Param.COMPANY_NAME.value: sanitize_company_name(customer["companyProfile"]["companyName"]),
        Param.CONTACT.value: {
            "firstName": sanitize_first_last_name(contact["firstName"]),
            "lastName": sanitize_first_last_name(contact["lastName"]),
            "email": contact["email"],
            "phone": split_phone_number(contact.get("phoneNumber"), address.get("country", "")),
        },
    }

    if address:
        customer_data[Param.ADDRESS.value] = get_address(address)

    if commitment:
        customer_data[Param.THREE_YC.value] = None
        for mq in commitment["minimumQuantities"]:
            if mq["offerType"] == "LICENSE":
                customer_data[Param.THREE_YC_LICENSES.value] = str(mq["quantity"])
            if mq["offerType"] == "CONSUMABLES":
                customer_data[Param.THREE_YC_CONSUMABLES.value] = str(mq["quantity"])

        order = set_adobe_3yc_enroll_status(order, commitment["status"])
        order = set_adobe_3yc_start_date(order, commitment["startDate"])
        order = set_adobe_3yc_end_date(order, commitment["endDate"])

    order = set_customer_data(order, customer_data)

    update_order(
        client,
        order["id"],
        parameters=order["parameters"],
        externalIds=order["externalIds"],
    )
    update_agreement(
        client, order["agreement"]["id"], externalIds={"vendor": customer["customerId"]}
    )
    return order


def save_adobe_order_id(client, order, order_id):
    """
    Sets the Adobe order ID on the provided order and updates it using the MPT client.

    Args:
        client (MPTClient): An instance of the Marketplace platform client.
        order (dict): The MPT order that needs to be updated.
        order_id (str): MPT Order Id.

    Returns:
        dict: The updated order with the order ID set in the corresponding fulfillment parameter.
    """
    order = set_adobe_order_id(order, order_id)
    update_order(client, order["id"], externalIds=order["externalIds"])
    return order


def mark_order_as_failed(mpt_client: MPTClient, order: dict, error: dict) -> dict:
    """
    Marks an MPT order as failed by resetting due date and updating its status.

    The agreement is not synchronized, see `switch_order_to_failed`.

    Args:
        mpt_client: An instance of the Marketplace platform client.
        order: The MPT order to be marked as failed.
        error: Additional notes or context related to the failure.

    Returns:
        The updated order with the appropriate status and notes.
    """
    order = reset_due_date(order)
    agreement = order["agreement"]
    order = fail_order(
        mpt_client,
        order["id"],
        error,
        parameters=order["parameters"],
    )
    order["agreement"] = agreement
    return order


def switch_order_to_failed(mpt_client: MPTClient, order: dict, error: dict) -> dict:
    """
    Marks an MPT order as failed and synchronizes its agreement.

    Args:
        mpt_client: An instance of the Marketplace platform client.
        order: The MPT order to be marked as failed.
        error: Additional notes or context related to the failure.

    Returns:
        The updated order with the appropriate status and notes.
    """
    agreement_id = order["agreement"]["id"]
    order = mark_order_as_failed(mpt_client, order, error)
    adobe_client = get_adobe_client()
    sync_agreements_by_agreement_ids(
        mpt_client, adobe_client, [agreement_id], dry_run=False, sync_prices=False
    )
    return order


def get_flex_discount_limit_error(error: Exception) -> dict | None:
    """
    Map Adobe's one-code-per-line rejection (error 2147) to its MPT validation error.

    Adobe accepts at most one flexible discount code per line item and rejects
    the submission with error 2147 otherwise. The limit is enforced before
    submitting, so this mapping is a defensive net for the case where Adobe
    still rejects the order.

    Args:
        error: The error raised by an Adobe order submission.

    Returns:
        The validation error dict when the error is Adobe's 2147, None otherwise.
    """
    if (
        isinstance(error, AdobeAPIError)
        and error.code == AdobeErrorCode.FLEX_DISCOUNT_CODE_LIMIT_EXCEEDED
    ):
        return ERR_FLEX_DISCOUNT_CODE_LIMIT.to_dict(error=error.message)
    return None


def refresh_flex_discounts_parameter(client, context: Context) -> None:
    """
    Reconcile the flexibleDiscounts parameter with the completed Adobe order.

    The codes recorded when the order was submitted (pending proposals or
    applied codes) are the requested ones: only those Adobe applied on the
    completed order (context.adobe_new_order) are kept. The MPT order is only
    updated when the parameter changed.
    """
    requested_codes = get_requested_flex_discount_codes(context.order)
    updated_order = set_flex_discounts_parameter(
        context.order, context.adobe_new_order, requested_codes=requested_codes
    )
    if updated_order != context.order:
        context.order = updated_order
        update_order(client, context.order_id, parameters=context.order["parameters"])


def switch_order_to_query(client, order, template_name=None):
    """
    Switches the status of an MPT order to 'query' and resetting due date.

    Initiating a query order process.

    Args:
        client (MPTClient): An instance of the Marketplace platform client.
        order (dict): The MPT order to be switched to 'query' status.
        template_name: The name of the template to use, if None -> use default

    Returns:
        None
    """
    template = get_product_template_or_default(
        client,
        order["agreement"]["product"]["id"],
        MPT_ORDER_STATUS_QUERYING,
        name=template_name,
    )
    order = reset_due_date(order)
    kwargs = {
        "parameters": order["parameters"],
        "template": template,
    }
    if order.get("error"):
        kwargs["error"] = order["error"]

    agreement = order["agreement"]
    order = query_order(
        client,
        order["id"],
        **kwargs,
    )
    order["agreement"] = agreement


def handle_retries(client, order, adobe_order_id, adobe_order_type="NEW"):
    """
    Handle the reprocessing of an order. If the due date is reached - fail the order.

    Args:
        client (MPTClient): an instance of the Marketplace platform client.
        order (dct): The MPT order.
        adobe_order_id (str): identifier of the Adobe order.
        adobe_order_type (str, optional): type of Adobe order (NEW or RETURN).
        Defaults to "NEW".

    Returns:
        None
    """
    due_date = get_due_date(order)
    due_date_str = due_date.strftime("%Y-%m-%d")
    if dt.datetime.now(tz=dt.UTC).date() <= due_date:
        logger.info(
            "Order %s (%s: %s) is still processing on Adobe side, wait.",
            order["id"],
            adobe_order_id,
            adobe_order_type,
        )
        return
    logger.info(
        "The order %s (%s) has reached the due date (%s).",
        order["id"],
        adobe_order_id,
        due_date_str,
    )
    reason = f"Due date is reached ({due_date_str})."
    fail_order(client, order["id"], reason, ERR_VIPM_UNHANDLED_EXCEPTION.to_dict(error=reason))
    logger.warning("Order %s has been failed: %s.", order["id"], reason)


def handle_error(
    mpt_client,
    context,
    error_data,
    *,
    is_validation=False,
    parameter=None,
):
    """Handle errors based on validation mode."""
    if is_validation:
        context.order = set_ordering_parameter_error(
            context.order,
            parameter,
            error_data,
        )
        context.validation_succeeded = False
    else:
        switch_order_to_failed(mpt_client, context.order, error_data)


def switch_order_to_completed(client, order, template_name):
    """
    Reset the retry count to zero and switch the MPT order to completed.

    Uses the completed template.

    Args:
        client (MPTClient):  an instance of the Marketplace platform client.
        order (dict): The MPT order that have to be switched to completed.
        template_name (str): MPT template name.
    """
    order = reset_due_date(order)
    template = get_product_template_or_default(
        client,
        order["agreement"]["product"]["id"],
        MPT_ORDER_STATUS_COMPLETED,
        template_name,
    )
    agreement = order["agreement"]
    order = complete_order(
        client,
        order["id"],
        template,
        parameters=order["parameters"],
    )
    order["agreement"] = agreement
    logger.info("Order %s has been completed successfully", order["id"])


def add_asset(client, adobe_subscription, order, line):
    """
    Adds an asset to the corresponding MPT order based on the provided parameters.

    Args:
        client (MPTClient): An instance of the Marketplace platform client.
        adobe_subscription (dict): A subscription object retrieved from the Adobe API.
        order (dict): The MPT order to which the subscription will be added.
        line (dict): The order line.

    """
    asset = get_order_asset_by_external_id(client, order["id"], line["subscriptionId"])
    if asset:
        logger.info(
            "Asset with external id %s already exists (%s)",
            adobe_subscription["subscriptionId"],
            asset["id"],
        )
        return asset

    order_line = get_order_line_by_sku(order, line["offerId"])
    product_id = order["agreement"]["product"]["id"]
    template = get_asset_template_by_name(client, product_id, TEMPLATE_ASSET_DEFAULT)
    asset = create_order_asset(
        client, order["id"], create_asset_payload(adobe_subscription, order_line, line, template)
    )
    logger.info(
        "Asset %s (%s) created for order %s",
        line["subscriptionId"],
        asset["id"],
        order["id"],
    )
    return asset


def create_asset_payload(adobe_subscription, order_line, item, template):
    """Create an asset payload.

    Args:
        adobe_subscription (dict): the adobe subscription
        order_line (dict): the order line.
        item (dict) : the item.
        template (dict | None): the template.

    Returns: A dict with the asset payload

    """
    template_data = {"id": template["id"], "name": template["name"]} if template else None
    return {
        "name": f"Asset for {order_line['item']['name']}",
        "parameters": {
            "fulfillment": [
                {
                    "externalId": Param.ADOBE_SKU.value,
                    "value": item["offerId"],
                },
                {
                    "externalId": Param.CURRENT_QUANTITY.value,
                    "value": str(adobe_subscription[Param.CURRENT_QUANTITY]),
                },
                {
                    "externalId": Param.USED_QUANTITY.value,
                    "value": str(adobe_subscription.get(Param.USED_QUANTITY, "")),
                },
            ]
        },
        "externalIds": {
            "vendor": item["subscriptionId"],
        },
        "lines": [
            {
                "id": order_line["id"],
            },
        ],
        "template": template_data,
    }


def add_subscription(client, adobe_subscription, order, line):
    """
    Adds a subscription to the corresponding MPT order based on the provided parameters.

    Args:
        client (MPTClient): An instance of the Marketplace platform client.
        adobe_subscription(dict): A subscription object retrieved from the Adobe API.
        order (dict): The MPT order to which the subscription will be added.
        line (dict): The order line.

    Returns:
        None
    """
    order_line = get_order_line_by_sku(order, line["offerId"])

    subscription = get_order_subscription_by_external_id(
        client, order["id"], line["subscriptionId"]
    )
    if not subscription:
        subscription = {
            "name": f"Subscription for {order_line['item']['name']}",
            "parameters": {
                "fulfillment": [
                    {
                        "externalId": Param.ADOBE_SKU.value,
                        "value": line["offerId"],
                    },
                    {
                        "externalId": Param.CURRENT_QUANTITY.value,
                        "value": str(adobe_subscription[Param.CURRENT_QUANTITY.value]),
                    },
                    {
                        "externalId": Param.RENEWAL_QUANTITY.value,
                        "value": str(
                            adobe_subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]
                        ),
                    },
                    {
                        "externalId": Param.RENEWAL_DATE.value,
                        "value": str(adobe_subscription["renewalDate"]),
                    },
                ]
            },
            "externalIds": {
                "vendor": line["subscriptionId"],
            },
            "lines": [
                {
                    "id": order_line["id"],
                },
            ],
            "startDate": adobe_subscription["creationDate"],
            "commitmentDate": adobe_subscription["renewalDate"],
            "autoRenew": adobe_subscription["autoRenewal"]["enabled"],
        }
        subscription = create_subscription(client, order["id"], subscription)
        logger.info(
            "Subscription %s (%s) created for order %s",
            line["subscriptionId"],
            subscription["id"],
            order["id"],
        )
    return subscription


def set_subscription_actual_sku(client, order, subscription, sku):
    """
    Set the subscription fulfillment parameter to store the actual SKU.

    Adobe SKU with discount level.

    Args:
        client (MPTClient): An instance of the Marketplace platform client.
        order (dict): The MPT order to which the subscription will be added.
        subscription (dict): The MPT subscription that need to be updated.
        sku (str, optional): The Adobe full SKU. If None a lookup to the corresponding
        Adobe subscription will be done to retreive such SKU.

    Returns:
        dict: The updated MPT subscription.
    """
    return update_subscription(
        client,
        order["id"],
        subscription["id"],
        parameters={
            "fulfillment": [
                {
                    "externalId": Param.ADOBE_SKU.value,
                    "value": sku,
                },
            ],
        },
    )


def check_processing_template(client, order, template_name):
    """
    Check if the order as the right processing template according to the type of the order.

    Set the right one if it's not already set.

    Args:
        client (MPTClient): The client for consuming the MPT API
        order (dict): The order to check.
        template_name (str): Name of the template that must be used.
    """
    product_id = order["agreement"]["product"]["id"]
    template = get_product_template_or_default(
        client, product_id, MPT_ORDER_STATUS_PROCESSING, template_name
    )
    if not template:
        logger.warning("Template %s not found for product %s", template_name, product_id)
        return

    if template != order.get("template"):
        set_processing_template(client, order["id"], template)


def save_coterm_dates(client, order, coterm_date):
    """
    Save the customer coterm date as a fulfillment parameter.

    Args:
        client (MPTClient): The client used to consume the MPT API.
        order (dict): The order that must be updated.
        coterm_date (str): The customer coterm date.

    Returns:
        dict: The updated order.
    """
    coterm_date = dt.datetime.fromisoformat(coterm_date).date()
    order = set_coterm_date(order, coterm_date.isoformat())
    update_order(client, order["id"], parameters=order["parameters"])
    return order


def set_customer_coterm_date_if_null(client, adobe_client, order):
    """
    Retrieves the customer object from adobe and set the coterm date for such order if needed.

    If the customer coterm date fulfillment parameter is not set
    for the provided order, it retrieves the customer object from Adobe and
    set the coterm date fulfillment parameter for such order.

    Args:
        client (MPTClient): The client used to consume the MPT API.
        adobe_client (AdobeClient): The client used to consume the Adobe VIPM API.
        order (dict): The order that must be updated with the customer coterm date
        fulfillment parameter.

    Returns:
        dict: The updated order.
    """
    coterm_date = get_coterm_date(order)
    if coterm_date:
        return order
    customer_id = get_adobe_customer_id(order)
    authorization_id = order["authorization"]["id"]
    customer = adobe_client.get_customer(authorization_id, customer_id)
    coterm_date = customer["cotermDate"]
    order = set_coterm_date(order, coterm_date)
    update_order(client, order["id"], parameters=order["parameters"])
    return order


def get_configuration_template_name(order):
    """
    Helper function to determine the template name based on auto renewal status.

    Args:
        order (dict): The order containing subscription information.

    Returns:
        str: The appropriate template name based on auto renewal status.
    """
    auto_renewal = order["subscriptions"][0]["autoRenew"]
    return (
        TEMPLATE_CONFIGURATION_AUTORENEWAL_ENABLE
        if auto_renewal
        else TEMPLATE_CONFIGURATION_AUTORENEWAL_DISABLE
    )


def get_existing_renewal_order(adobe_client, context, ext_ref) -> dict | None:
    """Query Adobe for an existing RENEWAL order for this MPT order."""
    orders = adobe_client.get_orders(
        context.authorization_id,
        context.adobe_customer_id,
        filters={"order-type": ORDER_TYPE_RENEWAL},
    )
    for order in orders:
        if order["externalReferenceId"] == ext_ref:
            return order
    return None


def build_renewal_line_items(
    manual_renewal_lines: dict, proposed_codes: dict[str, str] | None = None
) -> list[dict]:
    """
    Build PREVIEW_RENEWAL/RENEWAL line items from manual renewal lines.

    Args:
        manual_renewal_lines: Late-renewal info per partial SKU (context.manual_renewal_lines).
        proposed_codes: Flex discount code to propose per partial SKU, None for none.

    Returns:
        list[dict]: The line items, numbered from 1 in the order of the renewal lines.
    """
    proposed_codes = proposed_codes or {}
    line_items = []
    for line_item, (sku, info) in enumerate(manual_renewal_lines.items(), start=1):
        entry = {
            "extLineItemNumber": line_item,
            "offerId": info["offer_id"],
            "quantity": info["renewal_qty"],
            "subscriptionId": info["adobe_subscription_id"],
        }
        if info.get("deployment_id"):
            entry["deploymentId"] = info["deployment_id"]
            entry["currencyCode"] = info["currency_code"]
        if proposed_codes.get(sku):
            entry["flexDiscountCodes"] = [proposed_codes[sku]]
        line_items.append(entry)
    return line_items


def get_renewal_line_numbers(manual_renewal_lines: dict) -> dict[str, int]:
    """Return the extLineItemNumber of each late-renewal SKU (see build_renewal_line_items)."""
    return {sku: number for number, sku in enumerate(manual_renewal_lines, start=1)}


def get_requested_renewal_codes(manual_renewal_lines: dict) -> dict[str, str]:
    """Return the flex discount code requested per renewed Adobe subscription id."""
    return {
        info["adobe_subscription_id"]: info["flex_discount_code"]
        for info in manual_renewal_lines.values()
        if info.get("flex_discount_code")
    }


# Fields a RENEWAL order request line takes (see build_committed_renewal_line_items).
RENEWAL_REQUEST_LINE_FIELDS = (
    "extLineItemNumber",
    "offerId",
    "quantity",
    "subscriptionId",
    "deploymentId",
    "currencyCode",
)


def build_committed_renewal_line_items(
    preview_line_items: list[dict], requested_codes: dict[str, str]
) -> list[dict]:
    """
    Turn PREVIEW_RENEWAL lines into RENEWAL lines, committing only the requested confirmed code.

    The preview lines are response-shaped (pricing, flexDiscounts results), so
    each is re-shaped into a request line with the fields a RENEWAL takes:
    line number, offer, quantity, renewed subscription and, for a deployment,
    its id and currency. A line carries flexDiscountCodes only when the order
    requested a code for the subscription it renews and the preview applied it
    (result SUCCESS); a discount Adobe auto-applied on its own is not echoed
    back, since Adobe applies it itself and echoing it could put two codes on
    the line.

    Args:
        preview_line_items: Line items of the PREVIEW_RENEWAL response.
        requested_codes: Flex discount code requested per renewed Adobe subscription id.

    Returns:
        list[dict]: The RENEWAL line items.
    """
    line_items = []
    for preview_line_item in preview_line_items:
        line_item = {
            key: preview_line_item[key]
            for key in RENEWAL_REQUEST_LINE_FIELDS
            if preview_line_item.get(key) is not None
        }
        requested_code = requested_codes.get(preview_line_item.get("subscriptionId"))
        confirmed_codes = {
            flex_discount.get("code")
            for flex_discount in preview_line_item.get("flexDiscounts") or []
            if flex_discount.get("result") == FLEX_DISCOUNT_RESULT_SUCCESS
        }
        if requested_code and requested_code in confirmed_codes:
            line_item["flexDiscountCodes"] = [requested_code]
        elif requested_code:
            logger.warning(
                "Flex discounts: requested code %s on renewal line %s was not confirmed by "
                "the preview, committing the line without it",
                requested_code,
                preview_line_item.get("extLineItemNumber"),
            )
        line_items.append(line_item)
    return line_items


def fail_manual_renewal_preview(client, context, error, *, is_validation: bool) -> None:
    """
    Report a failed late-renewal preview: a draft error on validation, a failed order otherwise.

    Args:
        client: MPT client.
        context: Order processing context.
        error: The Adobe error the renewal preview raised.
        is_validation: Whether the order is a draft being validated.
    """
    error_data = ERR_MANUAL_RENEWAL_PREVIEW_FAILED.to_dict(
        subscription_id=f"{context.order_id}_RENEWAL",
        error=getattr(error, "message", str(error)),
    )
    if is_validation:
        context.validation_succeeded = False
        context.order = set_order_error(context.order, error_data)
        return
    switch_order_to_failed(client, context.order, error_data)


def get_late_renewals_info(context) -> dict:
    """Return the lateRenewalsInfo parameter payload of the context's renewal/diverted split."""
    return {
        "renewals": context.manual_renewal_lines,
        "diverted": context.diverted_renewal_lines,
    }


# Adobe stamps MANUAL_RENEWAL on inactive (status 1004) subscriptions, including one-time
# offers that cannot actually be renewed. A PREVIEW_RENEWAL for such an offer is rejected with
# one of these codes; both mean "this line can't be renewed" and trigger diversion to a new order.
RENEWAL_UNSUPPORTED_ERROR_CODES = frozenset((
    AdobeErrorCode.REQUEST_IS_MISSING_REQUIRED_FIELDS,
    AdobeErrorCode.RENEWAL_NOT_IN_WINDOW,
))


def is_renewal_unsupported_error(error: AdobeAPIError) -> bool:
    """Return True when Adobe rejected a renewal because an offer can't be renewed."""
    return error.code in RENEWAL_UNSUPPORTED_ERROR_CODES


class SetupDueDate(Step):
    """Setups properly due date."""

    def __call__(self, client, context, next_step):
        """Setups properly due date."""
        context.order = set_due_date(context.order)
        due_date = get_due_date(context.order)
        context.due_date = due_date
        due_date_str = due_date.strftime("%Y-%m-%d")

        if dt.datetime.now(tz=dt.UTC).date() > due_date:
            logger.info("%s: due date (%s) is reached.", context, due_date_str)
            switch_order_to_failed(
                client,
                context.order,
                ERR_DUE_DATE_REACHED.to_dict(due_date=due_date_str),
            )
            return
        update_order(client, context.order_id, parameters=context.order["parameters"])
        logger.info("%s: due date is set to %s successfully.", context, due_date_str)
        next_step(client, context)


class SetOrUpdateCotermDate(Step):
    """Set or update the fulfillment parameters `cotermDate` with Adobe customer coterm date."""

    def __call__(self, client, context, next_step):
        """Set or update the fulfillment parameters `cotermDate` with Adobe customer coterm date."""
        if has_coterm_date(context.adobe_customer):
            coterm_date = dt.datetime.fromisoformat(context.adobe_customer["cotermDate"]).date()

            needs_update = self.update_coterm_if_needed(context, coterm_date)
            needs_update |= self.commitment_update_if_needed(context)

            if needs_update:
                self.update_order_parameters(client, context, coterm_date)

        next_step(client, context)

    def update_coterm_if_needed(self, context, coterm_date):
        """
        Updates coterm date if coterm date differs in MPT and Adobe.

        Args:
            context (Context): step context
            coterm_date (date): coterm date from Adobe API

        Returns:
            bool: if it need to be updated or not
        """
        needs_update = False
        if coterm_date.isoformat() != get_coterm_date(context.order):
            context.order = set_coterm_date(context.order, coterm_date.isoformat())
            needs_update = True
        return needs_update

    def commitment_update_if_needed(self, context):
        """
        Updates commitment date if commitment exists on Adobe API.

        Args:
            context (Context): step context

        Returns:
            bool: was commitment date updated
        """
        if not context.adobe_customer:
            return False
        commitment = get_3yc_commitment_request(
            context.adobe_customer,
            is_recommitment=False,
        ) or get_3yc_commitment(context.adobe_customer)

        if not commitment:
            return False
        context.order = set_adobe_3yc_enroll_status(context.order, commitment.get("status"))
        context.order = set_adobe_3yc_commitment_request_status(context.order, None)
        context.order = set_adobe_3yc_start_date(context.order, commitment.get("startDate"))
        context.order = set_adobe_3yc_end_date(context.order, commitment.get("endDate"))
        context.order = set_adobe_3yc(context.order, None)
        return True

    def update_order_parameters(self, client, context, coterm_date):
        """
        Update 3YC parameters in MPT Order.

        Args:
            client (MPTClient): MPT API client
            context (Context): Step context
            coterm_date: Adobe coterm date
        """
        update_order(client, context.order_id, parameters=context.order["parameters"])
        updated_params = {"coterm_date": coterm_date.isoformat()}
        commitment = get_3yc_commitment_request(
            context.adobe_customer,
            is_recommitment=False,
        ) or get_3yc_commitment(context.adobe_customer)
        if commitment:
            updated_params.update({
                "3yc_enroll_status": commitment.get("status"),
                "3yc_commitment_request_status": None,
                "3yc_start_date": commitment.get("startDate"),
                "3yc_end_date": commitment.get("endDate"),
                "3yc": None,
            })
        params_str = ", ".join(f"{key}={value}" for key, value in updated_params.items())
        logger.info("%s: Updated parameters: %s", context, params_str)


def get_processing_template(client, context: Context, template_name: str) -> dict | None:
    """
    Get the processing template with the given name, or the default processing template.

    Args:
        client: MPT API client.
        context: Step context.
        template_name: Name of the template to look up.

    Returns:
        The named template, the product's default processing template when the named
        one does not exist, or None when the product has no processing template.
    """
    return get_product_template_or_default(
        client,
        context.order["agreement"]["product"]["id"],
        MPT_ORDER_STATUS_PROCESSING,
        template_name,
    )


def get_named_processing_template(client, context: Context, template_name: str) -> dict | None:
    """
    Get the processing template with the given name, without the default fallback.

    Args:
        client: MPT API client.
        context: Step context.
        template_name: Name of the template to look up.

    Returns:
        The named template, or None when the product has no template with that name.
    """
    template = get_processing_template(client, context, template_name)
    if template and template.get("name") == template_name:
        return template
    return None


def get_order_template_id(order: dict) -> str | None:
    """
    Get the id of the template the order is on.

    Args:
        order: MPT order.

    Returns:
        The template id, or None when the order has no template.
    """
    return (order.get("template") or {}).get("id")


def apply_processing_template(client, context: Context, template: dict) -> None:
    """
    Set the template on the order unless the order is already on it.

    Args:
        client: MPT API client.
        context: Step context.
        template: Template to set.
    """
    if template["id"] == get_order_template_id(context.order):
        return
    update_order(client, context.order_id, template=template)
    context.order = set_template(context.order, template)
    logger.info(
        "%s: processing template set to %s (%s)", context, template.get("name"), template["id"]
    )


class StartOrderProcessing(Step):
    """
    Set the template for the processing status.

    The template is left untouched when the order is on the template to keep.
    """

    def __init__(self, template_name: str, template_to_keep: str | None = None):
        self.template_name = template_name
        self.template_to_keep = template_to_keep

    def __call__(self, client, context, next_step):
        """Set the template for the processing status."""
        template = get_processing_template(client, context, self.template_name)
        if not template:
            logger.warning(
                "%s: Template %s not found for product %s",
                context,
                self.template_name,
                context.order["agreement"]["product"]["id"],
            )
        elif self._keeps_current_template(client, context, template):
            logger.info("%s: processing template %s is kept", context, self.template_to_keep)
        else:
            apply_processing_template(client, context, template)

        next_step(client, context)

    def _keeps_current_template(self, client, context, template: dict) -> bool:
        current_template_id = get_order_template_id(context.order)
        if not self.template_to_keep or not current_template_id:
            return False
        if template["id"] == current_template_id:
            return False

        template_to_keep = get_named_processing_template(client, context, self.template_to_keep)
        return bool(template_to_keep) and template_to_keep["id"] == current_template_id


class ValidateRenewalWindow(Step):
    """Check if the renewal window is open. In that case stop the order processing."""

    def __init__(self, *, is_validation=False):
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Check if the renewal window is open. In that case stop the order processing."""
        if is_coterm_date_within_order_creation_window(context.order):
            coterm_date = get_coterm_date(context.order)
            logger.info(
                "%s: Order is being created within the last 24 hours of coterm date '%s'",
                context,
                coterm_date,
            )
            if self.is_validation:
                context.order = set_order_error(
                    context.order,
                    ERR_COTERM_DATE_IN_LAST_24_HOURS.to_dict(),
                )
            else:
                switch_order_to_failed(
                    client,
                    context.order,
                    ERR_COTERM_DATE_IN_LAST_24_HOURS.to_dict(),
                )
                return
        next_step(client, context)


class GetReturnOrders(Step):
    """Retrieves Adobe Return orders from Adobe API."""

    def __call__(self, client, context, next_step):
        """Retrieves Adobe Return orders from Adobe API."""
        adobe_client = get_adobe_client()
        context.adobe_return_orders = adobe_client.get_return_orders_by_external_reference(
            context.authorization_id,
            context.adobe_customer_id,
            context.order_id,
        )
        return_orders_count = sum(len(value) for value in context.adobe_return_orders.values())
        logger.info("%s: found %s return order", context, return_orders_count)
        next_step(client, context)


class SubmitReturnOrders(Step):
    """
    Creates the return orders of the returnable orders of a Termination Order.

    Each RETURN order returns the returnable order's quantity, its current
    ``remainingQuantity``, so a termination after an earlier partial return or a
    switch plan does not ask Adobe for more than is left. Returnable orders already
    returned by the MPT order reuse their existing RETURN order. The RETURN orders are
    placed one at a time: the next one is placed only once the previous one is
    complete. While a RETURN order is open the step stops, and the next fulfillment
    attempt carries on from there.
    """

    def __call__(self, client, context, next_step):
        """Creates the return orders for each returnable order to match the downsize quantities."""
        adobe_client = get_adobe_client()
        deployment_id = get_deployment_id(context.order)
        is_returnable = False

        logger.info(
            "%s: Initializing SubmitReturnOrders. deployment_id=%s, skus_returnables=%s",
            context,
            deployment_id,
            list(context.adobe_returnable_orders.keys()),
        )

        for sku, returnable_orders in context.adobe_returnable_orders.items():
            return_orders = context.adobe_return_orders.get(sku, [])
            for returnable_order, existing_return_order in map_returnable_to_return_orders(
                returnable_orders or [], return_orders
            ):
                returnable_order_deployment_id = returnable_order.line.get("deploymentId", None)
                is_returnable = (
                    (deployment_id == returnable_order_deployment_id) if deployment_id else True
                )
                logger.info(
                    "%s: SKU=%s, returnable_order_id=%s, deployment_id=%s, is_returnable=%s, "
                    "return_order_exists=%s",
                    context,
                    sku,
                    returnable_order.order.get("orderId", None),
                    returnable_order_deployment_id,
                    is_returnable,
                    bool(existing_return_order),
                )

                if not is_returnable:
                    continue

                return_order = existing_return_order or self._submit_return_order(
                    client, adobe_client, context, returnable_order, deployment_id
                )
                if return_order["status"] != AdobeOrderStatus.COMPLETE:
                    logger.info("%s: return order %s is pending", context, return_order["orderId"])
                    return

        next_step(client, context)

    def _submit_return_order(self, client, adobe_client, context, returnable_order, deployment_id):
        return_order = self._create_return_order(
            adobe_client, context, returnable_order, deployment_id
        )
        context.order = set_adobe_order_ids_created_parameter(
            context,
            [return_order.get("orderId")],
        )
        update_order(
            client,
            context.order_id,
            parameters=context.order["parameters"],
        )
        return return_order

    def _create_return_order(self, adobe_client, context, returnable_order, deployment_id):
        try:
            return adobe_client.create_return_order(
                context.authorization_id,
                context.adobe_customer_id,
                returnable_order.order,
                returnable_order.line,
                context.order_id,
                deployment_id,
                quantity=returnable_order.quantity,
            )
        except AdobeAPIError as error:
            logger.warning("%s", error)
            send_exception(title=f"Error creating return order {context.order_id}", text=str(error))
            raise


def get_owned_partial_skus(context) -> set[str] | None:
    """
    Return the partial SKUs of the customer's active Adobe subscriptions.

    They gate the codes that require a qualifying offer (see
    matches_qualifying_skus). A customer not created in Adobe yet owns
    nothing. When the subscriptions cannot be read the ownership is unknown
    (None) and the gate keeps every code: Adobe's preview stays the authority.

    Args:
        context: Order processing context (authorization, Adobe customer id).

    Returns:
        set[str] | None: The owned partial SKUs, None when they could not be read.
    """
    if not context.adobe_customer_id:
        return set()
    try:
        subscriptions = get_adobe_client().get_subscriptions(
            context.authorization_id, context.adobe_customer_id
        )
    except AdobeAPIError:
        logger.warning(
            "%s: owned subscriptions unavailable, qualifying offers not checked", context
        )
        return None
    return {
        get_partial_sku(subscription["offerId"])
        for subscription in subscriptions["items"]
        if subscription["status"] == AdobeSubscriptionStatus.ACTIVE
    }


class SelectFlexDiscounts(Step):
    """
    Select the flexible discount candidates of the new/upsize lines from the store.

    Reads the Airtable discount store and leaves, per line, the ranked list of
    codes eligible for it on context.flex_discount_candidates (best first), for
    the preview to propose and cascade through. Skipped when the order has no
    new or upsize lines, or when the Adobe NEW order already exists (retry of a
    later step). Best effort: Adobe's preview stays the authority and the order
    is worth placing without a discount, so a store failure is logged and
    notified and the order proceeds with no candidates.
    """

    def __call__(self, client, context, next_step):
        """Select the flexible discount candidates of the new/upsize lines."""
        if (context.new_lines or context.upsize_lines) and not context.adobe_new_order_id:
            context.flex_discount_candidates = self._select_candidates(context)
        next_step(client, context)

    def _select_candidates(self, context):
        owned_partial_skus = get_owned_partial_skus(context)
        try:
            candidates_by_line = select_flex_discounts(
                context, owned_partial_skus=owned_partial_skus
            )
        except Exception:
            logger.exception("%s: failed to select the flex discount candidates", context)
            send_exception(
                f"Error selecting the flex discount candidates of order {context.order_id}",
                "The flexible discount store could not be read or the candidates could "
                "not be ranked; the order proceeds without a proposed discount and "
                "Adobe's preview decides the price:\n"
                f"- Customer ID: {context.adobe_customer_id or '-'}\n"
                f"- Order ID: {context.order_id}\n",
            )
            return {}
        for line_id, candidates in candidates_by_line.items():
            logger.info(
                "%s: flex discount candidates for line %s: %s",
                context,
                line_id,
                ", ".join(candidate.code for candidate in candidates),
            )
        if not candidates_by_line:
            logger.info("%s: no flex discount candidates for the new/upsize lines", context)
        return candidates_by_line


class GetPreviewOrder(Step):
    """
    Retrieve a preview order for the upsize/new lines.

    If there are incompatible SKUs
    within the PREVIEW order an error will be thrown by the Adobe API the order will
    be failed and the processing pipeline will stop.
    In case a new order as already been submitted by a previous attempt, this step will be
    skipped and the order processing pipeline will continue.
    """

    def __call__(self, mpt_client, context, next_step):
        """Retrieve a preview order for the upsize/new lines."""
        adobe_client = get_adobe_client()
        if (context.upsize_lines or context.new_lines) and not context.adobe_new_order_id:
            try:
                context.adobe_preview_order = adobe_client.create_preview_order(context)
            except (AdobeError, AdobeCreatePreviewError) as error:
                switch_order_to_failed(
                    mpt_client,
                    context.order,
                    ERR_VIPM_UNHANDLED_EXCEPTION.to_dict(error=str(error)),
                )
                return
            notify_undiscounted_lines(
                context, context.flex_discount_selection, context.flex_discount_rejections
            )

        next_step(mpt_client, context)


def notify_undiscounted_lines(
    context, selection: dict[int, str], rejections: dict[int, list[str]], label: str = "Line"
) -> None:
    """
    Signal the lines that lost every candidate discount at Adobe's preview.

    Args:
        context: Order processing context.
        selection: Code accepted per Adobe line number.
        rejections: Codes Adobe rejected per Adobe line number, in order.
        label: How the lines are named in the notification.
    """
    undiscounted = {
        line_number: codes
        for line_number, codes in rejections.items()
        if line_number not in selection
    }
    if not undiscounted:
        return
    details = "\n".join(
        f"- {label} {line_number}: {', '.join(codes)}"
        for line_number, codes in sorted(undiscounted.items())
    )
    logger.warning(
        "%s: Adobe rejected every flex discount candidate of %s(s) %s, they proceed undiscounted",
        context,
        label.lower(),
        sorted(undiscounted),
    )
    send_warning(
        f"Flex discounts not applied on order {context.order_id}",
        "Adobe's preview rejected every candidate discount code of the following "
        "lines, which proceed undiscounted (codes tried, in order):\n"
        f"{details}\n"
        f"- Customer ID: {context.adobe_customer_id or '-'}\n"
        f"- Order ID: {context.order_id}\n",
    )


class SubmitNewOrder(Step):
    """
    Submit a new order if there are new/upsizing items to purchase.

    Wait for the order to be processed by Adobe before moving to
    the next step.
    """

    def __call__(self, client, context, next_step):  # noqa: C901
        """Submit a new order if there are new/upsizing items to purchase."""
        if not (context.upsize_lines or context.new_lines):
            logger.info("%s: skip creating order. There are no upsize lines or new lines", context)
            next_step(client, context)
            return
        adobe_client = get_adobe_client()

        if not context.adobe_new_order_id and context.adobe_preview_order:
            deployment_id = get_deployment_id(context.order)
            adobe_order = adobe_client.create_new_order(
                context.authorization_id,
                context.adobe_customer_id,
                context.adobe_preview_order,
                deployment_id=deployment_id,
                requested_codes=context.flex_discount_selection,
            )
            logger.info("%s: new adobe order created: %s", context, adobe_order["orderId"])
            context.order = set_adobe_order_id(context.order, adobe_order["orderId"])
            context.order = set_adobe_order_ids_created_parameter(context, [adobe_order["orderId"]])
            pending = adobe_order["status"] == AdobeOrderStatus.OPEN
            context.order = set_flex_discounts_parameter(
                context.order,
                context.adobe_preview_order if pending else adobe_order,
                requested_codes=context.flex_discount_selection,
                pending=pending,
            )
            update_order(
                client,
                context.order_id,
                externalIds=context.order["externalIds"],
                parameters=context.order["parameters"],
            )
        elif not context.adobe_new_order_id and not context.adobe_preview_order:
            logger.info(
                "%s: skip creating Adobe Order, preview order creation was skipped",
                context,
            )
            next_step(client, context)
            return
        else:
            adobe_order = adobe_client.get_order(
                context.authorization_id,
                context.adobe_customer_id,
                context.adobe_new_order_id,
            )
        context.adobe_new_order = adobe_order
        context.adobe_new_order_id = adobe_order["orderId"]
        if adobe_order["status"] == AdobeOrderStatus.OPEN:
            logger.info("%s: adobe order %s is still pending.", context, context.adobe_new_order_id)
            return

        if adobe_order["status"] in UNRECOVERABLE_ORDER_STATUSES:
            error = ERR_UNRECOVERABLE_ADOBE_ORDER_STATUS.to_dict(
                description=ORDER_STATUS_DESCRIPTION[adobe_order["status"]],
            )
            switch_order_to_failed(
                client,
                context.order,
                error,
            )
            logger.warning("%s: The adobe order has been failed %s.", context, error["message"])
            return

        if adobe_order["status"] != AdobeOrderStatus.COMPLETE:
            error = ERR_UNEXPECTED_ADOBE_ERROR_STATUS.to_dict(status=adobe_order["status"])
            switch_order_to_failed(client, context.order, error)
            logger.warning("%s: the order has been failed due to %s.", context, error["message"])
            return
        refresh_flex_discounts_parameter(client, context)
        next_step(client, context)


class CreateOrUpdateAssets(Step):
    """Create or update assets in MPT based on Adobe Subscriptions."""

    def __call__(self, client, context, next_step):
        """Create or update assets in MPT based on Adobe Subscriptions."""
        if not context.adobe_new_order_id:
            next_step(client, context)
            return

        adobe_client = get_adobe_client()
        one_time_skus = get_one_time_skus(client, context.order)
        product_id = context.order["agreement"]["product"]["id"]
        template = get_asset_template_by_name(client, product_id, TEMPLATE_ASSET_DEFAULT)

        for line in filter(
            lambda line_item: get_partial_sku(line_item["offerId"]) in one_time_skus,
            context.adobe_new_order["lineItems"],
        ):
            order_line = get_order_line_by_sku(context.order, line["offerId"])
            adobe_subscription = adobe_client.get_subscription(
                context.authorization_id, context.adobe_customer_id, line["subscriptionId"]
            )

            if adobe_subscription["status"] != AdobeSubscriptionStatus.ACTIVE:
                logger.info(
                    "%s: subscription %s for customer %s is in status %s, skip it",
                    context,
                    adobe_subscription["subscriptionId"],
                    context.adobe_customer_id,
                    adobe_subscription["status"],
                )
                continue

            asset = order_line.get("asset")
            asset_data = create_asset_payload(adobe_subscription, order_line, line, template)
            if asset:
                update_order_asset(
                    client, context.order_id, asset["id"], parameters=asset_data["parameters"]
                )
                logger.info(
                    "%s: asset %s (%s) updated.", context, line["subscriptionId"], asset["id"]
                )
            else:
                asset = create_order_asset(client, context.order_id, asset_data)
                logger.info(
                    "%s: asset %s (%s) created", context, line["subscriptionId"], asset["id"]
                )

        next_step(client, context)


class CreateOrUpdateSubscriptions(Step):
    """Create or update subscriptions in MPT based on Adobe Subscriptions."""

    def __call__(self, client, context, next_step):
        """Create or update subscriptions in MPT based on Adobe Subscriptions."""
        if not context.adobe_new_order and not context.manual_renewal_lines:
            next_step(client, context)
            return

        adobe_client = get_adobe_client()
        one_time_skus = get_one_time_skus(client, context.order)

        all_line_items = self._merge_adobe_line_items(context)

        lines = [
            line_item
            for line_item in all_line_items
            if get_partial_sku(line_item["offerId"]) not in one_time_skus
        ]

        for line in lines:
            order_line = get_order_line_by_sku(context.order, line["offerId"])
            order_subscription = get_subscription_by_line_and_item_id(
                context.order["subscriptions"],
                order_line["item"]["id"],
                order_line["id"],
            )

            if order_subscription:
                self._update_existing_subscription(client, context, order_subscription, line)
            else:
                self._create_new_subscription(client, context, adobe_client, line, order_line)

        next_step(client, context)

    def _update_existing_subscription(self, client, context, order_subscription, line):
        """Update an existing subscription with new Adobe SKU."""
        adobe_sku = line["offerId"]
        set_subscription_actual_sku(
            client,
            context.order,
            order_subscription,
            adobe_sku,
        )
        logger.info(
            "%s: subscription %s (%s) updated",
            context,
            line["subscriptionId"],
            order_subscription["id"],
        )

    def _create_new_subscription(self, client, context, adobe_client, line, order_line):
        """Create a new subscription."""
        adobe_subscription = self._get_adobe_subscription(adobe_client, context, line)
        if not adobe_subscription:
            return

        template = get_template_by_name(
            client,
            context.order["agreement"]["product"]["id"],
            TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE,
        )
        subscription_data = self._build_subscription_data(
            line, order_line, adobe_subscription, template
        )

        subscription = create_subscription(client, context.order_id, subscription_data)
        logger.info(
            "%s: subscription %s (%s) created",
            context,
            line["subscriptionId"],
            subscription["id"],
        )

    def _get_adobe_subscription(self, adobe_client, context, line):
        """Get Adobe subscription and validate its status."""
        adobe_subscription = adobe_client.get_subscription(
            context.authorization_id,
            context.adobe_customer_id,
            line["subscriptionId"],
        )

        if adobe_subscription["status"] != AdobeSubscriptionStatus.ACTIVE:
            logger.warning(
                "%s: subscription %s for customer %s is in status %s, skip it",
                context,
                adobe_subscription["subscriptionId"],
                context.adobe_customer_id,
                adobe_subscription["status"],
            )
            return None

        return adobe_subscription

    def _build_subscription_data(self, line, order_line, adobe_subscription, template):
        """Build subscription data dictionary."""
        subscription_data = {
            "name": f"Subscription for {order_line['item']['name']}",
            "parameters": {
                "fulfillment": [
                    {
                        "externalId": Param.ADOBE_SKU.value,
                        "value": line["offerId"],
                    },
                    {
                        "externalId": Param.CURRENT_QUANTITY.value,
                        "value": str(adobe_subscription[Param.CURRENT_QUANTITY.value]),
                    },
                    {
                        "externalId": Param.RENEWAL_QUANTITY.value,
                        "value": str(
                            adobe_subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]
                        ),
                    },
                    {
                        "externalId": Param.RENEWAL_DATE.value,
                        "value": str(adobe_subscription["renewalDate"]),
                    },
                ]
            },
            "externalIds": {
                "vendor": line["subscriptionId"],
            },
            "lines": [
                {
                    "id": order_line["id"],
                },
            ],
            "startDate": adobe_subscription["creationDate"],
            "commitmentDate": adobe_subscription["renewalDate"],
            "autoRenew": adobe_subscription["autoRenewal"]["enabled"],
            "template": None,
        }
        if template:
            subscription_data["template"] = {
                "id": template.get("id"),
                "name": template.get("name"),
            }

        return subscription_data

    def _merge_adobe_line_items(self, context):
        """Merge lineitems from new and renewal orders by subs ID consolidating quantities."""
        raw_line_items = []
        if context.adobe_new_order:
            raw_line_items.extend(context.adobe_new_order["lineItems"])
        for renewal_order in context.adobe_renewal_orders.values():
            raw_line_items.extend(renewal_order["lineItems"])

        merged = {}
        for item in raw_line_items:
            sub_id = item["subscriptionId"]
            existing = merged.get(sub_id)
            if existing is None:
                merged[sub_id] = {**item}
            else:
                existing["quantity"] += item["quantity"]
        return list(merged.values())


class CompleteOrder(Step):
    """Complete MPT Order with template."""

    def __init__(self, template_name):
        self.template_name = template_name

    def __call__(self, client, context, next_step):
        """Complete MPT Order with template."""
        context.order = reset_due_date(context.order)
        template = get_product_template_or_default(
            client,
            context.product_id,
            MPT_ORDER_STATUS_COMPLETED,
            self.template_name,
        )
        list_adobe_order_ids = get_ordering_parameter(context.order, Param.ADOBE_ORDER_IDS.value)
        adobe_order_ids = (list_adobe_order_ids.get("value") or "").strip()
        if adobe_order_ids:
            context.order = set_adobe_order_id(context.order, adobe_order_ids)
        agreement = context.order["agreement"]
        context.order = complete_order(
            client,
            context.order_id,
            template,
            externalIds=context.order.get("externalIds", {}),
            parameters=context.order["parameters"],
        )
        context.order["agreement"] = agreement
        logger.info("%s: order has been completed successfully", context)
        next_step(client, context)


class SetSubscriptionTemplate(Step):
    """Set subscription template."""

    def __call__(self, mpt_client, context, next_step):
        """Set subscription template."""
        adobe_client = get_adobe_client()
        adobe_subscriptions = adobe_client.get_subscriptions(
            context.authorization_id,
            context.adobe_customer_id,
        )

        adobe_subscriptions_map = {
            item["subscriptionId"]: item for item in adobe_subscriptions["items"]
        }

        for subscription in context.order["agreement"]["subscriptions"]:
            subscription_id = subscription.get("externalIds", {}).get("vendor", "")
            adobe_subscription = adobe_subscriptions_map.get(subscription_id)

            if not adobe_subscription:
                logger.warning(
                    "subscription_id: %s Adobe subscription: %s not found, skipping",
                    subscription.get("id"),
                    subscription_id,
                )
                continue

            product_id = context.order["agreement"]["product"]["id"]
            template_data = get_template_data_by_adobe_subscription(adobe_subscription, product_id)
            update_agreement_subscription(mpt_client, subscription["id"], template=template_data)

        next_step(mpt_client, context)


class SyncAgreement(Step):
    """Sync agreement."""

    def __call__(self, mpt_client, context, next_step):
        """Sync agreement."""
        adobe_client = get_adobe_client()
        sync_agreements_by_agreement_ids(
            mpt_client, adobe_client, [context.agreement_id], dry_run=False, sync_prices=True
        )
        logger.info("%s: agreement synchronized", context)
        next_step(mpt_client, context)


class ValidateDuplicateLines(Step):
    """Validates if Adobe Order contains duplicated items, with the same sku."""

    def __call__(self, client, context, next_step):
        """Validates if Adobe Order contains duplicated items, with the same sku."""
        items = [line["item"]["id"] for line in context.order["lines"]]
        duplicates = [item for item, count in Counter(items).items() if count > 1]
        if duplicates:
            switch_order_to_failed(
                client,
                context.order,
                ERR_DUPLICATED_ITEMS.to_dict(duplicates=",".join(duplicates)),
            )
            return

        items = []
        for subscription in context.order["agreement"]["subscriptions"]:
            for line in subscription["lines"]:
                items.append(line["item"]["id"])

        items.extend([
            line["item"]["id"] for line in context.order["lines"] if line["oldQuantity"] == 0
        ])
        duplicates = [item for item, count in Counter(items).items() if count > 1]
        if duplicates:
            switch_order_to_failed(
                client,
                context.order,
                ERR_EXISTING_ITEMS.to_dict(duplicates=",".join(duplicates)),
            )
            return

        next_step(client, context)


def send_gc_mpt_notification(mpt_client, order: dict, items_with_deployment: list) -> None:
    """
    Send MPT API notification to the subscribers according to the current order status.

    It embeds the current order template.

    Args:
        mpt_client (MPTClient): MPT API client
        items_with_deployment (list): The list of items with deployment ID.
        order (dict): The order for which the notification should be sent.
    """
    items = "<ul>\n" + "\n".join(f"\t<li>{item}</li>" for item in items_with_deployment) + "\n</ul>"

    context = {
        "order": order,
        "activation_template": "This order needs your attention because it contains items with "
        "a deployment ID associated. Please remove the following items with "
        f"deployment associated manually. {items}"
        "Then, change the main agreement status to 'pending' on Airtable.",
        "api_base_url": settings.MPT_API_BASE_URL,
        "portal_base_url": settings.MPT_PORTAL_BASE_URL,
    }

    subject = (
        f"This order need your attention {order['id']} for {order['agreement']['buyer']['name']}"
    )

    mpt_notify(
        mpt_client,
        order["agreement"]["licensee"]["account"]["id"],
        order["agreement"]["buyer"]["id"],
        subject,
        "notification",
        context,
    )


class DiscardCarriedOverFlexDiscounts(Step):
    """
    Drop the flexibleDiscounts value an order inherited from its agreement.

    The parameter is agreement-scoped, so the platform pre-fills a new order
    with the value the agreement still holds, such as the entries an earlier
    renewal recorded. The order only writes it when it creates its Adobe order
    (SubmitNewOrder, SubmitSwitchOrder), which also stores the Adobe order id,
    so while the order has no Adobe order id any value is carried over: it is
    cleared before a reader takes it for a code this order redeemed. On a retry
    after the Adobe order was created the order's own value is kept. Renew now
    stores no Adobe order id until it completes, so the value is cleared on
    every attempt and SubmitRenewalNowOrder writes it again from the RENEWAL.
    """

    def __call__(self, client, context, next_step):
        """Clear the flexibleDiscounts value the order did not write."""
        if not context.adobe_new_order_id and get_flex_discounts_parameter(context.order):
            logger.info(
                "%s: discarding the flex discounts carried over from the agreement", context
            )
            context.order = update_fulfillment_parameter_value(
                context.order, Param.FLEXIBLE_DISCOUNTS.value, None
            )
        next_step(client, context)


class NullifyFlexDiscountParam(Step):
    """Handles the nullification of flex discounts on an agreement."""

    def __call__(self, mpt_client, context, next_step):
        """
        Nullifies flex discounts on the specified agreement.

        Args:
            mpt_client: The client used to interact with the MPT API.
            context: The operational context containing details like agreement ID.
            next_step: The next processing step after nullifying discounts.

        """
        logger.info("Nullifying flex discounts on the agreement %s", context.agreement_id)
        try:
            update_agreement(
                mpt_client,
                context.agreement_id,
                parameters={
                    Param.PHASE_FULFILLMENT.value: [
                        {
                            "externalId": Param.FLEXIBLE_DISCOUNTS,
                            "value": None,
                            #  The Prop is a JSON type, but MPT API accepts only string here
                        },
                    ]
                },
            )
        except Exception:
            logger.exception("%s: failed to nullify flex discounts.", context)
        next_step(mpt_client, context)


class UpdateAgreementParamsVisibility(Step):
    """Updates the visibility of agreement parameters based on agreement type and market segment."""

    def __call__(self, client, context, next_step):
        """Updates the visibility of agreement parameters."""
        logger.info("%s - Updating orders parameters visibility", context)
        context.order = update_agreement_params_visibility(context.order)
        try:
            update_order(client, context.order_id, parameters=context.order["parameters"])
        except SDKMPTError:
            logger.exception("%s: failed to update parameters visibility.", context)
        next_step(client, context)


class CheckManualRenewalSubscriptions(Step):
    """
    Identifies subscriptions that require manual renewal and regular orders.

    On the first pipeline run, fetches Adobe subscription data to detect lines with
    allowedActions: ["MANUAL_RENEWAL"], computes renewal quantities, and persists the
    result to Param.LATE_RENEWALS_INFO so subsequent runs can skip the Adobe lookup.
    This is necessary because once the RENEWAL order is submitted, Adobe no longer
    reports the expired state and allowedActions would be empty on retries.

    For each upsize or new line requiring manual renewal:
      - The line is removed from the normal upsize/new_lines processing.
      - The renewal quantity is set to min(requested_qty, adobe current_qty).
      - Any excess quantity (requested > current) is re-added as a new line for
        a regular purchase order.

    On validation (is_validation) the split is always computed from Adobe and
    never persisted, so the draft is priced as the order will be fulfilled; a
    failed renewal preview is reported as a draft error.
    """

    def __init__(self, *, is_validation: bool = False):
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Identify MANUAL_RENEWAL subscriptions and split them from normal flow."""
        if self.is_validation:
            self._validate(client, context, next_step)
            return

        stored = self._load_late_renewals_info(context)
        if stored:
            logger.info(
                "%s: restoring manual renewal lines from persisted parameter",
                context,
            )
            self._restore_from_stored(context, stored)
        else:
            self._compute_from_adobe(context)
            if context.manual_renewal_lines:
                try:
                    self._isolate_unsupported_renewals(context)
                except AdobeAPIError as error:
                    logger.exception("%s: manual renewal preview failed", context)
                    fail_manual_renewal_preview(client, context, error, is_validation=False)
                    return
            if context.manual_renewal_lines or context.diverted_renewal_lines:
                self._persist_late_renewals_info(client, context)

        next_step(client, context)

    def _validate(self, client, context, next_step):
        """Split the late-renewal lines of a draft from Adobe, without persisting the split."""
        if not context.adobe_customer_id or not (context.upsize_lines or context.new_lines):
            next_step(client, context)
            return
        try:
            self._compute_from_adobe(context)
            if context.manual_renewal_lines:
                self._isolate_unsupported_renewals(context)
        except AdobeAPIError as error:
            logger.exception("%s: manual renewal preview failed", context)
            fail_manual_renewal_preview(client, context, error, is_validation=True)
            return
        next_step(client, context)

    def _load_late_renewals_info(self, context) -> dict | None:
        """Return persisted manual renewal data from the ordering parameter, or None if absent."""
        param = get_ordering_parameter(context.order, Param.LATE_RENEWALS_INFO.value)
        value = param.get("value")
        if not value:
            return None

        # The parameter is stored as a native JSON value, so it is read back as a dict.
        # Legacy in-flight orders may still hold a serialized string; decode those too.
        if isinstance(value, dict):
            return value

        try:
            payload = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            logger.warning(
                "%s: invalid %s payload, recomputing from Adobe",
                context,
                Param.LATE_RENEWALS_INFO.value,
            )
            return None
        return payload

    def _persist_late_renewals_info(self, client, context) -> None:
        """Serialize the post-isolation renewal/diverted split and save to ordering parameter."""
        context.order = update_ordering_parameter_value(
            context.order,
            Param.LATE_RENEWALS_INFO.value,
            get_late_renewals_info(context),
        )
        update_order(client, context.order_id, parameters=context.order["parameters"])
        logger.info(
            "%s: persisted late renewals info (%s renewal SKU(s), %s diverted SKU(s))",
            context,
            len(context.manual_renewal_lines),
            len(context.diverted_renewal_lines),
        )

    def _restore_from_stored(self, context, stored: dict) -> None:
        """
        Restore the renewal/diverted split from persisted data, replaying the line logic.

        Renewal lines are removed from upsize/new_lines (re-adding any excess as a new line);
        diverted lines (offers Adobe can't renew) are rebuilt as new orders. Accepts the
        legacy flat ``{sku: info}`` payload as renewals-only for in-flight orders.
        """
        if "renewals" in stored or "diverted" in stored:
            renewals = stored.get("renewals", {})
            diverted = stored.get("diverted", {})
        else:
            renewals = stored
            diverted = {}

        context.manual_renewal_lines = renewals
        context.diverted_renewal_lines = diverted

        for sku, info in renewals.items():
            self._drop_line_from_orders(context, info["line"])
            if info["excess_qty"] > 0:
                context.new_lines.append({
                    **info["line"],
                    "quantity": info["excess_qty"],
                    "oldQuantity": 0,
                })
                logger.info(
                    "%s: excess quantity %s for sku %s will be purchased as a new order",
                    context,
                    info["excess_qty"],
                    sku,
                )

        for sku, info in diverted.items():
            self._drop_line_from_orders(context, info["line"])
            if info["quantity"] > 0:
                context.new_lines.append({
                    **info["line"],
                    "quantity": info["quantity"],
                    "oldQuantity": 0,
                })
            logger.info(
                "%s: sku %s does not support renewal; restored as a new order", context, sku
            )

    def _drop_line_from_orders(self, context, line) -> None:
        """Remove a line (matched by id) from both upsize_lines and new_lines."""
        context.upsize_lines = [
            item for item in context.upsize_lines if item.get("id") != line.get("id")
        ]
        context.new_lines = [item for item in context.new_lines if item.get("id") != line.get("id")]

    def _compute_from_adobe(self, context) -> None:
        """Detect manual renewal subscriptions via Adobe API and populate manual_renewal_lines."""
        adobe_subscriptions_by_sku = self._get_adobe_subscriptions_by_sku(context)
        for line in list(context.upsize_lines) + list(context.new_lines):
            sku = line["item"]["externalIds"]["vendor"]
            adobe_subscription = adobe_subscriptions_by_sku.get(sku)
            if self._needs_manual_renewal(adobe_subscription):
                self._process_renewal_line(context, line, adobe_subscription)

    def _needs_manual_renewal(self, adobe_subscription) -> bool:
        return adobe_subscription is not None and MANUAL_RENEWAL_ACTION in adobe_subscription.get(
            "allowedActions", []
        )

    def _get_adobe_subscriptions_by_sku(self, context) -> dict:
        """Return all Adobe subscriptions for the customer indexed by partial SKU."""
        adobe_client = get_adobe_client()
        deployment_id = get_deployment_id(context.order)
        all_subscriptions = adobe_client.get_subscriptions_by_deployment(
            context.authorization_id,
            context.adobe_customer_id,
            deployment_id,
        )
        return {get_partial_sku(sub["offerId"]): sub for sub in all_subscriptions["items"]}

    def _process_renewal_line(self, context, line, adobe_subscription) -> None:
        """Register a line as a manual renewal and split off any excess quantity."""
        sku = line["item"]["externalIds"]["vendor"]
        adobe_sub_id = adobe_subscription["subscriptionId"]
        requested_qty = line["quantity"]
        current_qty = adobe_subscription[Param.CURRENT_QUANTITY.value]
        renewal_qty = min(requested_qty, current_qty)
        excess_qty = requested_qty - renewal_qty

        logger.info(
            "%s: subscription %s (%s) requires manual renewal. "
            "requested_qty=%s, current_qty=%s, renewal_qty=%s, excess_qty=%s",
            context,
            sku,
            adobe_sub_id,
            requested_qty,
            current_qty,
            renewal_qty,
            excess_qty,
        )

        context.manual_renewal_lines[sku] = {
            "line": line,
            "adobe_subscription_id": adobe_sub_id,
            "offer_id": adobe_subscription["offerId"],
            "renewal_qty": renewal_qty,
            "excess_qty": excess_qty,
            "deployment_id": adobe_subscription.get("deploymentId"),
            "currency_code": adobe_subscription.get("currencyCode"),
        }

        for lst in (context.upsize_lines, context.new_lines):
            if line in lst:
                lst.remove(line)
                break

        if excess_qty > 0:
            context.new_lines.append({**line, "quantity": excess_qty, "oldQuantity": 0})
            logger.info(
                "%s: excess quantity %s for sku %s will be purchased as a new order",
                context,
                excess_qty,
                sku,
            )

    def _isolate_unsupported_renewals(self, context) -> None:
        """
        Validate the renewal preview and divert offers Adobe can't renew to new orders.

        Adobe stamps MANUAL_RENEWAL onto some offers that don't actually support
        auto-renewal, and rejects the whole batched PREVIEW_RENEWAL (see
        RENEWAL_UNSUPPORTED_ERROR_CODES) when one is present, without naming the offender.
        We probe: one batched preview first, then a per-line preview on failure. Survivors
        stay as renewals (their preview is stored for SubmitRenewalOrders); offenders are
        moved to the normal new-order path. Any other Adobe error propagates to the caller,
        which fails the order with a clear message.
        """
        adobe_client = get_adobe_client()
        ext_ref = f"{context.order_id}_RENEWAL"

        try:
            context.preview_late_renewal_order = self._preview_renewal(
                adobe_client, context, ext_ref, context.manual_renewal_lines
            )
        except AdobeAPIError as error:
            if not is_renewal_unsupported_error(error):
                raise
            logger.warning(
                "%s: batched renewal preview failed (%s); isolating per line",
                context,
                error,
            )
        else:
            return

        self._divert_unsupported_lines(adobe_client, context, ext_ref)

        if context.manual_renewal_lines:
            context.preview_late_renewal_order = self._preview_renewal(
                adobe_client, context, ext_ref, context.manual_renewal_lines
            )

    def _divert_unsupported_lines(self, adobe_client, context, ext_ref) -> None:
        """Preview each renewal line on its own and divert the offers Adobe can't renew."""
        for sku, info in list(context.manual_renewal_lines.items()):
            try:
                self._preview_renewal(adobe_client, context, f"{ext_ref}_{sku}", {sku: info})
            except AdobeAPIError as error:
                if not is_renewal_unsupported_error(error):
                    raise
                self._divert_renewal_to_new(context, sku, info)

    def _preview_renewal(self, adobe_client, context, ext_ref, lines):
        """Send a PREVIEW_RENEWAL request for the given renewal lines."""
        return adobe_client.create_renewal_order(
            context.authorization_id,
            context.adobe_customer_id,
            ext_ref,
            build_renewal_line_items(lines),
            order_type=ORDER_TYPE_PREVIEW_RENEWAL,
        )

    def _divert_renewal_to_new(self, context, sku, info) -> None:
        """Move a renewal line Adobe can't renew into the normal new-order path."""
        line = info["line"]
        full_qty = info["renewal_qty"] + info["excess_qty"]
        # Drop any excess new-line already added for this line so the SKU appears once.
        context.new_lines = [item for item in context.new_lines if item.get("id") != line.get("id")]
        if full_qty > 0:
            context.new_lines.append({**line, "quantity": full_qty, "oldQuantity": 0})
        context.diverted_renewal_lines[sku] = {"line": line, "quantity": full_qty}
        context.manual_renewal_lines.pop(sku)
        logger.info(
            "%s: sku %s does not support renewal; purchasing %s as a new order",
            context,
            sku,
            full_qty,
        )


class RecordRenewalFlexDiscounts(Step):
    """
    Record the flex discount codes the completed late-renewal RENEWAL order applied.

    The codes PreviewRenewalOrders requested per renewed subscription (kept on
    the late-renewal info) that the RENEWAL applied are added to the order's
    flexibleDiscounts parameter, next to the codes of the NEW order, so the
    redemptions are recorded from it. Runs after SubmitNewOrder, which rewrites
    the parameter from the NEW order, and before CompleteOrder, which persists it.
    """

    def __call__(self, client, context, next_step):
        """Record the flex discount codes of the completed RENEWAL order."""
        requested_codes = get_requested_renewal_codes(context.manual_renewal_lines)
        if requested_codes:
            for adobe_order in context.adobe_renewal_orders.values():
                context.order = set_renewal_flex_discounts_parameter(
                    context.order, adobe_order, requested_codes
                )
        next_step(client, context)


class SetupRenewalPlan(Step):
    """
    Resolve the renewal payload against the customer's Adobe subscriptions.

    Shared by the at-anniversary and renew-now renewal fulfillment flows.
    Each subscription referenced by the plan is matched to its Adobe
    representation and its current auto-renewal state is snapshotted before
    any mutation, so a reversal is always a restore-to-known-good. The full
    subscription list is kept on the context so the net-new creation step can
    detect scheduled subscriptions created by a previous attempt (idempotency).
    """

    def __call__(self, client, context, next_step):
        """Resolve the renewal payload against the customer's Adobe subscriptions."""
        context.renewal_payload = get_renewal_payload(context.order)
        if not self._enforce_flex_discount_codes(client, context):
            return

        plan_entries = context.renewal_payload.get("subscriptions", [])
        adobe_client = get_adobe_client()
        subscriptions = adobe_client.get_subscriptions(
            context.authorization_id,
            context.adobe_customer_id,
        )
        context.adobe_customer_subscriptions = subscriptions["items"]
        subscriptions_by_id = {
            subscription["subscriptionId"]: subscription
            for subscription in context.adobe_customer_subscriptions
        }

        context.renewal_plan_subscriptions = []
        for entry in plan_entries:
            adobe_subscription = subscriptions_by_id.get(entry["subscriptionId"])
            if not adobe_subscription:
                switch_order_to_failed(
                    client,
                    context.order,
                    ERR_RENEWAL_SUBSCRIPTION_NOT_FOUND.to_dict(
                        subscription_id=entry["subscriptionId"],
                    ),
                )
                logger.warning(
                    "%s: subscription %s from the renewal plan not found in Adobe",
                    context,
                    entry["subscriptionId"],
                )
                return

            context.renewal_plan_subscriptions.append(
                self._build_plan_entry(entry, adobe_subscription)
            )

        logger.info(
            "%s: renewal plan resolved (%s subscription(s), %s net-new item(s))",
            context,
            len(context.renewal_plan_subscriptions),
            len(context.renewal_payload.get("netNewItems", [])),
        )
        next_step(client, context)

    def _enforce_flex_discount_codes(self, client, context):
        """
        Enforce the one-flex-discount-code-per-line rule on every submitted line.

        Covers both existing-subscription entries and net-new items. Returns False as
        soon as one entry breaches the rule (the entry's handler has failed the order
        by then); True when every entry is valid.
        """
        entries = context.renewal_payload.get("subscriptions", []) + context.renewal_payload.get(
            "netNewItems", []
        )
        return all(
            self._enforce_one_flex_discount_code(client, context, entry) for entry in entries
        )

    def _enforce_one_flex_discount_code(self, client, context, entry):
        """
        Enforce Adobe's one-flex-discount-code-per-line rule on a renewal plan entry.

        The renewal payload is external input: a plan entry carrying more than
        one code would be rejected by Adobe with error 2147 at submission, so
        the order is failed upfront with a clear message instead. Applies to both
        existing-subscription entries and net-new items; a net-new item has no
        subscriptionId, so the message falls back to its offerId. Returns True
        when the entry is valid.
        """
        flex_discount_codes = entry.get("flexDiscountCodes") or []
        if len(flex_discount_codes) <= 1:
            return True

        joined_codes = ", ".join(flex_discount_codes)
        line_identifier = entry.get("subscriptionId") or entry.get("offerId")
        error = (
            f"subscription {line_identifier} carries "
            f"{len(flex_discount_codes)} codes ({joined_codes})"
        )
        logger.warning(
            "%s: renewal plan entry violates the one-flex-discount-code-per-line rule: %s",
            context,
            error,
        )
        switch_order_to_failed(
            client,
            context.order,
            ERR_FLEX_DISCOUNT_CODE_LIMIT.to_dict(error=error),
        )
        return False

    def _build_plan_entry(self, entry, adobe_subscription):
        auto_renewal = adobe_subscription.get("autoRenewal", {})
        return {
            "subscription_id": entry["subscriptionId"],
            "offer_id": entry.get("offerId") or adobe_subscription["offerId"],
            "renew": entry["renew"],
            "renewal_quantity": entry.get(Param.RENEWAL_QUANTITY.value) or 0,
            "flex_discount_codes": entry.get("flexDiscountCodes") or [],
            # Set by the wizard's Undo: the customer removed the code, so the codes
            # stored on the subscription are cleared rather than left untouched.
            "clear_flex_discount_codes": bool(entry.get("clearFlexDiscountCodes")),
            # A deployment subscription's lines carry its deployment and currency.
            "deployment_id": adobe_subscription.get("deploymentId"),
            "currency_code": adobe_subscription.get("currencyCode"),
            "snapshot": {
                "enabled": auto_renewal.get("enabled", False),
                "renewal_quantity": auto_renewal.get(Param.RENEWAL_QUANTITY.value),
                "flex_discount_codes": auto_renewal.get("flexDiscountCodes") or [],
                "renewed_quantity": adobe_subscription.get(Param.RENEWED_QUANTITY.value),
            },
        }


class PreviewRenewalOrders(Step):
    """
    Preview renewal orders.

    With select_flex_discounts, the step always previews the renewal itself,
    priced by Adobe: the price of each line (renewal_unit_price on its
    late-renewal info) is what UpdatePrices charges the late-renewal line at.
    The late-renewal lines also get the automatic best-code choice of the new
    lines: the store's Renewal codes eligible for
    each line are ranked (see select_renewal_flex_discounts), the best one is
    proposed on the PREVIEW_RENEWAL line and a code Adobe rejects is replaced by
    the next one. The accepted code of each line is left on its late-renewal
    info (flex_discount_code) for SubmitRenewalOrders to commit. The selection
    is best effort, as for the new lines: a store failure is notified and the
    renewal proceeds without a proposed code. CheckManualRenewalSubscriptions
    probes the renewal without codes first, so an offer Adobe can't renew is
    still told apart from a refused code.

    On validation (is_validation) no RENEWAL order can exist yet, so it is not
    looked up, and a failed preview is reported as a draft error.
    """

    def __init__(self, *, select_flex_discounts: bool = False, is_validation: bool = False):
        self.select_flex_discounts = select_flex_discounts
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Preview renewal orders."""
        if not context.manual_renewal_lines:
            next_step(client, context)
            return

        adobe_client = get_adobe_client()
        ext_ref = f"{context.order_id}_RENEWAL"

        existing_order = (
            None
            if self.is_validation
            else get_existing_renewal_order(adobe_client, context, ext_ref)
        )
        if existing_order:
            logger.info("%s: renewal order %s already exists", context, existing_order["orderId"])
            next_step(client, context)
            return

        candidates_by_sku = self._select_candidates(context) if self.select_flex_discounts else {}
        # CheckManualRenewalSubscriptions usually validates and stores the survivors' preview
        # already (unpriced); only build it here when it wasn't produced upstream or when
        # the priced preview, with the proposed codes, is required.
        if self.select_flex_discounts or context.preview_late_renewal_order is None:
            try:
                context.preview_late_renewal_order = self._validate_preview(
                    adobe_client, context, ext_ref, candidates_by_sku
                )
            except AdobeError as error:
                logger.exception("%s: preview renewal failed", context)
                fail_manual_renewal_preview(
                    client, context, error, is_validation=self.is_validation
                )
                return

        next_step(client, context)

    def _select_candidates(self, context) -> dict:
        """Return the ranked flex discount candidates per late-renewal SKU, {} on failure."""
        for info in context.manual_renewal_lines.values():
            info.pop("flex_discount_code", None)
            info.pop("renewal_unit_price", None)
        owned_partial_skus = get_owned_partial_skus(context)
        try:
            candidates_by_sku = select_renewal_flex_discounts(
                context, owned_partial_skus=owned_partial_skus
            )
        except Exception:
            logger.exception(
                "%s: failed to select the late-renewal flex discount candidates", context
            )
            send_exception(
                f"Error selecting the flex discount candidates of order {context.order_id}",
                "The flexible discount store could not be read or the candidates of the "
                "late-renewal lines could not be ranked; the renewal proceeds without a "
                "proposed discount and Adobe's preview decides the price:\n"
                f"- Customer ID: {context.adobe_customer_id or '-'}\n"
                f"- Order ID: {context.order_id}\n",
            )
            return {}
        for sku, candidates in candidates_by_sku.items():
            logger.info(
                "%s: flex discount candidates for late-renewal sku %s: %s",
                context,
                sku,
                ", ".join(candidate.code for candidate in candidates),
            )
        if not candidates_by_sku:
            logger.info("%s: no flex discount candidates for the late-renewal lines", context)
        return candidates_by_sku

    def _validate_preview(self, adobe_client, context, ext_ref, candidates_by_sku=None):
        """Validate all subscriptions via a single PREVIEW_RENEWAL request."""
        if self.select_flex_discounts:
            preview = self._preview_with_codes(
                adobe_client, context, ext_ref, candidates_by_sku or {}
            )
        else:
            preview = adobe_client.create_renewal_order(
                context.authorization_id,
                context.adobe_customer_id,
                ext_ref,
                self._build_line_items(context),
                order_type=ORDER_TYPE_PREVIEW_RENEWAL,
            )
        logger.info(
            "%s: preview renewal validated for %s subscription(s)",
            context,
            len(context.manual_renewal_lines),
        )
        return preview

    def _preview_with_codes(self, adobe_client, context, ext_ref, candidates_by_sku):
        """Preview the priced renewal with the best candidate per line, cascading on rejection."""
        line_numbers = get_renewal_line_numbers(context.manual_renewal_lines)
        codes_by_sku = {
            sku: [candidate.code for candidate in candidates]
            for sku, candidates in candidates_by_sku.items()
        }
        cascade = FlexDiscountCascade(
            candidates={line_numbers[sku]: list(codes) for sku, codes in codes_by_sku.items()}
        )
        preview = adobe_client.create_preview_renewal_order(
            context.authorization_id,
            context.adobe_customer_id,
            ext_ref,
            build_renewal_line_items(
                context.manual_renewal_lines,
                {sku: codes[0] for sku, codes in codes_by_sku.items()},
            ),
            cascade,
        )
        prices = {
            line_item.get("extLineItemNumber"): line_item["pricing"]["discountedPartnerPrice"]
            for line_item in preview["lineItems"]
            if (line_item.get("pricing") or {}).get("discountedPartnerPrice") is not None
        }
        for sku, info in context.manual_renewal_lines.items():
            code = cascade.selection.get(line_numbers[sku])
            if code:
                info["flex_discount_code"] = code
            price = prices.get(line_numbers[sku])
            if price is not None:
                info["renewal_unit_price"] = price
            else:
                logger.warning(
                    "%s: the renewal preview did not price late-renewal sku %s", context, sku
                )
        logger.info(
            "%s: late-renewal flex discounts selected=%s rejected=%s",
            context,
            cascade.selection,
            cascade.rejections,
        )
        notify_undiscounted_lines(
            context, cascade.selection, cascade.rejections, label="Renewal line"
        )
        return preview

    def _build_line_items(self, context):
        """Build all line items from all manual renewal subscriptions."""
        return build_renewal_line_items(context.manual_renewal_lines)


class SubmitRenewalOrders(Step):
    """
    Submits a single RENEWAL order for subscriptions identified by CheckManualRenewalSubscriptions.

    1. Validates all subscriptions via a single PREVIEW_RENEWAL order with all line items.
    2. Creates a single actual RENEWAL order using the preview line items.
    3. Waits for the order to reach PROCESSED status (retries if PENDING).
    The existing renewal order is detected by its externalReferenceId to ensure idempotency.
    """

    def __call__(self, client, context, next_step):
        """Submit a single RENEWAL order for all manual renewal subscriptions."""
        if not context.manual_renewal_lines:
            next_step(client, context)
            return

        adobe_client = get_adobe_client()
        ext_ref = f"{context.order_id}_RENEWAL"

        order = self.create_renewal_order(adobe_client, client, context, ext_ref)
        if order is None:
            return

        if order["status"] == AdobeOrderStatus.OPEN:
            logger.info("%s: renewal order %s is still pending", context, order["orderId"])
            return

        if order["status"] != AdobeOrderStatus.COMPLETE:
            switch_order_to_failed(
                client,
                context.order,
                ERR_MANUAL_RENEWAL_ORDER_FAILED.to_dict(
                    subscription_id=ext_ref,
                    error=f"unexpected status {order['status']}",
                ),
            )
            return

        context.adobe_renewal_orders[ext_ref] = order
        next_step(client, context)

    def create_renewal_order(self, adobe_client, client, context, ext_ref) -> dict | None:
        """Return an existing renewal order or create a new one after preview validation."""
        existing_order = get_existing_renewal_order(adobe_client, context, ext_ref)
        if existing_order:
            logger.info("%s: renewal order %s already exists", context, existing_order["orderId"])
            return existing_order

        order = self._submit_order(
            adobe_client, client, context, ext_ref, context.preview_late_renewal_order
        )
        if order is None:
            return None

        context.order = set_adobe_order_ids_created_parameter(context, [order["orderId"]])
        if any(
            info.get("flex_discount_code") or info.get("renewal_unit_price") is not None
            for info in context.manual_renewal_lines.values()
        ):
            # Keep the requested codes and the renewal prices across retries: once the
            # RENEWAL exists the preview is not repeated, yet UpdatePrices reprices the
            # lines and the codes are recorded on completion.
            context.order = update_ordering_parameter_value(
                context.order,
                Param.LATE_RENEWALS_INFO.value,
                get_late_renewals_info(context),
            )
        update_order(
            client,
            context.order_id,
            parameters=context.order["parameters"],
        )
        return order

    def _submit_order(self, adobe_client, client, context, ext_ref, preview):
        """Create a single actual RENEWAL order with all line items."""
        try:
            order = adobe_client.create_renewal_order(
                context.authorization_id,
                context.adobe_customer_id,
                ext_ref,
                build_committed_renewal_line_items(
                    preview["lineItems"],
                    get_requested_renewal_codes(context.manual_renewal_lines),
                ),
            )
            logger.info("%s: renewal order %s created", context, order.get("orderId"))
        except AdobeAPIError as error:
            logger.exception("%s: renewal order failed", context)
            switch_order_to_failed(
                client,
                context.order,
                ERR_MANUAL_RENEWAL_ORDER_FAILED.to_dict(
                    subscription_id=ext_ref,
                    error=error.message,
                ),
            )
            return None
        return order

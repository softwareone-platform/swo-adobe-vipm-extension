"""This module contains orders helper functions."""

import datetime as dt
import logging
from dataclasses import dataclass
from operator import itemgetter

from dateutil import parser
from django.conf import settings
from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.mpt import get_agreement, get_licensee, update_order

from adobe_vipm.adobe.client import get_adobe_client
from adobe_vipm.adobe.constants import (
    AdobeErrorCode,
    ResellerChangeAction,
    ThreeYearCommitmentStatus,
)
from adobe_vipm.adobe.errors import AdobeAPIError, AdobeHttpError, AdobeProductNotFoundError
from adobe_vipm.adobe.utils import get_3yc_commitment_request, get_item_by_partial_sku
from adobe_vipm.airtable.models import (
    get_adobe_product_by_marketplace_sku,
    get_skus_with_available_prices,
    get_skus_with_available_prices_3yc,
)
from adobe_vipm.flows.constants import (
    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA,
    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA,
    ERR_ADOBE_RESSELLER_CHANGE_PREVIEW,
    ERR_COMMITMENT_3YC_CONSUMABLES,
    ERR_COMMITMENT_3YC_EXPIRED_REJECTED_NO_COMPLIANT,
    ERR_COMMITMENT_3YC_LICENSES,
    ERR_COMMITMENT_3YC_VALIDATION,
    ERR_CUSTOMER_LOST_EXCEPTION,
    ERR_DOWNSIZE_MINIMUM_3YC_CONSUMABLES,
    ERR_DOWNSIZE_MINIMUM_3YC_GENERIC,
    ERR_SKU_AVAILABILITY,
    ERR_SKU_NOT_FOUND,
    MARKET_SEGMENT_GOVERNMENT,
    MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY,
    NUMBER_OF_DAYS_ALLOW_DOWNSIZE_IF_3YC,
    TEMPLATE_NAME_QUERY_3YC,
    Param,
)
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.errors import GovernmentLGANotValidOrderError, GovernmentNotValidOrderError
from adobe_vipm.flows.fulfillment.shared import (
    handle_error,
    switch_order_to_failed,
    switch_order_to_query,
)
from adobe_vipm.flows.pipeline import NextStep, Step
from adobe_vipm.flows.sync.agreement import sync_agreements_by_agreement_ids
from adobe_vipm.flows.utils import (
    get_administrative_item_ids,
    get_adobe_customer_id,
    get_adobe_order_id,
    get_due_date,
    get_market_segment,
    get_order_line_by_sku,
    get_ordering_parameter,
    get_price_item_by_line_sku,
    get_retry_count,
    is_3yc_commitment_ending_before_coterm,
    reset_order_error,
    reset_ordering_parameters_error,
    set_customer_data,
    set_order_error,
    split_downsizes_upsizes_new,
    strip_country_prefix_from_state,
)
from adobe_vipm.flows.utils.validation import validate_government_lga_data
from adobe_vipm.notifications import send_exception, send_warning
from adobe_vipm.utils import get_3yc_commitment, get_partial_sku

logger = logging.getLogger(__name__)


def manage_order_error(client, context, error_data, *, is_validation=False) -> None:
    """Set order error if is_validation flag is set, otherwise fail order."""
    if is_validation:
        context.order = set_order_error(context.order, error_data)
    else:
        switch_order_to_failed(client, context.order, error_data)


class PrepareCustomerData(Step):
    """Prepares customer data from order to Adobe format for further processing."""

    def __init__(self, *, is_validation):
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Prepares customer data from order to Adobe format for further processing."""
        licensee = context.order["agreement"]["licensee"]
        new_customer_data = {}
        if not context.customer_data.get(Param.COMPANY_NAME):
            new_customer_data[Param.COMPANY_NAME.value] = licensee["name"]

        if not context.customer_data.get(Param.ADDRESS):
            address = licensee["address"]
            new_customer_data[Param.ADDRESS.value] = {
                "country": address["country"],
                "state": strip_country_prefix_from_state(address.get("state"), address["country"]),
                "city": address["city"],
                "addressLine1": address["addressLine1"],
                "addressLine2": address.get("addressLine2"),
                "postCode": address["postCode"],
            }

        contact = licensee.get("contact")
        if not context.customer_data.get(Param.CONTACT) and contact:
            new_customer_data[Param.CONTACT.value] = {
                "firstName": contact["firstName"],
                "lastName": contact["lastName"],
                "email": contact["email"],
                "phone": contact.get("phone"),
            }

        if new_customer_data:
            context.order = set_customer_data(context.order, new_customer_data)
            if not self.is_validation:
                update_order(client, context.order_id, parameters=context.order["parameters"])

        next_step(client, context)


class SetupContext(Step):
    """
    Initialize the processing context.

    Enrich the order with the full representations of the agreement and the licensee
    retrieving them.
    If the Adobe customerId fulfillment parameter is set, then retrieve the customer
    object from adobe and set it.
    """

    def __call__(self, client: MPTClient, context: Context, next_step: NextStep) -> None:
        """Initialize the processing context."""
        adobe_client = get_adobe_client()
        context.order = reset_order_error(context.order)
        context.order = reset_ordering_parameters_error(context.order)
        context.order["agreement"] = get_agreement(client, context.order["agreement"]["id"])
        context.order["agreement"]["licensee"] = get_licensee(
            client, context.order["agreement"]["licensee"]["id"]
        )
        administrative_item_ids = get_administrative_item_ids(
            client, context.order["agreement"]["product"]["id"], context.order["lines"]
        )
        context.downsize_lines, context.upsize_lines, context.new_lines = (
            split_downsizes_upsizes_new(context.order, administrative_item_ids)
        )

        retry_count = get_retry_count(context.order)
        if retry_count and int(retry_count) > 0:
            # when due date parameter is created and new code to process it
            # is released, it may happen
            # that there are order in processing, that don't have
            # due date parameter. If such orders were processed at least once
            # means retry_count is set and it is > 0
            # just setup due date to not to send email, like new order was
            # created
            context.due_date = dt.datetime.now(tz=dt.UTC).date() + dt.timedelta(
                days=int(settings.EXTENSION_CONFIG.get("DUE_DATE_DAYS"))
            )
        else:
            # usual due date processing for new orders
            # or when order was in processing when due date parameter
            # was added, but extension didn't try to process it still
            # means process it like usual order and send email notification
            context.due_date = get_due_date(context.order)

        context.order_id = context.order["id"]
        context.type = context.order["type"]
        context.agreement_id = context.order["agreement"]["id"]
        context.authorization_id = context.order["authorization"]["id"]
        context.product_id = context.order["agreement"]["product"]["id"]
        context.seller_id = context.order["agreement"]["seller"]["id"]
        context.currency = context.order["agreement"]["listing"]["priceList"]["currency"]
        context.market_segment = get_market_segment(context.product_id)

        context.adobe_customer_id = get_adobe_customer_id(context.order)
        if context.adobe_customer_id:
            try:
                context.adobe_customer = adobe_client.get_customer(
                    context.authorization_id,
                    context.adobe_customer_id,
                )
            except AdobeAPIError as ex:
                if ex.code == AdobeErrorCode.INVALID_CUSTOMER:
                    error = f"Received Adobe error {ex.code} - {ex.message}"
                    logger.info(
                        "Received Adobe error %s - %s, assuming lost customer "
                        "and proceeding to fail the order.",
                        ex.code,
                        ex.message,
                    )
                    send_warning(f"Lost customer {context.adobe_customer_id}.", f"{error}")
                    switch_order_to_failed(
                        client,
                        context.order,
                        ERR_CUSTOMER_LOST_EXCEPTION.to_dict(error=error),
                    )
                    sync_agreements_by_agreement_ids(
                        client,
                        adobe_client,
                        [context.agreement_id],
                        dry_run=False,
                        sync_prices=False,
                    )
                    return
                logger.exception("%s: failed to retrieve Adobe customer.", context)
                return
        context.adobe_new_order_id = get_adobe_order_id(context.order)
        logger.info("%s: initialization completed.", context)
        next_step(client, context)


class Validate3YCCommitment(Step):
    """Validates 3YC parameters."""

    def __init__(self, *, is_validation=False):
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Validates 3YC parameters."""
        if context.adobe_return_orders:
            next_step(client, context)
            return

        if not context.adobe_customer:
            self._handle_new_purchase_order_validation(client, context, next_step)
            return

        commitment = self._get_commitment(context.adobe_customer)
        commitment_status = commitment.get("status", "")

        if self._should_query_commitment(commitment_status):
            logger.info(
                "%s: 3YC commitment request is in status %s",
                context,
                ThreeYearCommitmentStatus.REQUESTED,
            )
            switch_order_to_query(client, context.order, template_name=TEMPLATE_NAME_QUERY_3YC)
            return

        if self._is_commitment_expired_or_rejected(commitment_status, commitment, context):
            switch_order_to_failed(
                client,
                context.order,
                ERR_COMMITMENT_3YC_EXPIRED_REJECTED_NO_COMPLIANT.to_dict(
                    status=commitment.get("status")
                ),
            )
            return

        if not self._validate_commitment_requirements(client, context, commitment):
            return

        next_step(client, context)

    def _get_commitment(self, adobe_customer):
        return get_3yc_commitment_request(
            adobe_customer, is_recommitment=False
        ) or get_3yc_commitment(adobe_customer)

    def _handle_new_purchase_order_validation(self, client, context, next_step):
        logger.info(
            "%s: No Adobe customer found, validating 3YC quantities parameters",
            context,
        )
        if self.validate_3yc_quantities_parameters(client, context):
            next_step(client, context)

    def _should_query_commitment(self, commitment_status):
        return commitment_status == ThreeYearCommitmentStatus.REQUESTED and not self.is_validation

    def _validate_commitment_requirements(self, client, context, commitment):
        if not commitment or commitment["status"] in {
            ThreeYearCommitmentStatus.REQUESTED,
            ThreeYearCommitmentStatus.ACCEPTED,
        }:
            return True

        if self._validate_3yc_commitment_date_before_coterm_date(context, commitment):
            logger.info("%s: 3YC commitment end date is before coterm date", context)
            return True

        adobe_client = get_adobe_client()
        subscriptions = adobe_client.get_subscriptions(
            context.authorization_id,
            context.adobe_customer_id,
        )

        if not self._validate_items_in_subscriptions(client, context, subscriptions):
            return False

        return self._validate_minimum_quantities(client, context, commitment, subscriptions)

    def _validate_items_in_subscriptions(self, client, context, subscriptions):
        is_valid, error = self.validate_items_in_subscriptions(context, subscriptions)
        if not is_valid:
            manage_order_error(
                client,
                context,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(error=error),
                is_validation=self.is_validation,
            )
            return False
        return True

    def _validate_minimum_quantities(self, client, context, commitment, subscriptions):
        count_licenses, count_consumables = self.get_quantities(context, subscriptions)
        error = self.validate_minimum_quantity(
            context, commitment, count_licenses, count_consumables
        )
        if error:
            manage_order_error(
                client,
                context,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(error=error),
                is_validation=self.is_validation,
            )
            return False
        return True

    def _is_commitment_expired_or_rejected(self, commitment_status, commitment, context):
        if commitment_status in {
            ThreeYearCommitmentStatus.EXPIRED,
            ThreeYearCommitmentStatus.NONCOMPLIANT,
            ThreeYearCommitmentStatus.DECLINED,
        }:
            logger.info("%s: 3YC commitment is expired or noncompliant", context)
            return True

        if not commitment and context.customer_data.get("3YC") == ["Yes"]:
            logger.info("%s: 3YC commitment has been rejected", context)
            return True

        return False

    def _validate_3yc_commitment_date_before_coterm_date(self, context, commitment):
        return is_3yc_commitment_ending_before_coterm(context.adobe_customer, commitment)

    def get_quantities(self, context, subscriptions) -> tuple[float, float]:
        """Calculates licensees and consumables quantities of subscriptions."""
        count_licenses, count_consumables = self.get_licenses_and_consumables_count(
            context.market_segment, subscriptions
        )
        logger.info(
            "Quantities recovered from subscriptions. Licenses: %s, Consumables: %s",
            count_licenses,
            count_consumables,
        )

        count_licenses, count_consumables = self.process_lines_quantities(
            context,
            count_licenses=count_licenses,
            count_consumables=count_consumables,
            is_downsize=True,
        )

        count_licenses, count_consumables = self.process_lines_quantities(
            context,
            count_licenses=count_licenses,
            count_consumables=count_consumables,
            is_downsize=False,
        )
        logger.info(
            "Quantities processed for lines. Licenses: %s, Consumables: %s",
            count_licenses,
            count_consumables,
        )
        return count_licenses, count_consumables

    def manage_order_error(self, client, context, error) -> None:
        """Set order error if is_validation flag is set, otherwise fail order."""
        if self.is_validation:
            context.order = set_order_error(
                context.order,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(error=error),
            )
        else:
            switch_order_to_failed(
                client,
                context.order,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(error=error),
            )

    def get_licenses_and_consumables_count(
        self, market_segment: str, subscriptions: dict
    ) -> tuple[float, float]:
        """
        Get the count of licenses and consumables from the Adobe customer subscriptions.

        Args:
            market_segment: Adobe market segment.
            subscriptions: Adobe customer subscriptions.

        Returns:
            The count of licenses and consumables.
        """
        count_licenses = 0
        count_consumables = 0

        active_subscriptions = [
            sub for sub in subscriptions.get("items", []) if sub["autoRenewal"]["enabled"]
        ]
        for subscription in active_subscriptions:
            try:
                sku = get_adobe_product_by_marketplace_sku(
                    get_partial_sku(subscription["offerId"]), market_segment
                )
            except AdobeProductNotFoundError:
                logger.exception(
                    "Adobe product not found for SKU: %s", get_partial_sku(subscription["offerId"])
                )
                send_exception(
                    "Adobe product not found in airtable for SKU: %s",
                    get_partial_sku(subscription["offerId"]),
                )
                continue

            if not sku.is_valid_3yc_type():
                continue

            if sku.is_consumable():
                count_consumables += subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]
            else:
                count_licenses += subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]

        return count_licenses, count_consumables

    def process_lines_quantities(
        self,
        context,
        count_licenses=0,
        count_consumables=0,
        *,
        is_downsize=False,
    ) -> tuple[float, float]:
        """Calculates quantities for licensees and consumables for downsize or upsize lines."""
        lines = context.downsize_lines if is_downsize else context.upsize_lines + context.new_lines

        for line in lines:
            delta = self._calculate_delta(line, is_downsize)
            try:
                sku = get_adobe_product_by_marketplace_sku(
                    line["item"]["externalIds"]["vendor"], context.market_segment
                )
            except AdobeProductNotFoundError:
                logger.exception(
                    "Adobe product not found for SKU: %s", line["item"]["externalIds"]["vendor"]
                )
                send_exception(
                    "Adobe product not found in airtable for SKU: %s",
                    line["item"]["externalIds"]["vendor"],
                )
                continue

            if not sku.is_valid_3yc_type():
                continue

            count_licenses, count_consumables = self._update_counts(
                sku, delta, count_licenses, count_consumables, is_downsize=is_downsize
            )

        return count_licenses, count_consumables

    def _calculate_delta(self, line, is_downsize) -> float:
        """Calculate the quantity delta for a line."""
        if is_downsize:
            return line["oldQuantity"] - line["quantity"]
        return line["quantity"] - line["oldQuantity"]

    def _update_counts(self, sku, delta, count_licenses, count_consumables, *, is_downsize):
        """Update license and consumable counts based on SKU type and delta."""
        if sku.is_consumable():
            count_consumables += delta if not is_downsize else -delta
        else:
            count_licenses += delta if not is_downsize else -delta

        return count_licenses, count_consumables

    def validate_items_in_subscriptions(self, context, subscriptions) -> tuple[bool, str]:
        """Validates items quantities in subscriptions."""
        if subscriptions.get("items", []):
            for line in context.downsize_lines + context.upsize_lines:
                adobe_item = get_item_by_partial_sku(
                    subscriptions["items"], line["item"]["externalIds"]["vendor"]
                )
                if not adobe_item:
                    vendor_id = line["item"]["externalIds"]["vendor"]
                    return False, f"Item {vendor_id} not found in Adobe subscriptions"
        return True, None

    def validate_minimum_quantity(  # ruff:ignore[complex-structure]
        self,
        context,
        commitment,
        count_licenses,
        count_consumables,
    ):
        """Validates minimum items quantities in subscriptions."""
        is_invalid_license_minimum = False
        is_invalid_consumable_minimum = False
        minimum_licenses = 0
        minimum_consumables = 0

        for mq in commitment["minimumQuantities"]:
            if mq["offerType"] == "LICENSE" and count_licenses < mq["quantity"]:
                is_invalid_license_minimum = True
                minimum_licenses = mq["quantity"]
            if mq["offerType"] == "CONSUMABLES" and count_consumables < mq["quantity"]:
                is_invalid_consumable_minimum = True
                minimum_consumables = mq["quantity"]

        if is_invalid_consumable_minimum and is_invalid_license_minimum:
            logger.error(
                "%s: failed due to reduction quantity is not allowed below "
                "the minimum commitment of licenses and consumables",
                context,
            )
            return ERR_DOWNSIZE_MINIMUM_3YC_GENERIC.format(
                minimum_licenses=minimum_licenses,
                minimum_consumables=minimum_consumables,
            )

        if is_invalid_license_minimum:
            logger.error(
                "%s: failed due to reduction quantity is not allowed below "
                "the minimum commitment of licenses",
                context,
            )
            return ERR_COMMITMENT_3YC_LICENSES.format(
                selected_licenses=count_licenses, minimum_licenses=minimum_licenses
            )

        if is_invalid_consumable_minimum:
            logger.error(
                "%s: failed due to reduction quantity is not allowed below"
                " the minimum commitment of consumables",
                context,
            )
            return ERR_DOWNSIZE_MINIMUM_3YC_CONSUMABLES.format(
                selected_consumables=count_consumables, minimum_consumables=minimum_consumables
            )

        return None

    def validate_3yc_quantities_parameters(self, client, context):
        """
        Validate the 3YC commitment quantities are not allowed below the minimum commitment.

        For both licenses and consumables.
        """
        count_licenses, count_consumables = self.get_quantities(context, {})

        if count_licenses == 0 and count_consumables == 0:
            return True

        minimum_licenses_commited = int(context.customer_data.get("3YCLicenses", 0) or 0)
        minimum_consumables_commited = int(context.customer_data.get("3YCConsumables", 0) or 0)

        if count_licenses < minimum_licenses_commited:
            manage_order_error(
                client,
                context,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(
                    error=ERR_COMMITMENT_3YC_LICENSES.format(
                        selected_licenses=count_licenses, minimum_licenses=minimum_licenses_commited
                    )
                ),
                is_validation=self.is_validation,
            )
            return False

        if count_consumables < minimum_consumables_commited:
            manage_order_error(
                client,
                context,
                ERR_COMMITMENT_3YC_VALIDATION.to_dict(
                    error=ERR_COMMITMENT_3YC_CONSUMABLES.format(
                        selected_consumables=count_consumables,
                        minimum_consumables=minimum_consumables_commited,
                    )
                ),
                is_validation=self.is_validation,
            )
            return False

        return True


# Decimals of a late-renewal line unit price blended with its excess quantity.
UNIT_PRICE_DECIMALS = 2


@dataclass(frozen=True)
class LinePrice:
    """The unit price UpdatePrices sets on an order line, and where it comes from."""

    unit_price: float
    source: str


class UpdatePrices(Step):
    """
    Update the order line prices from Adobe's previews.

    Two sources price the lines:

    - the PREVIEW of the new and upsize lines (pricing.discountedPartnerPrice),
      until the NEW order is placed;
    - the late-renewal lines (context.manual_renewal_lines), priced at the
      renewal price PreviewRenewalOrders read from the priced PREVIEW_RENEWAL
      (renewal_unit_price). The price is kept on the lateRenewalsInfo parameter,
      so a retry prices the lines again without repeating the renewal preview.

    A late-renewal line whose requested quantity exceeds the subscription's
    renews part of it and buys the excess as a new line: its unit price is the
    quantity-weighted blend of both prices, so the line total matches what
    Adobe charges. Such a line is only repriced when both prices are known, so
    a retry never blends an already blended price. Lines without a price from
    either source keep theirs.

    Every order line is logged with its quantity, its previous and new unit
    price and the source of the new one (preview, quantity, flex discount
    code), so the prices of the renewal and new lines can be checked.
    """

    def __init__(self, *, is_validation: bool) -> None:
        self.is_validation = is_validation

    def __call__(self, client, context, next_step):
        """Update the order line prices from Adobe's previews."""
        new_prices = self._get_new_line_prices(context)
        prices = {**new_prices, **self._get_renewal_line_prices(context, new_prices)}
        if not prices:
            next_step(client, context)
            return

        self._log_prices(context, prices)
        updated_lines = sorted(
            (
                {
                    "id": line["id"],
                    "price": {"unitPP": self._get_unit_price(prices, line)},
                }
                for line in context.order["lines"]
            ),
            key=itemgetter("id"),
        )
        if self.is_validation:
            context.order["lines"] = updated_lines
        else:
            for line in context.order["lines"]:
                line_price = prices.get(line["id"])
                if line_price is not None:
                    line["price"] = {**line["price"], "unitPP": line_price.unit_price}
            update_order(client, context.order_id, lines=updated_lines)
            logger.info("%s: order lines prices updated successfully", context)

        next_step(client, context)

    def _get_unit_price(self, prices: dict, line: dict) -> float:
        line_price = prices.get(line["id"])
        return line["price"]["unitPP"] if line_price is None else line_price.unit_price

    def _log_prices(self, context, prices: dict) -> None:
        """Log the previous and new unit price of every order line and where it comes from."""
        for line in sorted(context.order["lines"], key=itemgetter("id")):
            sku = ((line.get("item") or {}).get("externalIds") or {}).get("vendor", "-")
            previous_price = line["price"]["unitPP"]
            line_price = prices.get(line["id"])
            if line_price is None:
                logger.info(
                    "%s: price of line %s (sku %s, quantity %s) unchanged at %s: "
                    "no preview prices it",
                    context,
                    line["id"],
                    sku,
                    line.get("quantity"),
                    previous_price,
                )
                continue
            logger.info(
                "%s: price of line %s (sku %s, quantity %s) updated from %s to %s, from %s",
                context,
                line["id"],
                sku,
                line.get("quantity"),
                previous_price,
                line_price.unit_price,
                line_price.source,
            )

    def _get_new_line_prices(self, context) -> dict:
        """Return the price of each line the PREVIEW of the new/upsize lines priced."""
        if context.adobe_new_order or not context.adobe_preview_order:
            return {}
        line_items = context.adobe_preview_order["lineItems"]
        preview_prices = {
            line_item["offerId"]: line_item["pricing"]["discountedPartnerPrice"]
            for line_item in line_items
        }
        prices = {}
        for line_item in line_items:
            line = get_order_line_by_sku(context.order, line_item["offerId"])
            price_item = get_price_item_by_line_sku(
                preview_prices, line["item"]["externalIds"]["vendor"]
            )
            prices[line["id"]] = LinePrice(
                unit_price=price_item[1],
                source=(f"PREVIEW {self._describe_preview_line(line_item, price_item[1])}"),
            )
        return prices

    def _get_renewal_line_prices(self, context, new_prices: dict) -> dict:
        """Return the price of each late-renewal line, blended with its excess quantity."""
        prices = {}
        for sku, info in context.manual_renewal_lines.items():
            renewal_price = info.get("renewal_unit_price")
            if renewal_price is None:
                logger.info(
                    "%s: no renewal price for late-renewal sku %s (subscription %s)",
                    context,
                    sku,
                    info["adobe_subscription_id"],
                )
                continue
            line_id = info["line"]["id"]
            excess_qty = info.get("excess_qty") or 0
            renewal_source = self._describe_renewal(info, renewal_price)
            new_price = new_prices.get(line_id)
            if not excess_qty:
                prices[line_id] = LinePrice(unit_price=renewal_price, source=renewal_source)
            elif new_price is not None:
                prices[line_id] = LinePrice(
                    unit_price=self._blend(
                        info["renewal_qty"], renewal_price, excess_qty, new_price.unit_price
                    ),
                    source=f"blend of {renewal_source} and {new_price.source}",
                )
            else:
                logger.info(
                    "%s: no new-line price for the excess quantity %s of late-renewal sku %s "
                    "(%s), line price left unchanged",
                    context,
                    excess_qty,
                    sku,
                    renewal_source,
                )
        return prices

    def _describe_preview_line(self, line_item: dict, unit_price: float) -> str:
        codes = ",".join(line_item.get("flexDiscountCodes") or []) or "none"
        return (
            f"line {line_item.get('extLineItemNumber')} offer {line_item['offerId']} "
            f"quantity {line_item.get('quantity')} at {unit_price} (flex discount {codes})"
        )

    def _describe_renewal(self, info: dict, renewal_price: float) -> str:
        code = info.get("flex_discount_code") or "none"
        return (
            f"PREVIEW_RENEWAL subscription {info['adobe_subscription_id']} "
            f"offer {info['offer_id']} quantity {info['renewal_qty']} at {renewal_price} "
            f"(flex discount {code})"
        )

    def _blend(self, renewal_qty, renewal_price, excess_qty, new_price) -> float:
        total = renewal_qty * renewal_price + excess_qty * new_price
        return round(total / (renewal_qty + excess_qty), UNIT_PRICE_DECIMALS)


class FetchResellerChangeData(Step):
    """Fetch reseller change data from Adobe."""

    def __init__(self, *, is_validation: bool) -> None:
        self.is_validation = is_validation

    def __call__(self, mpt_client, context, next_step):
        """Fetch reseller change data from Adobe."""
        if context.adobe_customer_id:
            next_step(mpt_client, context)
            return

        authorization_id = context.order["authorization"]["id"]
        seller_id = context.order["agreement"]["seller"]["id"]
        reseller_change_code = get_ordering_parameter(context.order, Param.CHANGE_RESELLER_CODE)
        admin_email = get_ordering_parameter(context.order, Param.ADOBE_CUSTOMER_ADMIN_EMAIL)

        adobe_client = get_adobe_client()

        logger.info(
            "%s: Executing the preview reseller change with %s and %s",
            context,
            reseller_change_code.get("value"),
            admin_email.get("value"),
        )
        try:
            context.adobe_transfer = adobe_client.reseller_change_request(
                authorization_id,
                seller_id,
                reseller_change_code.get("value"),
                admin_email.get("value"),
                ResellerChangeAction.PREVIEW,
            )
        except AdobeHttpError as ex:
            error_data = ERR_ADOBE_RESSELLER_CHANGE_PREVIEW.to_dict(
                reseller_change_code=reseller_change_code.get("value"),
                error=str(ex),
            )
            handle_error(
                mpt_client,
                context,
                error_data,
                is_validation=self.is_validation,
                parameter=Param.CHANGE_RESELLER_CODE,
            )
            return

        next_step(mpt_client, context)


class ValidateResellerChange(Step):
    """Validate the reseller change data."""

    def __init__(self, *, is_validation: bool) -> None:
        self.is_validation = is_validation

    def __call__(self, mpt_client, context, next_step):
        """Validate the reseller change data."""
        if context.adobe_customer_id:
            next_step(mpt_client, context)
            return

        if not self._validate_government_reseller_change(mpt_client, context):
            return

        expiry_date = context.adobe_transfer["approval"]["expiry"]
        reseller_change_code = get_ordering_parameter(context.order, Param.CHANGE_RESELLER_CODE)[
            "value"
        ]

        if parser.parse(expiry_date).date() < dt.datetime.now(tz=dt.UTC).date():
            error_data = ERR_ADOBE_RESSELLER_CHANGE_PREVIEW.to_dict(
                reseller_change_code=reseller_change_code,
                error="Reseller change code has expired",
            )
            handle_error(
                mpt_client,
                context,
                error_data,
                is_validation=self.is_validation,
                parameter=Param.CHANGE_RESELLER_CODE,
            )
            return

        next_step(mpt_client, context)

    def _validate_government_reseller_change(self, mpt_client, context):
        if get_market_segment(context.order["product"]["id"]) in {
            MARKET_SEGMENT_GOVERNMENT,
            MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY,
        }:
            try:
                validate_government_lga_data(context.order, context.adobe_transfer)
            except GovernmentLGANotValidOrderError:
                handle_error(
                    mpt_client,
                    context,
                    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA.to_dict(),
                    is_validation=self.is_validation,
                    parameter=Param.CHANGE_RESELLER_CODE,
                )
                return False
            except GovernmentNotValidOrderError:
                handle_error(
                    mpt_client,
                    context,
                    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA.to_dict(),
                    is_validation=self.is_validation,
                    parameter=Param.CHANGE_RESELLER_CODE,
                )
                return False
        return True


class ValidateSkuAvailability(Step):
    """Validate the SKU availability."""

    def __init__(self, *, is_validation: bool) -> None:
        self.is_validation = is_validation

    def __call__(self, mpt_client, context, next_step):
        """Validate the SKU availability."""
        try:
            adobe_skus = self._get_adobe_skus(context)
        except AdobeProductNotFoundError as error:
            context.validation_succeeded = False
            manage_order_error(
                mpt_client,
                context,
                ERR_SKU_NOT_FOUND.to_dict(message=str(error)),
                is_validation=self.is_validation,
            )
            return

        commitment = get_3yc_commitment(context.adobe_customer)
        if commitment and commitment["status"] == ThreeYearCommitmentStatus.COMMITTED:
            commitment_end_date = dt.date.fromisoformat(commitment["endDate"])
            if commitment_end_date > (
                dt.datetime.now(tz=dt.UTC).date()
                + dt.timedelta(days=NUMBER_OF_DAYS_ALLOW_DOWNSIZE_IF_3YC)
            ):
                next_step(mpt_client, context)
                return
            commitment_start_date = dt.date.fromisoformat(commitment["startDate"])
            skus_with_prices = get_skus_with_available_prices_3yc(
                context.product_id, context.currency, commitment_start_date, adobe_skus
            )
        else:
            skus_with_prices = get_skus_with_available_prices(
                context.product_id, context.currency, adobe_skus
            )

        missing_skus = [sku for sku in adobe_skus if sku not in skus_with_prices]
        if missing_skus:
            logger.warning(
                "SKU availability validation failed. Missing SKUs: %s. Available SKUs: %s",
                missing_skus,
                skus_with_prices,
            )
            context.validation_succeeded = False
            manage_order_error(
                mpt_client,
                context,
                ERR_SKU_AVAILABILITY.to_dict(
                    missing_skus=missing_skus, available_skus=skus_with_prices
                ),
                is_validation=self.is_validation,
            )
            return

        logger.info("SKU availability validation passed. All SKUs found in pricing.")
        next_step(mpt_client, context)

    def _get_adobe_skus(self, context):
        return [
            get_adobe_product_by_marketplace_sku(
                line["item"]["externalIds"]["vendor"], context.market_segment
            ).vendor_external_id
            for line in context.new_lines + context.upsize_lines + context.downsize_lines
        ]


class ValidateGovernmentTransfer(Step):
    """Validate the government transfer."""

    def __init__(self, *, is_validation: bool) -> None:
        self.is_validation = is_validation

    def __call__(self, mpt_client, context, next_step):
        """Validate the government transfer."""
        if get_market_segment(context.order["product"]["id"]) not in {
            MARKET_SEGMENT_GOVERNMENT,
            MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY,
        }:
            next_step(mpt_client, context)
            return
        adobe_client = get_adobe_client()
        adobe_customer = adobe_client.get_customer(
            context.order["authorization"]["id"], context.customer_id
        )
        try:
            validate_government_lga_data(context.order, adobe_customer)
        except GovernmentLGANotValidOrderError:
            handle_error(
                mpt_client,
                context,
                ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA.to_dict(),
                is_validation=self.is_validation,
                parameter=Param.MEMBERSHIP_ID,
            )
            return
        except GovernmentNotValidOrderError:
            handle_error(
                mpt_client,
                context,
                ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA.to_dict(),
                is_validation=self.is_validation,
                parameter=Param.MEMBERSHIP_ID,
            )
            return

        next_step(mpt_client, context)

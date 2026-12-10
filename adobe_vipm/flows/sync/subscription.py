import datetime as dt
import logging
import traceback

from mpt_extension_sdk.mpt_http import mpt
from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.wrap_http_error import MPTError as SDKMPTError
from requests.exceptions import RequestException

from adobe_vipm.flows.constants import Param
from adobe_vipm.flows.sync.price_manager import PriceManager
from adobe_vipm.flows.utils import notification
from adobe_vipm.flows.utils.parameter import get_fulfillment_parameter
from adobe_vipm.flows.utils.template import get_template_data_by_adobe_subscription

logger = logging.getLogger(__name__)


class SubscriptionSyncer:
    """
    Handles synchronization of subscriptions between internal systems and Adobe.

    Attributes:
        mpt_client (MPTClient): The client used to interact with the MPT system.
        agreement (dict): The agreement data that includes product and listing details.
        customer (dict): The customer data including coterm date and other details.
        adobe_subscriptions (list[dict]): A list of Adobe subscriptions to be synchronized.
        subscriptions_for_update (list[dict]): A list of subscriptions requiring updates.
        dry_run (bool): Specifies whether the operation should simulate updates without
            making actual changes.
    """

    def __init__(
        self,
        mpt_client: MPTClient,
        agreement: dict,
        adobe_customer: dict,
        adobe_subscriptions: list[dict],
        subscriptions_for_update: list[dict],
        *,
        dry_run: bool,
    ) -> None:
        self._subscriptions_for_update = subscriptions_for_update
        self._mpt_client = mpt_client
        self._agreement = agreement
        self._product_id = agreement["product"]["id"]
        self._currency = agreement["listing"]["priceList"]["currency"]
        self._agreement_id = agreement["id"]
        self._authorization_id: str = agreement["authorization"]["id"]
        self._seller_id: str = agreement["seller"]["id"]
        self._licensee_id: str = agreement["licensee"]["id"]
        self._adobe_customer = adobe_customer
        self._adobe_subscriptions = adobe_subscriptions
        self._dry_run = dry_run

    def sync(self, *, sync_prices: bool) -> None:
        """
        Synchronizes subscriptions.

        Args:
            sync_prices (bool): Indicates whether to synchronize subscription pricing details.
        """
        logger.info("Synchronizing subscriptions.")
        try:
            processable_lines = [
                (subscription["lines"][0], actual_sku)
                for subscription, _, actual_sku in self._subscriptions_for_update
            ]
            price_manager = PriceManager(
                self._mpt_client,
                self._adobe_customer,
                processable_lines,
                self._agreement_id,
                self._agreement["listing"]["priceList"]["id"],
            )
            skus = [subscription[2] for subscription in self._subscriptions_for_update]
            prices = price_manager.get_sku_prices_for_agreement_lines(
                skus, self._product_id, self._currency
            )

            for subscription, adobe_subscription, actual_sku in self._subscriptions_for_update:
                if actual_sku not in prices:
                    logger.error(
                        "No price found for subscription %s sku %s; "
                        "updating other properties without changing the price.",
                        subscription["id"],
                        actual_sku,
                    )

                self._update_subscription(
                    actual_sku,
                    adobe_subscription,
                    prices,
                    subscription,
                    sync_prices=sync_prices,
                )
        except Exception:
            logger.exception("Error synchronizing agreement %s.", self._agreement_id)
            notification.notify_agreement_unhandled_exception_in_teams(
                self._agreement_id, traceback.format_exc()
            )

    def sync_scheduled(self, scheduled_subscriptions: list[tuple[dict, dict]]) -> None:
        """
        Sync only the auto-renewal settings of scheduled (1009) Adobe subscriptions.

        Args:
            scheduled_subscriptions: (mpt subscription, adobe subscription) pairs.
        """
        for mpt_subscription, adobe_subscription in scheduled_subscriptions:
            self._update_scheduled_subscription(mpt_subscription, adobe_subscription)

    def _update_scheduled_subscription(
        self, mpt_subscription: dict, adobe_subscription: dict
    ) -> None:
        auto_renewal_enabled = adobe_subscription["autoRenewal"]["enabled"]
        adobe_renewal_quantity = adobe_subscription["autoRenewal"].get(Param.RENEWAL_QUANTITY.value)
        renewal_quantity = "" if adobe_renewal_quantity is None else str(adobe_renewal_quantity)
        mpt_renewal_quantity = get_fulfillment_parameter(
            mpt_subscription, Param.RENEWAL_QUANTITY.value
        ).get("value")
        if (
            mpt_subscription.get("autoRenew") == auto_renewal_enabled
            and mpt_renewal_quantity == renewal_quantity
        ):
            return

        fulfillment_params = {
            "fulfillment": [
                {"externalId": Param.RENEWAL_QUANTITY.value, "value": renewal_quantity},
                {
                    "externalId": Param.LAST_SYNC_DATE.value,
                    "value": dt.datetime.now(tz=dt.UTC).date().isoformat(),
                },
            ],
        }
        if self._dry_run:
            logger.info(
                "Dry run mode: skipping auto-renewal update of scheduled subscription %s with: "
                "autoRenew: %s, parameters: %s",
                mpt_subscription["id"],
                auto_renewal_enabled,
                fulfillment_params,
            )
            return

        try:
            mpt.update_agreement_subscription(
                self._mpt_client,
                mpt_subscription["id"],
                parameters=fulfillment_params,
                autoRenew=auto_renewal_enabled,
            )
        except (SDKMPTError, RequestException):
            logger.exception(
                "Failed to update auto-renewal of scheduled subscription %s.",
                mpt_subscription["id"],
            )
            return

        logger.info(
            "Updated auto-renewal of scheduled subscription %s: autoRenew=%s, renewalQuantity=%s",
            mpt_subscription["id"],
            auto_renewal_enabled,
            renewal_quantity,
        )

    def _update_subscription(
        self,
        actual_sku: str,
        adobe_subscription: dict,
        prices: dict,
        subscription: dict,
        *,
        sync_prices: bool,
    ) -> None:
        # A business requirement for Adobe is that subscription has 1-1 relation with item.
        line_id = subscription["lines"][0]["id"]
        logger.info(
            "Updating subscription: %s (%s): sku=%s", subscription["id"], line_id, actual_sku
        )
        fulfillment_params = {
            "fulfillment": [
                {"externalId": Param.ADOBE_SKU.value, "value": actual_sku},
                {
                    "externalId": Param.CURRENT_QUANTITY.value,
                    "value": str(adobe_subscription[Param.CURRENT_QUANTITY.value]),
                },
                {
                    "externalId": Param.RENEWAL_QUANTITY.value,
                    "value": str(adobe_subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]),
                },
                {
                    "externalId": Param.RENEWAL_DATE.value,
                    "value": str(adobe_subscription["renewalDate"]),
                },
                {
                    "externalId": Param.LAST_SYNC_DATE.value,
                    "value": dt.datetime.now(tz=dt.UTC).date().isoformat(),
                },
            ],
        }
        lines = [
            {
                "id": line_id,
                "quantity": adobe_subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value],
            }
        ]
        if sync_prices and actual_sku in prices:
            lines[0]["price"] = {"unitPP": prices[actual_sku]}
        else:
            logger.info(
                "Skipping price sync - sync_prices %s, price available %s.",
                sync_prices,
                actual_sku in prices,
            )

        template_data = get_template_data_by_adobe_subscription(
            adobe_subscription, self._product_id
        )
        auto_renewal_enabled = adobe_subscription["autoRenewal"]["enabled"]
        if self._dry_run:
            logger.info(
                "Dry run mode: skipping update agreement subscription %s with: \n lines: %s \n "
                "parameters: %s \n commitmentDate: %s \n autoRenew: %s \n template: %s",
                subscription["id"],
                lines,
                fulfillment_params,
                adobe_subscription["renewalDate"],
                auto_renewal_enabled,
                template_data,
            )
        else:
            mpt.update_agreement_subscription(
                self._mpt_client,
                subscription["id"],
                lines=lines,
                parameters=fulfillment_params,
                commitmentDate=adobe_subscription["renewalDate"],
                autoRenew=auto_renewal_enabled,
                template=template_data,
            )

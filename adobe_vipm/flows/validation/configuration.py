import logging
from typing import Any

from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.mpt import get_agreement_subscription

from adobe_vipm.flows.constants import ERR_AUTO_RENEWAL_NOT_SUPPORTED
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.helpers import SetupContext
from adobe_vipm.flows.pipeline import NextStep, Pipeline, Step
from adobe_vipm.flows.utils import set_order_error
from adobe_vipm.flows.utils.auto_renewal import get_auto_renewal_unsupported_items
from adobe_vipm.flows.utils.validation import is_renewal_order
from adobe_vipm.flows.validation.shared import (
    ValidateNoEarlyRenewal,
    ValidateNoStagedRenewal,
)

logger = logging.getLogger(__name__)


class ValidateAutoRenewalSupported(Step):
    """
    Reject turning auto-renewal on for items Adobe cannot auto-renew.

    Which items are affected is decided by ``get_auto_renewal_unsupported_items``.
    Renewal-wizard orders are skipped.

    The validation payload lists each subscription without its lines and external ids, so
    every subscription the order turns auto-renewal on for is read from MPT, keeping the
    order's requested ``autoRenew`` value.
    """

    def __call__(self, client: MPTClient, context: Context, next_step: NextStep) -> None:
        """Reject the order when it turns auto-renewal on for an unsupported item."""
        if is_renewal_order(context.order):
            next_step(client, context)
            return

        unsupported_items = get_auto_renewal_unsupported_items(
            self._get_order_with_full_subscriptions(client, context.order),
            context.authorization_id,
            context.adobe_customer_id,
            context.market_segment,
        )
        if unsupported_items:
            logger.info(
                "%s: auto-renewal is not supported for %s",
                context,
                unsupported_items,
            )
            context.validation_succeeded = False
            context.order = set_order_error(
                context.order,
                ERR_AUTO_RENEWAL_NOT_SUPPORTED.to_dict(items=", ".join(unsupported_items)),
            )
            return

        next_step(client, context)

    def _get_order_with_full_subscriptions(
        self, client: MPTClient, order: dict[str, Any]
    ) -> dict[str, Any]:
        subscriptions = [
            {
                **get_agreement_subscription(client, subscription["id"]),
                "autoRenew": subscription["autoRenew"],
            }
            if subscription["autoRenew"]
            else subscription
            for subscription in order["subscriptions"]
        ]
        return {**order, "subscriptions": subscriptions}


def validate_configuration_order(client: MPTClient, order: dict) -> tuple[bool, dict]:
    """Validate configuration order pipeline."""
    pipeline = Pipeline(
        SetupContext(),
        ValidateNoEarlyRenewal(),
        ValidateNoStagedRenewal(),
        ValidateAutoRenewalSupported(),
    )
    context = Context(order=order)
    pipeline.run(client, context)

    return not context.validation_succeeded, context.order

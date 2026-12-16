from copy import deepcopy

import pytest

from adobe_vipm.flows.constants import ERR_AUTO_RENEWAL_NOT_SUPPORTED
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.helpers import SetupContext
from adobe_vipm.flows.validation.configuration import (
    ValidateAutoRenewalSupported,
    validate_configuration_order,
)
from adobe_vipm.flows.validation.shared import (
    ValidateNoEarlyRenewal,
    ValidateNoStagedRenewal,
)


def test_validate_configuration_order(mocker):
    mocked_pipeline_instance = mocker.MagicMock()
    mocked_pipeline_ctor = mocker.patch(
        "adobe_vipm.flows.validation.configuration.Pipeline",
        return_value=mocked_pipeline_instance,
    )
    mocked_context = mocker.MagicMock()
    mocked_context_ctor = mocker.patch(
        "adobe_vipm.flows.validation.configuration.Context", return_value=mocked_context
    )
    mocked_client = mocker.MagicMock()
    mocked_order = mocker.MagicMock()

    validate_configuration_order(mocked_client, mocked_order)  # act

    expected_steps = [
        SetupContext,
        ValidateNoEarlyRenewal,
        ValidateNoStagedRenewal,
        ValidateAutoRenewalSupported,
    ]
    actual_steps = [type(step) for step in mocked_pipeline_ctor.mock_calls[0].args]
    assert actual_steps == expected_steps
    mocked_context_ctor.assert_called_once_with(order=mocked_order)
    mocked_pipeline_instance.run.assert_called_once_with(mocked_client, mocked_context)


@pytest.fixture
def mock_get_unsupported_items(mocker):
    return mocker.patch(
        "adobe_vipm.flows.validation.configuration.get_auto_renewal_unsupported_items",
        autospec=True,
        return_value=[],
    )


SUBSCRIPTION_URL = "https://localhost/public/v1/commerce/subscriptions/SUB-1000-2000-3000"


@pytest.fixture
def mpt_subscription(subscriptions_factory):
    return subscriptions_factory(auto_renew=False)[0]


@pytest.fixture
def webhook_subscription():
    def _subscription(subscription_id="SUB-1000-2000-3000", *, auto_renew=True):
        return {
            "id": subscription_id,
            "name": "Subscription for Awesome product",
            "revision": 1,
            "status": "Active",
            "autoRenew": auto_renew,
        }

    return _subscription


@pytest.fixture
def configuration_context_factory(order_factory):
    def _context(order_parameters=None, subscriptions=None):
        order = order_factory(
            order_type="Configuration",
            order_parameters=order_parameters,
            subscriptions=subscriptions,
        )
        return Context(
            order=order,
            market_segment="COM",
            authorization_id="AUT-1234-5678",
            adobe_customer_id="a-client-id",
        )

    return _context


def test_validate_auto_renewal_supported_rejects_unsupported_items(
    requests_mocker,
    mpt_client,
    mock_next_step,
    mock_get_unsupported_items,
    mpt_subscription,
    webhook_subscription,
    configuration_context_factory,
):
    requests_mocker.get(SUBSCRIPTION_URL, json=mpt_subscription)
    mock_get_unsupported_items.return_value = [
        "Photoshop Elements 2026",
        "Acrobat Pro 2024 for Teams",
    ]
    context = configuration_context_factory(subscriptions=[webhook_subscription()])
    step = ValidateAutoRenewalSupported()

    step(mpt_client, context, mock_next_step)  # act

    assert context.validation_succeeded is False
    assert context.order["error"] == ERR_AUTO_RENEWAL_NOT_SUPPORTED.to_dict(
        items="Photoshop Elements 2026, Acrobat Pro 2024 for Teams"
    )
    mock_next_step.assert_not_called()


def test_validate_auto_renewal_supported_reads_subscriptions_turned_on_from_mpt(
    requests_mocker,
    mpt_client,
    mock_next_step,
    mock_get_unsupported_items,
    mpt_subscription,
    webhook_subscription,
    configuration_context_factory,
):
    requests_mocker.get(SUBSCRIPTION_URL, json=mpt_subscription)
    turned_off = webhook_subscription("SUB-2000-3000-4000", auto_renew=False)
    context = configuration_context_factory(
        subscriptions=[webhook_subscription(), turned_off],
    )
    order = deepcopy(context.order)
    step = ValidateAutoRenewalSupported()

    step(mpt_client, context, mock_next_step)  # act

    assert [(call.request.method, call.request.url) for call in requests_mocker.calls] == [
        ("GET", SUBSCRIPTION_URL),
    ]
    expected_subscriptions = [{**mpt_subscription, "autoRenew": True}, turned_off]
    mock_get_unsupported_items.assert_called_once_with(
        {**order, "subscriptions": expected_subscriptions},
        "AUT-1234-5678",
        "a-client-id",
        "COM",
    )
    assert context.order == order


def test_validate_auto_renewal_supported_allows_supported_items(
    requests_mocker,
    mpt_client,
    mock_next_step,
    mock_get_unsupported_items,
    mpt_subscription,
    webhook_subscription,
    configuration_context_factory,
):
    requests_mocker.get(SUBSCRIPTION_URL, json=mpt_subscription)
    context = configuration_context_factory(subscriptions=[webhook_subscription()])
    step = ValidateAutoRenewalSupported()

    step(mpt_client, context, mock_next_step)  # act

    assert context.validation_succeeded is True
    assert context.order["error"] is None
    mock_next_step.assert_called_once_with(mpt_client, context)


def test_validate_auto_renewal_supported_skips_renewal_orders(
    requests_mocker,
    mpt_client,
    mock_next_step,
    mock_get_unsupported_items,
    order_parameters_factory,
    renewal_payload,
    configuration_context_factory,
):
    context = configuration_context_factory(
        order_parameters=order_parameters_factory(renewal_payload=renewal_payload),
    )
    step = ValidateAutoRenewalSupported()

    step(mpt_client, context, mock_next_step)  # act

    assert context.validation_succeeded is True
    assert not requests_mocker.calls
    mock_get_unsupported_items.assert_not_called()
    mock_next_step.assert_called_once_with(mpt_client, context)

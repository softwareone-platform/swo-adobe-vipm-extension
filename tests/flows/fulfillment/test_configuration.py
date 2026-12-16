from adobe_vipm.adobe.errors import AdobeError
from adobe_vipm.flows.constants import (
    ERR_ADOBE_SUBSCRIPTION_UPDATE_ERROR,
    ERR_AUTO_RENEWAL_NOT_SUPPORTED,
)
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.fulfillment.configuration import (
    RejectUnsupportedAutoRenewal,
    SubscriptionUpdateAutoRenewal,
    fulfill_configuration_order,
)
from adobe_vipm.flows.fulfillment.shared import (
    CompleteOrder,
    SetOrUpdateCotermDate,
    SetSubscriptionTemplate,
    SetupDueDate,
    StartOrderProcessing,
    SyncAgreement,
    ValidateRenewalWindow,
)
from adobe_vipm.flows.helpers import SetupContext


def test_subscription_update_auto_renewal_step(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
    adobe_subscription_factory,
):
    subscriptions = subscriptions_factory()
    order = order_factory(subscriptions=subscriptions)
    adobe_sub = adobe_subscription_factory(
        subscription_id=subscriptions[0]["externalIds"]["vendor"],
        renewal_quantity=10,
        autorenewal_enabled=False,
    )
    mock_adobe_client.get_subscription.return_value = adobe_sub
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order, adobe_customer_id="adobe-customer-id")
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    mock_adobe_client.get_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        subscriptions[0]["externalIds"]["vendor"],
    )
    mock_adobe_client.update_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        adobe_sub["subscriptionId"],
        auto_renewal=subscriptions[0]["autoRenew"],
        quantity=subscriptions[0]["lines"][0]["quantity"],
    )
    mocked_next_step.assert_called_once_with(mocked_client, context)


def test_subscription_update_auto_renewal_step_no_matching_subscription(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
):
    subscriptions = subscriptions_factory()
    order = order_factory(subscriptions=subscriptions)
    mock_adobe_client.get_subscription.return_value = None
    mocked_notify = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.notify_not_updated_subscriptions"
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed"
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(
        order=order, product_id="PRD-1111-1111", adobe_customer_id="adobe-customer-id"
    )
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    mock_adobe_client.get_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        subscriptions[0]["externalIds"]["vendor"],
    )
    mock_adobe_client.update_subscription.assert_not_called()
    error_message = f"No Adobe subscription for vendor {subscriptions[0]['externalIds']['vendor']}"
    mocked_notify.assert_called_once_with(
        order["id"],
        f"No Adobe subscription for vendor {subscriptions[0]['externalIds']['vendor']}",
        [],
        context.product_id,
    )
    mocked_switch_to_failed.assert_called_once_with(
        mocked_client,
        order,
        ERR_ADOBE_SUBSCRIPTION_UPDATE_ERROR.to_dict(error=error_message),
    )
    mocked_next_step.assert_not_called()


def test_subscription_update_auto_renewal_step_already_updated(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
    adobe_subscription_factory,
):
    subscriptions = subscriptions_factory()
    order = order_factory(subscriptions=subscriptions)
    adobe_sub = adobe_subscription_factory(
        subscription_id=subscriptions[0]["externalIds"]["vendor"],
        renewal_quantity=subscriptions[0]["lines"][0]["quantity"],
        autorenewal_enabled=subscriptions[0]["autoRenew"],
    )
    mock_adobe_client.get_subscription.return_value = adobe_sub
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order, adobe_customer_id="adobe-customer-id")
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    mock_adobe_client.get_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        subscriptions[0]["externalIds"]["vendor"],
    )
    mock_adobe_client.update_subscription.assert_not_called()
    mocked_next_step.assert_called_once_with(mocked_client, context)


def test_subscription_update_auto_renewal_step_error(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
    adobe_subscription_factory,
):
    subscriptions = subscriptions_factory()
    order = order_factory(subscriptions=subscriptions)
    adobe_sub = adobe_subscription_factory(
        subscription_id=subscriptions[0]["externalIds"]["vendor"],
        renewal_quantity=10,
        autorenewal_enabled=False,
    )
    error = AdobeError("Update error")
    mock_adobe_client.get_subscription.return_value = adobe_sub
    mock_adobe_client.update_subscription.side_effect = error
    mocked_notify = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.notify_not_updated_subscriptions"
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed"
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(
        order=order, product_id="PRD-1111-1111", adobe_customer_id="adobe-customer-id"
    )
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    mock_adobe_client.get_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        subscriptions[0]["externalIds"]["vendor"],
    )
    mock_adobe_client.update_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        adobe_sub["subscriptionId"],
        auto_renewal=subscriptions[0]["autoRenew"],
        quantity=subscriptions[0]["lines"][0]["quantity"],
    )
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args[0]
    assert call_args[0] == order["id"]
    assert call_args[3] == context.product_id
    assert mocked_switch_to_failed.call_count == 1
    call_args = mocked_switch_to_failed.call_args[0]
    assert call_args[0] == mocked_client
    assert call_args[1] == order
    mocked_next_step.assert_not_called()


def test_subscription_update_auto_renewal_step_all_failed(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
):
    subscriptions = subscriptions_factory()
    order = order_factory(subscriptions=subscriptions)
    mock_adobe_client.get_subscription.return_value = None
    mocked_notify = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.notify_not_updated_subscriptions"
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed"
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(
        order=order, product_id="PRD-1111-1111", adobe_customer_id="adobe-customer-id"
    )
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    mock_adobe_client.get_subscription.assert_called_once_with(
        order["authorization"]["id"],
        context.adobe_customer_id,
        subscriptions[0]["externalIds"]["vendor"],
    )
    mock_adobe_client.update_subscription.assert_not_called()
    error_message = f"No Adobe subscription for vendor {subscriptions[0]['externalIds']['vendor']}"
    mocked_notify.assert_called_once_with(
        order["id"],
        f"No Adobe subscription for vendor {subscriptions[0]['externalIds']['vendor']}",
        [],
        context.product_id,
    )
    mocked_switch_to_failed.assert_called_once_with(
        mocked_client,
        order,
        ERR_ADOBE_SUBSCRIPTION_UPDATE_ERROR.to_dict(error=error_message),
    )
    mocked_next_step.assert_not_called()


def test_subscription_update_auto_renewal_step_rollback_on_partial_failure(
    mocker,
    mock_adobe_client,
    order_factory,
    subscriptions_factory,
    adobe_subscription_factory,
):
    subscriptions1 = subscriptions_factory()
    subscriptions2 = subscriptions_factory()
    subscriptions1[0]["externalIds"]["vendor"] = "a-sub-id_1"
    subscriptions2[0]["externalIds"]["vendor"] = "a-sub-id_2"
    subscriptions = [subscriptions1[0], subscriptions2[0]]
    order = order_factory(subscriptions=subscriptions)
    adobe_sub_1 = adobe_subscription_factory(
        subscription_id="a-sub-id_1", renewal_quantity=10, autorenewal_enabled=False
    )
    adobe_sub_2 = adobe_subscription_factory(
        subscription_id="a-sub-id_2", renewal_quantity=5, autorenewal_enabled=False
    )
    mock_adobe_client.get_subscription.side_effect = [adobe_sub_1, adobe_sub_2]
    mock_adobe_client.update_subscription.side_effect = [
        None,
        AdobeError("Update error on second subscription"),
        None,
    ]
    mocked_notify = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.notify_not_updated_subscriptions"
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed"
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order, product_id="PRD-1111-1111")
    step = SubscriptionUpdateAutoRenewal()

    step(mocked_client, context, mocked_next_step)  # act

    assert mock_adobe_client.update_subscription.call_count == 3  # 2 updates + 1 rollback
    first_update_call = mock_adobe_client.update_subscription.call_args_list[0]
    assert first_update_call == mocker.call(
        order["authorization"]["id"],
        context.adobe_customer_id,
        adobe_sub_1["subscriptionId"],
        auto_renewal=subscriptions[0]["autoRenew"],
        quantity=subscriptions[0]["lines"][0]["quantity"],
    )
    second_update_call = mock_adobe_client.update_subscription.call_args_list[1]
    assert second_update_call == mocker.call(
        order["authorization"]["id"],
        context.adobe_customer_id,
        adobe_sub_2["subscriptionId"],
        auto_renewal=subscriptions[1]["autoRenew"],
        quantity=subscriptions[1]["lines"][0]["quantity"],
    )
    rollback_call = mock_adobe_client.update_subscription.call_args_list[2]
    assert rollback_call == mocker.call(
        order["authorization"]["id"],
        context.adobe_customer_id,
        adobe_sub_1["subscriptionId"],
        auto_renewal=not subscriptions[0]["autoRenew"],
        quantity=subscriptions[0]["lines"][0]["quantity"],
    )
    mocked_notify.assert_called_once()
    mocked_switch_to_failed.assert_called_once()
    mocked_next_step.assert_not_called()


def test_fulfill_configuration_order(mocker):
    mocked_pipeline_instance = mocker.MagicMock()
    mocked_pipeline_ctor = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.Pipeline",
        return_value=mocked_pipeline_instance,
    )
    mocked_context = mocker.MagicMock()
    mocked_context_ctor = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.Context",
        return_value=mocked_context,
    )
    mocked_client = mocker.MagicMock()
    mocked_order = mocker.MagicMock()

    fulfill_configuration_order(mocked_client, mocked_order)  # act

    expected_steps = [
        SetupContext,
        StartOrderProcessing,
        SetupDueDate,
        SetOrUpdateCotermDate,
        ValidateRenewalWindow,
        RejectUnsupportedAutoRenewal,
        SubscriptionUpdateAutoRenewal,
        CompleteOrder,
        SetSubscriptionTemplate,
        SyncAgreement,
    ]
    actual_steps = [type(step) for step in mocked_pipeline_ctor.mock_calls[0].args]
    assert actual_steps == expected_steps
    mocked_context_ctor.assert_called_once_with(order=mocked_order)
    mocked_pipeline_instance.run.assert_called_once_with(mocked_client, mocked_context)


def test_reject_unsupported_auto_renewal_fails_order(
    mocker, mock_mpt_client, mock_next_step, mock_adobe_client, order_factory
):
    mocked_get_unsupported_items = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.get_auto_renewal_unsupported_items",
        autospec=True,
        return_value=["Photoshop Elements 2026", "Acrobat Pro 2024 for Teams"],
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed", autospec=True
    )
    mocked_notify = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.notify_not_updated_subscriptions",
        autospec=True,
    )
    order = order_factory(order_type="Configuration")
    context = Context(
        order=order,
        market_segment="COM",
        authorization_id="AUT-1234-5678",
        adobe_customer_id="a-client-id",
    )
    step = RejectUnsupportedAutoRenewal()

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_get_unsupported_items.assert_called_once_with(
        order, "AUT-1234-5678", "a-client-id", "COM"
    )
    mocked_switch_to_failed.assert_called_once_with(
        mock_mpt_client,
        order,
        ERR_AUTO_RENEWAL_NOT_SUPPORTED.to_dict(
            items="Photoshop Elements 2026, Acrobat Pro 2024 for Teams"
        ),
    )
    mocked_notify.assert_not_called()
    mock_adobe_client.update_subscription.assert_not_called()
    mock_next_step.assert_not_called()


def test_reject_unsupported_auto_renewal_continues_for_supported_items(
    mocker, mock_mpt_client, mock_next_step, order_factory
):
    mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.get_auto_renewal_unsupported_items",
        autospec=True,
        return_value=[],
    )
    mocked_switch_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.configuration.switch_order_to_failed", autospec=True
    )
    context = Context(order=order_factory(order_type="Configuration"))
    step = RejectUnsupportedAutoRenewal()

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_switch_to_failed.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)

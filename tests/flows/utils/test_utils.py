import datetime as dt

import pytest
from freezegun import freeze_time

from adobe_vipm.adobe.constants import AdobeSubscriptionStatus
from adobe_vipm.flows.utils import (
    get_contact,
    get_customer_consumables_discount_level,
    get_customer_licenses_discount_level,
    get_offer_id_at_customer_level,
    get_transfer_item_sku_by_subscription,
    is_adobe_subscription_inactive,
    is_coterm_date_within_order_creation_window,
    is_same_product,
    is_transferring_item_expired,
    notify_agreement_unhandled_exception_in_teams,
    notify_discount_level_error,
    notify_missing_prices,
    notify_not_updated_subscriptions,
    notify_unhandled_exception_in_teams,
    reset_order_error,
    set_order_error,
    split_phone_number,
    strip_country_prefix_from_state,
)
from adobe_vipm.flows.utils.notification import notify_renewal_now_outstanding_steps


def test_notify_unhandled_exception_in_teams(mocker):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")

    notify_unhandled_exception_in_teams("validation", "ORD-0000", "exception-traceback")  # act

    mocked_send_exc.assert_called_once_with(
        "Order validation unhandled exception!",
        "An unhandled exception has been raised while performing validation "
        "of the order **ORD-0000**:\n\n"
        "```exception-traceback```",
    )


def test_notify_renewal_now_outstanding_steps(mocker):
    notify_renewal_now_outstanding_steps.cache_clear()
    mocked_send_error = mocker.patch("adobe_vipm.flows.utils.notification.send_error")

    notify_renewal_now_outstanding_steps(  # act
        "ORD-0000", "ADOBE-RENEWAL-001", "- **ReturnPreviousRenewalOrders**: return refused"
    )

    mocked_send_error.assert_called_once_with(
        "Renew-now order needs attention",
        "The renew-now order **ORD-0000** has committed its Adobe RENEWAL, which is "
        "already invoiced (Adobe orders: ADOBE-RENEWAL-001), but Adobe refused these "
        "steps. The order stays in Processing, retries them on every fulfillment cycle "
        "and completes once they succeed:\n\n"
        "- **ReturnPreviousRenewalOrders**: return refused",
    )


def test_notify_renewal_now_outstanding_steps_notifies_the_same_refusals_once(mocker):
    notify_renewal_now_outstanding_steps.cache_clear()
    mocked_send_error = mocker.patch("adobe_vipm.flows.utils.notification.send_error")
    notify_renewal_now_outstanding_steps("ORD-0001", "ADOBE-RENEWAL-001", "- refused")

    notify_renewal_now_outstanding_steps("ORD-0001", "ADOBE-RENEWAL-001", "- refused")  # act

    mocked_send_error.assert_called_once()


def test_notify_agreement_unhandled_exception_in_teams(mocker):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")

    notify_agreement_unhandled_exception_in_teams("AGR-0000", "exception-traceback")  # act

    mocked_send_exc.assert_called_once_with(
        "Agreement unhandled exception!",
        "An unhandled exception has been raised "
        "of the agreement **AGR-0000**:\n\n"
        "```exception-traceback```",
    )


def test_notify_missing_prices(mocker):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")

    notify_missing_prices("AGR-0000", ["65504578CA01A12"], "65504575CA01A12", "USD", None)  # act

    mocked_send_exc.assert_called_once_with(
        "Missing prices detected",
        "Missing prices detected in agreement **AGR-0000**\n\n"
        "The following SKUs don't have regular prices available:\n"
        "- Product ID: 65504575CA01A12\n"
        "- Currency: USD\n"
        "- SKUs:\n  - 65504578CA01A12\n",
    )


def test_notify_not_updated_subscriptions_no_updated_subs(mocker):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")

    notify_not_updated_subscriptions(
        order_id="ORD-1234",
        error_message="Some error occurred",
        updated_subscriptions=[],
        product_id="PROD-5678",
    )  # act

    expected_message = (
        "Some error occurred\n\n"
        "The order **ORD-1234**\n\n"
        "has failed changing the auto-renewal status\n\n "
        "- Product ID: PROD-5678\n\n"
    )
    mocked_send_exc.assert_called_once_with(
        "Error updating the subscriptions in configuration order: ORD-1234", expected_message
    )


def test_notify_not_updated_subscriptions_with_updated_subs(mocker):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")

    notify_not_updated_subscriptions(
        order_id="ORD-1234",
        error_message="Some error occurred",
        updated_subscriptions=[
            {"subscription_vendor_id": "SUB-1"},
            {"subscription_vendor_id": "SUB-2"},
        ],
        product_id="PROD-5678",
    )  # act

    expected_message = (
        "Some error occurred\n\n"
        "The order **ORD-1234**\n\n"
        "has failed changing the auto-renewal status\n\n "
        "- Product ID: PROD-5678\n\n"
        "The following subscriptions has been updated and rolled back:\n"
        "  - SUB-1\n"
        "  - SUB-2\n"
    )
    mocked_send_exc.assert_called_once_with(
        "Error updating the subscriptions in configuration order: ORD-1234", expected_message
    )


def test_reset_order_error(mock_order):
    order = reset_order_error(mock_order)
    assert order["error"] is None

    order = set_order_error(order, {"id": "ERR-1234", "message": "error_message"})  # act

    order = reset_order_error(order)
    assert order["error"] is None


@pytest.mark.parametrize(
    ("number", "country", "expected"),
    [
        (
            "+34687787105",
            "ES",
            {
                "prefix": "+34",
                "number": "687787105",
            },
        ),
        (
            "687787105",
            "ES",
            {
                "prefix": "+34",
                "number": "687787105",
            },
        ),
        (
            "+393356297020",
            "IT",
            {
                "prefix": "+39",
                "number": "3356297020",
            },
        ),
        (
            "3356297020",
            "IT",
            {
                "prefix": "+39",
                "number": "3356297020",
            },
        ),
        (
            "+390817434329",
            "IT",
            {
                "prefix": "+39",
                "number": "0817434329",
            },
        ),
        (
            "0817434329",
            "IT",
            {
                "prefix": "+39",
                "number": "0817434329",
            },
        ),
        (
            "+18004449890",
            "US",
            {
                "prefix": "+1",
                "number": "8004449890",
            },
        ),
        (
            "8004449890",
            "US",
            {
                "prefix": "+1",
                "number": "8004449890",
            },
        ),
    ],
)
def test_split_phone_number(number, country, expected):
    result = split_phone_number(number, country)

    assert result == expected


def test_split_phone_number_invalid_number():
    result = split_phone_number("9929292", "ZZ")

    assert result is None


def test_split_phone_number_no_number():
    result = split_phone_number("", "US")

    assert result is None


def test_get_contact_without_names_takes_empty_names():
    contact = {"firstName": None, "lastName": None, "email": "JOHN.SMITH@EXAMPLE.COM"}

    result = get_contact(contact, "DE")

    assert result == {
        "firstName": "",
        "lastName": "",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": None,
    }


# TODO: rewrite with parametrize
def test_is_transferring_item_expired(adobe_subscription_factory, adobe_items_factory):  # noqa: AAA01
    today = dt.datetime.now(tz=dt.UTC).date()
    assert (
        is_transferring_item_expired(
            adobe_subscription_factory(
                status=AdobeSubscriptionStatus.ACTIVE.value, renewal_date=today.isoformat()
            )
        )
        is False
    )
    assert (
        is_transferring_item_expired(
            adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
        )
        is True
    )

    assert (
        is_transferring_item_expired(adobe_items_factory(renewal_date=today.isoformat())[0])
        is False
    )
    assert (
        is_transferring_item_expired(
            adobe_items_factory(renewal_date=(today + dt.timedelta(days=5)).isoformat())[0]
        )
        is False
    )

    assert (
        is_transferring_item_expired(
            adobe_items_factory(renewal_date=(today - dt.timedelta(days=5)).isoformat())[0]
        )
        is True
    )


def test_get_transfer_item_sku_by_subscription(
    adobe_transfer_factory,
    adobe_items_factory,
):
    items = adobe_items_factory(subscription_id="my-awesome-sub")
    transfer = adobe_transfer_factory(items=items)

    result = get_transfer_item_sku_by_subscription(transfer, "my-awesome-sub")

    assert result == items[0]["offerId"]


def test_get_customer_licenses_discount_level(adobe_customer_factory):
    result = get_customer_licenses_discount_level(
        adobe_customer_factory(licenses_discount_level="05")
    )

    assert result == "05"


def test_get_customer_consumables_discount_level(adobe_customer_factory):
    result = get_customer_consumables_discount_level(
        adobe_customer_factory(consumables_discount_level="T2")
    )

    assert result == "T2"


@freeze_time("2024-05-06")
def test_is_coterm_date_within_order_creation_window_before_window(
    order_factory, fulfillment_parameters_factory
):
    order = order_factory(
        fulfillment_parameters=fulfillment_parameters_factory(coterm_date="2024-04-06")
    )

    result = is_coterm_date_within_order_creation_window(order)

    assert result is False


@freeze_time("2024-05-06")
def test_is_coterm_date_within_order_creation_window_during_window(
    order_factory, fulfillment_parameters_factory
):
    order = order_factory(
        fulfillment_parameters=fulfillment_parameters_factory(coterm_date="2024-05-05")
    )

    result = is_coterm_date_within_order_creation_window(order)

    assert result is True


@freeze_time("2024-05-06")
def test_is_coterm_date_within_order_creation_window_after_window(
    order_factory, fulfillment_parameters_factory
):
    order = order_factory(
        fulfillment_parameters=fulfillment_parameters_factory(coterm_date="2024-06-06")
    )

    result = is_coterm_date_within_order_creation_window(order)

    assert result is False


def test_notify_discount_level_error(mocker, adobe_customer_factory):
    mocked_send_exc = mocker.patch("adobe_vipm.flows.utils.notification.send_exception")
    customer = adobe_customer_factory()
    sku = "65322572CAT1A10"

    notify_discount_level_error(
        sku,
        customer,
    )  # act

    mocked_send_exc.assert_called_once_with(
        "Error getting discount level",
        f"An error occurred while getting the discount level for SKU **{sku}**.\n\n"
        f"Customer: {customer.get('customerId')}\n\n"
        f"discounts: {customer.get('discounts')}\n\n"
        "defaulting to a default level.",
    )


@pytest.mark.parametrize(
    ("offer_id", "other_offer_id", "expected"),
    [
        ("65322651CA01A12", "65322651CA14A12", True),
        ("65322651CA01A12", "65304578CA01A12", False),
        (None, "65322651CA14A12", False),
        ("65322651CA01A12", None, False),
    ],
)
def test_is_same_product(offer_id, other_offer_id, expected):
    result = is_same_product(offer_id, other_offer_id)

    assert result is expected


@pytest.mark.parametrize(
    ("offer_id", "expected"),
    [
        ("65322651CA01A12", "65322651CA14A12"),
        ("65322651CAT1A12", "65322651CAT3A12"),
    ],
)
def test_get_offer_id_at_customer_level(adobe_customer_factory, offer_id, expected):
    customer = adobe_customer_factory(licenses_discount_level="14", consumables_discount_level="T3")

    result = get_offer_id_at_customer_level(offer_id, customer)

    assert result == expected


def test_get_offer_id_at_customer_level_unknown_level(adobe_customer_factory):
    customer = adobe_customer_factory(licenses_discount_level="14", consumables_discount_level=None)

    result = get_offer_id_at_customer_level("65322651CAT1A12", customer)

    assert result is None


@pytest.mark.parametrize(
    ("offer_id", "customer"),
    [
        ("65322651CA01A12", None),
        ("6532265", {"discounts": [{"offerType": "LICENSE", "level": "14"}]}),
        ("65322651CA01A12", {"customerId": "a-client-id"}),
        ("65322651CA01A12", {"customerId": "a-client-id", "discounts": []}),
    ],
)
def test_get_offer_id_at_customer_level_without_customer_discounts_or_level_position(
    offer_id, customer
):
    result = get_offer_id_at_customer_level(offer_id, customer)

    assert result is None


@pytest.mark.parametrize(
    ("state", "country", "expected"),
    [
        ("US-NC", "US", "NC"),
        ("us-nc", "US", "NC"),
        ("US-nc", "us", "NC"),
        ("NC", "US", "NC"),
        ("North Carolina", "US", "North Carolina"),
        ("CA-ON", "US", "CA-ON"),
        ("", "US", ""),
        (None, "US", None),
    ],
)
def test_strip_country_prefix_from_state(state, country, expected):
    result = strip_country_prefix_from_state(state, country)

    assert result == expected


@pytest.mark.parametrize(
    ("subscription_id", "expected"),
    [
        ("active-sub-id", False),
        ("inactive-sub-id", True),
        ("pending-sub-id", False),
        ("scheduled-sub-id", False),
        ("unlisted-sub-id", False),
        (None, False),
    ],
)
def test_is_adobe_subscription_inactive(adobe_subscription_factory, subscription_id, expected):
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                subscription_id="inactive-sub-id",
                status=AdobeSubscriptionStatus.INACTIVE.value,
            ),
            adobe_subscription_factory(subscription_id="active-sub-id"),
            adobe_subscription_factory(
                subscription_id="pending-sub-id",
                status=AdobeSubscriptionStatus.PENDING.value,
            ),
            adobe_subscription_factory(
                subscription_id="scheduled-sub-id",
                status=AdobeSubscriptionStatus.SCHEDULED.value,
            ),
        ]
    }

    result = is_adobe_subscription_inactive(subscriptions, subscription_id)

    assert result is expected

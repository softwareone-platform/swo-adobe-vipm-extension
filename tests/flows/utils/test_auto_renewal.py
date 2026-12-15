import pytest

from adobe_vipm.adobe.errors import AdobeProductNotFoundError
from adobe_vipm.airtable.models import AirTableBaseInfo, get_sku_adobe_mapping_model
from adobe_vipm.flows.utils.auto_renewal import get_auto_renewal_unsupported_items


@pytest.fixture
def sku_mapping_by_vendor_id():
    adobe_product_mapping_model = get_sku_adobe_mapping_model(
        AirTableBaseInfo(api_key="api-key", base_id="base-id")
    )
    return {
        "30012480CC": adobe_product_mapping_model(
            vendor_external_id="30012480CC", auto_renew_supported=False
        ),
        "30006352CC": adobe_product_mapping_model(
            vendor_external_id="30006352CC", auto_renew_supported=False
        ),
        "65304578CA": adobe_product_mapping_model(
            vendor_external_id="65304578CA", auto_renew_supported=True
        ),
    }


@pytest.fixture
def mock_get_adobe_product(mocker, sku_mapping_by_vendor_id):
    return mocker.patch(
        "adobe_vipm.flows.utils.auto_renewal.get_adobe_product_by_marketplace_sku",
        autospec=True,
        side_effect=lambda vendor_id, market_segment: sku_mapping_by_vendor_id[vendor_id],
    )


@pytest.fixture
def configuration_subscription_factory(subscriptions_factory, lines_factory):
    def _subscription(vendor_id, name, *, auto_renew):
        return subscriptions_factory(
            adobe_subscription_id=f"adobe-{vendor_id}",
            auto_renew=auto_renew,
            lines=lines_factory(external_vendor_id=vendor_id, name=name),
        )[0]

    return _subscription


@pytest.fixture
def configuration_order_factory(order_factory):
    def _order(subscriptions):
        return order_factory(order_type="Configuration", subscriptions=subscriptions)

    return _order


def test_get_auto_renewal_unsupported_items_returns_unsupported_items(
    mocker,
    mock_adobe_client,
    mock_get_adobe_product,
    adobe_subscription_factory,
    configuration_order_factory,
    configuration_subscription_factory,
):
    mock_adobe_client.get_subscription.return_value = adobe_subscription_factory(
        autorenewal_enabled=False
    )
    order = configuration_order_factory([
        configuration_subscription_factory(
            "30012480CC", "Photoshop Elements 2026", auto_renew=True
        ),
        configuration_subscription_factory(
            "30006352CC", "Acrobat Pro 2024 for Teams", auto_renew=True
        ),
        configuration_subscription_factory("65304578CA", "Acrobat Pro", auto_renew=True),
    ])

    result = get_auto_renewal_unsupported_items(order, "AUT-1234-5678", "a-client-id", "COM")

    assert result == ["Photoshop Elements 2026", "Acrobat Pro 2024 for Teams"]
    assert mock_adobe_client.get_subscription.mock_calls == [
        mocker.call("AUT-1234-5678", "a-client-id", "adobe-30012480CC"),
        mocker.call("AUT-1234-5678", "a-client-id", "adobe-30006352CC"),
        mocker.call("AUT-1234-5678", "a-client-id", "adobe-65304578CA"),
    ]


def test_get_auto_renewal_unsupported_items_allows_supported_item(
    mock_adobe_client,
    mock_get_adobe_product,
    adobe_subscription_factory,
    configuration_order_factory,
    configuration_subscription_factory,
):
    mock_adobe_client.get_subscription.return_value = adobe_subscription_factory(
        autorenewal_enabled=False
    )
    order = configuration_order_factory([
        configuration_subscription_factory("65304578CA", "Acrobat Pro", auto_renew=True),
    ])

    result = get_auto_renewal_unsupported_items(order, "AUT-1234-5678", "a-client-id", "COM")

    assert result == []
    mock_get_adobe_product.assert_called_once_with("65304578CA", "COM")


def test_get_auto_renewal_unsupported_items_skips_unchanged_enabled_item(
    mock_adobe_client,
    mock_get_adobe_product,
    adobe_subscription_factory,
    configuration_order_factory,
    configuration_subscription_factory,
):
    mock_adobe_client.get_subscription.return_value = adobe_subscription_factory(
        autorenewal_enabled=True
    )
    mock_get_adobe_product.side_effect = AdobeProductNotFoundError("Not Found")
    order = configuration_order_factory([
        configuration_subscription_factory("99999999CA", "Unmapped item", auto_renew=True),
        configuration_subscription_factory("65304578CA", "Acrobat Pro", auto_renew=False),
    ])

    result = get_auto_renewal_unsupported_items(order, "AUT-1234-5678", "a-client-id", "COM")

    assert result == []
    mock_adobe_client.get_subscription.assert_called_once_with(
        "AUT-1234-5678", "a-client-id", "adobe-99999999CA"
    )
    mock_get_adobe_product.assert_not_called()


def test_get_auto_renewal_unsupported_items_skips_turning_auto_renewal_off(
    mock_adobe_client,
    mock_get_adobe_product,
    configuration_order_factory,
    configuration_subscription_factory,
):
    order = configuration_order_factory([
        configuration_subscription_factory(
            "30012480CC", "Photoshop Elements 2026", auto_renew=False
        ),
    ])

    result = get_auto_renewal_unsupported_items(order, "AUT-1234-5678", "a-client-id", "COM")

    assert result == []
    mock_get_adobe_product.assert_not_called()
    mock_adobe_client.get_subscription.assert_not_called()


def test_get_auto_renewal_unsupported_items_fails_closed_on_unmapped_sku(
    mock_adobe_client,
    mock_get_adobe_product,
    adobe_subscription_factory,
    configuration_order_factory,
    configuration_subscription_factory,
):
    mock_adobe_client.get_subscription.return_value = adobe_subscription_factory(
        autorenewal_enabled=False
    )
    mock_get_adobe_product.side_effect = AdobeProductNotFoundError("Not Found")
    order = configuration_order_factory([
        configuration_subscription_factory("99999999CA", "Unmapped item", auto_renew=True),
    ])

    with pytest.raises(AdobeProductNotFoundError):
        get_auto_renewal_unsupported_items(order, "AUT-1234-5678", "a-client-id", "COM")

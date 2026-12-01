import datetime as dt
import json
import pathlib

import pytest

from adobe_vipm.adobe.constants import AdobeSubscriptionStatus, ThreeYearCommitmentStatus
from adobe_vipm.adobe.errors import AdobeAPIError
from adobe_vipm.airtable.models import (
    STATUS_GC_ERROR,
    AirTableBaseInfo,
    get_gc_agreement_deployment_model,
    get_sku_price,
)
from adobe_vipm.flows.constants import TEMPLATE_ASSET_DEFAULT, ItemTermsModel, Param
from adobe_vipm.flows.errors import AirTableAPIError, MPTAPIError
from adobe_vipm.flows.global_customer import (
    check_gc_agreement_deployments,
    create_gc_agreement_asset,
    get_price_list_id,
    get_region_from_country,
)

MAPPING_PATH = pathlib.Path("adobe_vipm/region_country_mapping.json")


@pytest.fixture
def gc_agreement_deployment(mocker):
    gc_agreement_deployment = mocker.MagicMock()
    gc_agreement_deployment.deployment_id = "deployment_id"
    gc_agreement_deployment.agreement_id = "AGR-1234-1234-1234"
    gc_agreement_deployment.main_agreement_id = "AGR-1234-1234-1234-main"
    gc_agreement_deployment.account_id = "ACC-123-123-123"
    gc_agreement_deployment.seller_id = "SEL-321-321"
    gc_agreement_deployment.product_id = "PRD-123-123-123"
    gc_agreement_deployment.membership_id = "membership-id"
    gc_agreement_deployment.transfer_id = "transfer-id"
    gc_agreement_deployment.status = "New"
    gc_agreement_deployment.customer_id = "P0112233"
    gc_agreement_deployment.deployment_currency = "USD"
    gc_agreement_deployment.deployment_country = "US"
    gc_agreement_deployment.licensee_id = "LC-321-321-321"
    gc_agreement_deployment.authorization_id = "AUT-1234-1234-1234"
    gc_agreement_deployment.price_list_id = "PRC-123-123-123"
    gc_agreement_deployment.listing_id = "LST-123-123-321"
    gc_agreement_deployment.error_description = ""
    gc_agreement_deployment.created_at = "2025-01-01"
    gc_agreement_deployment.updated_at = "2025-01-01"
    gc_agreement_deployment.created_by = "Stu"
    gc_agreement_deployment.updated_by = "Stu"

    return gc_agreement_deployment


@pytest.fixture
def gc_agreement_deployment_factory(mocker):
    deployment_model = get_gc_agreement_deployment_model(
        AirTableBaseInfo(api_key="api-key", base_id="base-id")
    )

    def factory(**fields):
        return mocker.create_autospec(deployment_model, instance=True, **fields)

    return factory


@pytest.fixture
def active_3yc_commitment():
    today = dt.datetime.now(tz=dt.UTC).date()

    return {
        "start": today - dt.timedelta(days=-1),
        "end": today + dt.timedelta(days=365 * 3),
    }


@pytest.fixture
def expired_3yc_commitment():
    today = dt.datetime.now(tz=dt.UTC).date()

    return {
        "start": today - dt.timedelta(days=365 * 3),
        "end": today - dt.timedelta(days=1),
    }


@pytest.fixture
def empty_3y_commitment():
    return None


def test_check_gc_agreement_deployments_no_licensee(
    mocker, mock_adobe_client, settings, gc_agreement_deployment
):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"PRD-1111-1111": "base_id"},
        "PRODUCT_SEGMENT": {"PRD-1111-1111": "COM", "PRD-2222-2222": "GOV"},
    }
    settings.MPT_PRODUCTS_IDS = ["PRD-1111-1111", "PRD-2222-2222"]
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.licensee_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()


def test_check_gc_agreement_deployments_unexpected_error(
    mocker, mock_adobe_client, settings, airtable_error_factory
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    error = AirTableAPIError(400, airtable_error_factory("Bad Request", "BAD_REQUEST"))
    mocked_gc_agreement_deployments_model.all.side_effect = error

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()


def test_check_gc_agreement_deployments_no_authorization_id(
    mocker,
    mock_adobe_client,
    settings,
    gc_agreement_deployment,
):
    settings.MPT_API_TOKEN_OPERATIONS = "operations_api_key"
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_authorizations_by_currency_and_seller_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_authorizations_by_currency_and_seller_id",
        return_value=[],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.authorization_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_authorizations_by_currency_and_seller_id.assert_called_once()


def test_check_gc_agreement_deployments_get_authorization_error(
    mocker, mock_adobe_client, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_get_authorizations_by_currency_and_seller_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_authorizations_by_currency_and_seller_id",
        side_effect=error,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.authorization_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_authorizations_by_currency_and_seller_id.assert_called_once()


def test_check_gc_agreement_deployments_get_authorization_more_than_one(
    mocker, mock_adobe_client, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_authorizations_by_currency_and_seller_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_authorizations_by_currency_and_seller_id",
        return_value=[mocker.MagicMock(), mocker.MagicMock()],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.authorization_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_authorizations_by_currency_and_seller_id.assert_called_once()
    gc_agreement_deployment.save.assert_called_once()


def test_check_gc_agreement_deployments_get_price_list_error(
    mocker, mock_adobe_client, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_get_gc_price_lists_by_currency = mocker.patch(
        "adobe_vipm.flows.mpt.get_gc_price_lists_by_currency",
        side_effect=error,
    )
    mocked_get_authorizations_by_currency_and_seller_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_authorizations_by_currency_and_seller_id",
        return_value=[mocker.MagicMock()],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.authorization_id = None
    gc_agreement_deployment.price_list_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_authorizations_by_currency_and_seller_id.assert_called_once()
    mocked_get_gc_price_lists_by_currency.assert_called_once()


def test_check_gc_agreement_deployments_no_price_list(
    mocker, mock_adobe_client, settings, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_gc_price_lists_by_currency = mocker.patch(
        "adobe_vipm.flows.mpt.get_gc_price_lists_by_currency",
        return_value=[],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.price_list_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_gc_price_lists_by_currency.assert_called_once()


def test_check_gc_agreement_deployments_get_price_more_than_one(
    mocker, mock_adobe_client, settings, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    price_lists = [
        {"id": "PRC-111-111-111", "externalIds": {"vendor": "prc-adobe-com-t1-na-usd-01"}},
        {"id": "PRC-222-222-222", "externalIds": {"vendor": "prc-adobe-com-t1-na-usd-02"}},
    ]
    mocked_get_gc_price_lists_by_currency = mocker.patch(
        "adobe_vipm.flows.mpt.get_gc_price_lists_by_currency",
        return_value=price_lists,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.price_list_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_gc_price_lists_by_currency.assert_called_once()
    assert gc_agreement_deployment.status == STATUS_GC_ERROR
    assert "PRC-111-111-111" in gc_agreement_deployment.error_description
    assert "PRC-222-222-222" in gc_agreement_deployment.error_description
    gc_agreement_deployment.save.assert_called()


def test_check_gc_agreement_deployments_get_listing_error(
    mocker, mock_adobe_client, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    price_list = {
        "id": "PRC-123-123-123",
        "externalIds": {"vendor": "prc-adobe-com-t1-na-usd-01"},
    }
    mocked_get_gc_price_lists_by_currency = mocker.patch(
        "adobe_vipm.flows.mpt.get_gc_price_lists_by_currency",
        return_value=[price_list],
    )
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        side_effect=error,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.price_list_id = None
    gc_agreement_deployment.listing_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_gc_price_lists_by_currency.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()


def test_check_gc_agreement_deployments_create_listing(
    mocker,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_subscription_factory,
    agreement_factory,
    created_agreement_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    listing,
    licensee,
    template,
):
    agreement = agreement_factory()
    expected_created_agreement_arg = created_agreement_factory(
        deployments="", is_profile_address_exists=True
    )
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[],
    )
    mocked_create_listing = mocker.patch(
        "adobe_vipm.flows.global_customer.create_listing", return_value=listing
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_get_product_template_or_default = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_template_or_default", return_value=template
    )
    mocked_create_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement", return_value=agreement
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=agreement
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    adobe_customer = adobe_customer_factory(company_profile_address_exists=True)
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription_factory()]}
    gc_agreement_deployment.listing_id = None
    gc_agreement_deployment.agreement_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()
    mocked_create_listing.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_get_product_template_or_default.assert_called_once()
    assert mocked_create_agreement.call_args_list[0].args[1] == expected_created_agreement_arg
    mocked_get_agreement.assert_called_once()
    mocked_update_agreement.assert_called_once()


def test_check_gc_agreement_deployments_create_listing_uses_deployment_own_address(
    mocker,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_deployment_factory,
    adobe_subscription_factory,
    agreement_factory,
    created_agreement_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    listing,
    licensee,
    template,
):
    """The deployment's own address must be used, not the main customer's address."""
    agreement = agreement_factory()
    deployment = adobe_deployment_factory(deployment_id="deployment_id", country="DE")
    expected_created_agreement_arg = created_agreement_factory(
        deployments="deployment_id - DE", is_profile_address_exists=True
    )
    for param in expected_created_agreement_arg["parameters"]["ordering"]:
        if param["externalId"] == "address":
            param["value"] = {
                "country": "DE",
                "state": "SN",
                "city": "Berlin",
                "addressLine1": "Marienallee 12",
                "addressLine2": "",
                "postCode": "01067",
            }
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[],
    )
    mocker.patch("adobe_vipm.flows.global_customer.create_listing", return_value=listing)
    mocker.patch("adobe_vipm.flows.global_customer.get_licensee", return_value=licensee)
    mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_template_or_default", return_value=template
    )
    mocked_create_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement", return_value=agreement
    )
    mocker.patch("adobe_vipm.flows.global_customer.update_agreement", return_value=agreement)
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    adobe_customer = adobe_customer_factory(company_profile_address_exists=True, country="US")
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = [deployment]
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription_factory()]}
    gc_agreement_deployment.listing_id = None
    gc_agreement_deployment.agreement_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )

    check_gc_agreement_deployments()  # act

    assert mocked_create_agreement.call_args_list[0].args[1] == expected_created_agreement_arg


def test_check_gc_agreement_deployments_create_listing_with_no_address(
    mocker,
    mock_adobe_client,
    settings,
    adobe_customer_factory,
    adobe_subscription_factory,
    agreement_factory,
    mock_adobe_customer_deployments_external_ids,
    mock_adobe_customer_deployments_items,
    created_agreement_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    listing,
    licensee,
    template,
):
    agreement = agreement_factory()
    expected_created_agreement_arg = created_agreement_factory(
        deployments=mock_adobe_customer_deployments_external_ids, is_profile_address_exists=False
    )
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[],
    )
    mocked_create_listing = mocker.patch(
        "adobe_vipm.flows.global_customer.create_listing", return_value=listing
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_get_product_template_or_default = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_template_or_default", return_value=template
    )
    mocked_create_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement", return_value=agreement
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=agreement
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    adobe_customer = adobe_customer_factory(company_profile_address_exists=False)
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = (
        mock_adobe_customer_deployments_items
    )
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription_factory()]}
    gc_agreement_deployment.listing_id = None
    gc_agreement_deployment.agreement_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement",
        return_value=provisioning_agreement,
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()
    mocked_create_listing.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_get_product_template_or_default.assert_called_once()
    assert mocked_create_agreement.call_args_list[0].args[1] == expected_created_agreement_arg
    mocked_get_agreement.assert_called_once()
    mocked_update_agreement.assert_called_once()


def test_check_gc_agreement_deployments_get_listing_more_than_one(
    mocker, mock_adobe_client, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[mocker.MagicMock(), mocker.MagicMock()],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployment.listing_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()


def test_check_gc_agreement_deployments_create_listing_error(
    mocker, mock_adobe_client, settings, mpt_error_factory, gc_agreement_deployment
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_create_listing = mocker.patch(
        "adobe_vipm.flows.global_customer.create_listing", side_effect=error
    )
    gc_agreement_deployment.listing_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()
    mocked_create_listing.assert_called_once()


def test_check_gc_agreement_deployments_create_agreement_error(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    template,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[mocker.MagicMock()],
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_get_product_template_or_default = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_template_or_default", return_value=template
    )
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_create_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement", side_effect=error
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription_factory()]}
    gc_agreement_deployment.listing_id = None
    gc_agreement_deployment.agreement_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement",
        return_value=provisioning_agreement,
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_get_product_template_or_default.assert_called_once()
    mocked_create_agreement.assert_called_once()
    mocked_get_agreement.assert_called_once()


def test_check_gc_agreement_deployments_get_adobe_subscriptions_error(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    adobe_api_error_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    listing,
    template,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_listings_by_price_list_and_seller_and_authorization = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listings_by_price_list_and_seller_and_authorization",
        return_value=[],
    )
    mocked_create_listing = mocker.patch(
        "adobe_vipm.flows.global_customer.create_listing", return_value=listing
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_get_product_template_or_default = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_template_or_default", return_value=template
    )
    mocked_create_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement", return_value=mocker.MagicMock()
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.side_effect = AdobeAPIError(
        400, adobe_api_error_factory("1000", "Error updating autorenewal quantity")
    )
    gc_agreement_deployment.listing_id = None
    gc_agreement_deployment.agreement_id = None
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_listings_by_price_list_and_seller_and_authorization.assert_called_once()
    mocked_create_listing.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_get_product_template_or_default.assert_called_once()
    mocked_create_agreement.assert_called_once()
    mocked_get_agreement.assert_called_once()
    mocked_update_agreement.assert_called_once()


def test_check_gc_agreement_deployments_create_asset(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    listing,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=listing
    )
    mocked_get_asset_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_asset_by_external_id",
        return_value=None,
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id",
        return_value=[],
    )
    mocked_get_asset_template_by_name = mocker.patch(
        "adobe_vipm.flows.global_customer.get_asset_template_by_name", return_value=None
    )
    mocked_create_asset = mocker.patch("adobe_vipm.flows.global_customer.create_asset")
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription"
    )
    mocked_get_sku_price = mocker.patch(
        "adobe_vipm.flows.global_customer.get_sku_price", return_value={"65304578CA01A12": 100.0}
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory(
        term_period=ItemTermsModel.ONE_TIME.value, term_model=ItemTermsModel.ONE_TIME.value
    )
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus", return_value=product_items
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(deployment_id="deployment_id"),
            adobe_subscription_factory(deployment_id=""),
            adobe_subscription_factory(
                deployment_id="deployment_id", status=AdobeSubscriptionStatus.INACTIVE.value
            ),
        ]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_asset_by_external_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_not_called()
    mocked_get_asset_template_by_name.assert_called_once()
    mocked_create_asset.assert_called_once()
    mocked_create_agreement_subscription.assert_not_called()
    mocked_get_agreement.assert_called_once()
    mocked_get_sku_price.assert_called_once()


def test_check_gc_agreement_deployments_agreement_asset_exists(
    mocker,
    mock_adobe_client,
    settings,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    listing,
    assets_factory,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=listing
    )
    asset = assets_factory()[0]
    mocked_get_asset_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_asset_by_external_id",
        return_value=asset,
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id"
    )
    mocked_create_asset = mocker.patch("adobe_vipm.flows.global_customer.create_asset")
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription"
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory(
        term_period=ItemTermsModel.ONE_TIME.value, term_model=ItemTermsModel.ONE_TIME.value
    )
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus", return_value=product_items
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(deployment_id="deployment_id"),
            adobe_subscription_factory(deployment_id=""),
            adobe_subscription_factory(
                deployment_id="deployment_id", status=AdobeSubscriptionStatus.INACTIVE.value
            ),
        ]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_asset_by_external_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_not_called()
    mocked_create_asset.assert_not_called()
    mocked_create_agreement_subscription.assert_not_called()
    mocked_get_agreement.assert_called_once()


def test_check_gc_agreement_deployments_create_agreement_subscription(
    mocker,
    mock_adobe_client,
    settings,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    listing,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=listing
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id",
        return_value=[],
    )
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription",
        return_value=mocker.MagicMock(),
    )
    mocked_get_sku_price = mocker.patch(
        "adobe_vipm.flows.global_customer.get_sku_price",
        return_value={"65304578CA01A12": 100.0},
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory()
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus",
        return_value=product_items,
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(deployment_id="deployment_id"),
            adobe_subscription_factory(deployment_id=""),
            adobe_subscription_factory(
                deployment_id="deployment_id", status=AdobeSubscriptionStatus.INACTIVE.value
            ),
        ]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement",
        return_value=provisioning_agreement,
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_called_once()
    mocked_create_agreement_subscription.assert_called_once()
    mocked_get_agreement.assert_called_once()
    mocked_get_sku_price.assert_called_once()


def test_check_gc_agreement_deployments_create_agreement_subscription_already_created(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
    licensee,
    listing,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=licensee
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=listing
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id",
        return_value=mocker.MagicMock(),
    )
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription",
        return_value=mocker.MagicMock(),
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory()
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus",
        return_value=product_items,
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [adobe_subscription_factory(deployment_id="deployment_id")]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement",
        return_value=provisioning_agreement,
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_called_once()
    mocked_create_agreement_subscription.assert_not_called()
    mocked_get_agreement.assert_called_once()


def test_check_gc_agreement_deployments_create_agreement_subscription_error(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=mocker.MagicMock()
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=mocker.MagicMock()
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id",
        return_value=[],
    )
    error_data = mpt_error_factory(
        400,
        "Bad Request",
        "One or more validation errors occurred.",
        trace_id="trace-id",
        errors={"id": ["The value of 'id' does not match expected format."]},
    )
    error = MPTAPIError(400, error_data)
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription",
        side_effect=error,
    )
    mocked_get_sku_price = mocker.patch(
        "adobe_vipm.flows.global_customer.get_sku_price",
        return_value={"65304578CA01A12": 100.0},
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory()
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus",
        return_value=product_items,
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [adobe_subscription_factory(deployment_id="deployment_id")]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement", return_value=provisioning_agreement
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_called_once()
    mocked_create_agreement_subscription.assert_called_once()
    mocked_get_agreement.assert_called_once()
    mocked_get_sku_price.assert_called_once()


def test_check_gc_agreement_deployments_create_agreement_subscription_enable_auto_renew(
    mocker,
    mock_adobe_client,
    mpt_error_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    provisioning_agreement,
    gc_agreement_deployment,
):
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.global_customer.get_licensee", return_value=mocker.MagicMock()
    )
    mocked_update_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.update_agreement", return_value=mocker.MagicMock()
    )
    mocked_get_listing_by_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_listing_by_id", return_value=mocker.MagicMock()
    )
    mocked_get_subscription_by_external_id = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement_subscription_by_external_id",
        return_value=[],
    )
    mocked_create_agreement_subscription = mocker.patch(
        "adobe_vipm.flows.global_customer.create_agreement_subscription",
        return_value=mocker.MagicMock(),
    )
    mocked_get_sku_price = mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[
            {"65304578CA01A12": 1234.55, "77777777CA01A12": 100},
        ],
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    product_items = items_factory()
    mocked_get_product_items_by_skus = mocker.patch(
        "adobe_vipm.flows.global_customer.get_product_items_by_skus",
        return_value=product_items,
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_customer_deployments_active_status.return_value = mocker.MagicMock()
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(deployment_id="deployment_id", autorenewal_enabled=False)
        ]
    }
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployment]
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.global_customer.get_agreement",
        return_value=provisioning_agreement,
    )

    check_gc_agreement_deployments()  # act

    mocked_gc_agreement_deployments_model.all.assert_called_once()
    mocked_get_licensee.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    mock_adobe_client.update_subscription.assert_called_once()
    mocked_update_agreement.assert_called_once()
    mocked_get_product_items_by_skus.assert_called()
    mocked_get_listing_by_id.assert_called_once()
    mocked_get_subscription_by_external_id.assert_called_once()
    mocked_create_agreement_subscription.assert_called_once()
    mocked_get_agreement.assert_called_once()
    mocked_get_sku_price.assert_called_once()


@pytest.mark.parametrize(
    (
        "is_consumable",
        "discount_level",
        "commitment_status",
        "commitment_dates_fixture",
        "expected_sku",
        "expected_price",
        "expected_price_function",
    ),
    [
        (True, "B", None, "empty_3y_commitment", "65304578CABA12", 100.0, "get_prices_for_skus"),
        (False, "A", None, "empty_3y_commitment", "65304578CAAA12", 100.0, "get_prices_for_skus"),
        (
            False,
            "A",
            ThreeYearCommitmentStatus.ACTIVE.value,
            "active_3yc_commitment",
            "65304578CAAA12",
            100.0,
            "get_prices_for_3yc_skus",
        ),
        (
            False,
            "A",
            ThreeYearCommitmentStatus.EXPIRED.value,
            "expired_3yc_commitment",
            "65304578CAAA12",
            100.0,
            "get_prices_for_skus",
        ),
    ],
)
def test_get_sku_price(
    request,
    mocker,
    adobe_customer_factory,
    is_consumable,
    discount_level,
    commitment_status,
    commitment_dates_fixture,
    expected_sku,
    expected_price,
    expected_price_function,
):
    product_id = "test_product_id"
    deployment_currency = "USD"
    adobe_customer = adobe_customer_factory()
    offer_ids = [expected_sku]
    commitment_dates = request.getfixturevalue(commitment_dates_fixture)
    mocker.patch("adobe_vipm.flows.utils.is_consumables_sku", return_value=is_consumable)
    if is_consumable:
        mocker.patch(
            "adobe_vipm.flows.utils.get_customer_consumables_discount_level",
            return_value=discount_level,
        )
    else:
        mocker.patch(
            "adobe_vipm.flows.utils.get_customer_licenses_discount_level",
            return_value=discount_level,
        )
    mock_commitment = None
    if commitment_status:
        mock_commitment = {
            "status": commitment_status,
            "startDate": commitment_dates["start"].isoformat(),
            "endDate": commitment_dates["end"].isoformat(),
        }
    mocker.patch("adobe_vipm.utils.get_3yc_commitment", return_value=mock_commitment)
    if expected_price_function == "get_prices_for_skus":
        mocked_get_prices = mocker.patch(
            "adobe_vipm.airtable.models.get_prices_for_skus",
            return_value=[{expected_sku: expected_price}],
        )
    else:
        mocked_get_prices = mocker.patch(
            "adobe_vipm.airtable.models.get_prices_for_3yc_skus",
            return_value=[{expected_sku: expected_price}],
        )

    result = get_sku_price(adobe_customer, offer_ids, product_id, deployment_currency)

    assert result == [{expected_sku: 100.0}]
    if expected_price_function == "get_prices_for_skus":
        mocked_get_prices.assert_called_once_with(product_id, deployment_currency, [expected_sku])
    else:
        mocked_get_prices.assert_called_once_with(
            product_id,
            deployment_currency,
            dt.date.fromisoformat(mock_commitment["startDate"]),
            [expected_sku],
        )


@pytest.mark.parametrize(
    ("price", "expected_price"), [(2.12, {"price": {"unitPP": 2.12}}), (None, {})]
)
def test_create_gc_agreement_asset(
    price,
    expected_price,
    mocker,
    mock_mpt_client,
    gc_agreement_deployment,
    adobe_subscription_factory,
    items_factory,
):
    mock_get_asset_template_by_name = mocker.patch(
        "adobe_vipm.flows.global_customer.get_asset_template_by_name",
        return_value={"id": "fake_id", "name": "fake_name"},
    )
    mock_create_asset = mocker.patch("adobe_vipm.flows.global_customer.create_asset")
    adobe_one_time_subscription = adobe_subscription_factory(
        offer_id="99999999CA01A12", subscription_id="one-time-sub-id", autorenewal_enabled=False
    )
    item = items_factory(
        external_vendor_id="99999999CA01A12",
        term_model=ItemTermsModel.ONE_TIME.value,
        term_period=ItemTermsModel.ONE_TIME.value,
    )[0]
    agreement_id = "AGR-0123"
    buyer_id = "buyer_id"

    create_gc_agreement_asset(
        mock_mpt_client,
        gc_agreement_deployment,
        adobe_one_time_subscription,
        agreement_id,
        buyer_id,
        item,
        price,
    )  # act

    expected_asset = {
        "status": "Active",
        "name": "Asset for Awesome product",
        "agreement": {"id": agreement_id},
        "parameters": {
            "fulfillment": [
                {
                    "externalId": Param.ADOBE_SKU.value,
                    "value": "99999999CA01A12",
                },
                {
                    "externalId": Param.CURRENT_QUANTITY.value,
                    "value": "10",
                },
                {
                    "externalId": Param.USED_QUANTITY.value,
                    "value": "10",
                },
            ]
        },
        "externalIds": {"vendor": "one-time-sub-id"},
        "lines": [
            {
                "quantity": 10,
                "item": item,
                **expected_price,
            }
        ],
        "startDate": "2019-05-20T22:49:55Z",
        "product": {"id": "PRD-123-123-123"},
        "buyer": {"id": buyer_id},
        "licensee": {"id": "LC-321-321-321"},
        "seller": {"id": "SEL-321-321"},
        "template": {"id": "fake_id", "name": "fake_name"},
    }
    mock_get_asset_template_by_name.assert_called_once_with(
        mock_mpt_client, "PRD-123-123-123", TEMPLATE_ASSET_DEFAULT
    )
    mock_create_asset.assert_called_once_with(mock_mpt_client, expected_asset)


@pytest.mark.parametrize(
    ("country", "expected_region"),
    [
        ("KR", "kr"),
        ("IN", "in"),
        ("TR", "tr"),
        ("BR", "br"),
    ],
)
def test_get_region_from_country_own_country_region(country, expected_region):
    assert get_region_from_country(country) == expected_region  # act


@pytest.mark.parametrize(
    ("country", "expected_region"),
    [
        ("JP", "jp"),
        ("US", "na"),
        ("DE", "we"),
        ("AU", "pa"),
        ("SG", "ap"),
        ("ZA", "ee"),
        ("AR", "la"),
    ],
)
def test_get_region_from_country(country, expected_region):
    assert get_region_from_country(country) == expected_region  # act


def test_get_region_from_country_returns_none_when_country_not_mapped():
    assert get_region_from_country("XX") is None  # act


@pytest.fixture
def mock_get_gc_price_lists_by_currency(mocker):
    return mocker.patch(
        "adobe_vipm.flows.mpt.get_gc_price_lists_by_currency",
        autospec=True,
    )


@pytest.mark.parametrize(
    "vendor_external_id",
    [
        "prc-adobe-com-t1-na-usd-01",
        "prc-adobe-com-t1-na-usd",
        "PRC-ADOBE-COM-T1-NA-USD-01",
    ],
)
def test_get_price_list_id_matches_whole_region_currency_segment(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency, vendor_external_id
):
    mock_get_gc_price_lists_by_currency.return_value = [
        {"id": "PRC-111-111-111", "externalIds": {"vendor": "prc-adobe-com-t1-xna-usd-01"}},
        {"id": "PRC-222-222-222", "externalIds": {"vendor": "prc-adobe-com-t1-na-usdx-01"}},
        {"id": "PRC-333-333-333", "externalIds": {"vendor": vendor_external_id}},
    ]
    gc_agreement_deployment.price_list_id = None

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert result == "PRC-333-333-333"


@pytest.mark.parametrize(
    "external_ids",
    [
        {"vendor": "prc-adobe-com-t1-xna-usd-01"},
        {"vendor": "prc-adobe-com-t1-na-usdx-01"},
        {"vendor": "prc-adobe-com-t1na-usd01"},
        {"vendor": None},
        {},
        None,
    ],
)
def test_get_price_list_id_ignores_region_currency_inside_another_token(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency, external_ids
):
    mock_get_gc_price_lists_by_currency.return_value = [
        {"id": "PRC-111-111-111", "externalIds": external_ids},
    ]
    gc_agreement_deployment.price_list_id = None

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert (result, gc_agreement_deployment.status) == (None, STATUS_GC_ERROR)


def test_get_price_list_id_lists_only_local_price_lists_when_more_than_one(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency
):
    mock_get_gc_price_lists_by_currency.return_value = [
        {"id": "PRC-111-111-111", "externalIds": {"vendor": "prc-adobe-com-t1-na-usd-01"}},
        {"id": "PRC-222-222-222", "externalIds": {"vendor": "prc-adobe-com-t1-na-usd-02"}},
        {"id": "PRC-333-333-333", "externalIds": {"vendor": "prc-adobe-com-t1-we-usd-01"}},
    ]
    gc_agreement_deployment.price_list_id = None

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert (result, gc_agreement_deployment.error_description) == (
        None,
        (
            "There is more than one price list available for currency 'USD' and region 'na':"
            "['PRC-111-111-111', 'PRC-222-222-222'].Please update the price list column with the "
            "selected value"
        ),
    )


def test_get_price_list_id_reports_unmapped_country(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency
):
    gc_agreement_deployment.price_list_id = None
    gc_agreement_deployment.deployment_country = "XX"

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert (
        result,
        gc_agreement_deployment.status,
        gc_agreement_deployment.error_description,
        mock_get_gc_price_lists_by_currency.called,
    ) == (
        None,
        STATUS_GC_ERROR,
        (
            "The country 'XX' is not mapped to a region. "
            "Please update the price list column with the selected value"
        ),
        False,
    )


def test_region_country_mapping_lists_each_country_once():
    mapping = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    countries = [country for entry in mapping for country in entry["countries"]]

    result = len(countries)

    assert result == len(set(countries))


def test_get_price_list_id_stores_country_price_list(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency
):
    gc_agreement_deployment.deployment_country = "IN"
    gc_agreement_deployment.price_list_id = None
    mock_get_gc_price_lists_by_currency.return_value = [
        {"id": "PRC-AP", "externalIds": {"vendor": "prc-adobe-com-t1-ap-usd-01"}},
        {"id": "PRC-IN", "externalIds": {"vendor": "prc-adobe-com-t1-in-usd-01"}},
    ]

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert (result, gc_agreement_deployment.price_list_id) == ("PRC-IN", "PRC-IN")


def test_get_price_list_id_finds_price_list_on_second_page(
    requests_mocker,
    mpt_client,
    gc_agreement_deployment,
    price_lists_url_factory,
    price_lists_page_factory,
):
    gc_agreement_deployment.deployment_country = "IN"
    gc_agreement_deployment.price_list_id = None
    first_page = [
        {"id": f"PRC-{index}", "externalIds": {"vendor": f"prc-adobe-com-t1-r{index}-usd-01"}}
        for index in range(100)
    ]
    requests_mocker.get(
        price_lists_url_factory("PRD-123-123-123", "USD", 0),
        json=price_lists_page_factory(first_page, 101),
    )
    requests_mocker.get(
        price_lists_url_factory("PRD-123-123-123", "USD", 100),
        json=price_lists_page_factory(
            [{"id": "PRC-IN", "externalIds": {"vendor": "prc-adobe-com-t1-in-usd-01"}}], 101, 100
        ),
    )

    result = get_price_list_id(mpt_client, gc_agreement_deployment)

    assert result == "PRC-IN"


def test_get_price_list_id_fetches_price_lists_once_per_product_and_currency(
    mocker, mock_get_gc_price_lists_by_currency, gc_agreement_deployment_factory
):
    mock_get_gc_price_lists_by_currency.return_value = [
        {"id": "PRC-IN", "externalIds": {"vendor": "prc-adobe-com-t1-in-usd-01"}},
    ]
    first_deployment, second_deployment = (
        gc_agreement_deployment_factory(
            product_id="PRD-123-123-123",
            deployment_currency="USD",
            deployment_country="IN",
            price_list_id=None,
        )
        for _ in range(2)
    )
    get_price_list_id(mocker.sentinel.mpt_client, first_deployment)

    result = get_price_list_id(mocker.sentinel.mpt_client, second_deployment)

    assert (result, mock_get_gc_price_lists_by_currency.call_count) == ("PRC-IN", 1)


def test_get_price_list_id_reuses_stored_price_list(
    mocker, gc_agreement_deployment, mock_get_gc_price_lists_by_currency
):
    gc_agreement_deployment.deployment_country = "IN"

    result = get_price_list_id(mocker.sentinel.mpt_client, gc_agreement_deployment)

    assert (result, mock_get_gc_price_lists_by_currency.call_count) == ("PRC-123-123-123", 0)

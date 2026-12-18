import datetime as dt
from unittest import mock
from urllib.parse import urljoin

import pytest
from freezegun import freeze_time

from adobe_vipm.adobe.constants import (
    ORDER_TYPE_NEW,
    ORDER_TYPE_PREVIEW,
    AdobeErrorCode,
    ResellerChangeAction,
    ThreeYearCommitmentStatus,
)
from adobe_vipm.adobe.errors import (
    AdobeAPIError,
    AdobeError,
    AdobeHttpError,
    AdobeProductNotFoundError,
)
from adobe_vipm.flows.constants import (
    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA,
    ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA,
    ERR_ADOBE_RESSELLER_CHANGE_PREVIEW,
    ERR_CUSTOMER_LOST_EXCEPTION,
    MARKET_SEGMENT_COMMERCIAL,
    MARKET_SEGMENT_GOVERNMENT,
    TEMPLATE_NAME_QUERY_3YC,
    Param,
)
from adobe_vipm.flows.context import Context
from adobe_vipm.flows.errors import GovernmentLGANotValidOrderError, GovernmentNotValidOrderError
from adobe_vipm.flows.helpers import (
    FetchResellerChangeData,
    PrepareCustomerData,
    SetupContext,
    UpdatePrices,
    Validate3YCCommitment,
    ValidateGovernmentTransfer,
    ValidateResellerChange,
    ValidateSkuAvailability,
)
from adobe_vipm.flows.pipeline import Cursor


@freeze_time("2024-01-01")
def test_setup_context_step(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement,
    order_factory,
    lines_factory,
    fulfillment_parameters_factory,
):
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.helpers.get_agreement", return_value=agreement
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.helpers.get_licensee", return_value=agreement["licensee"]
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client")
    downsizing_items = lines_factory(
        line_id=1,
        item_id=1,
        old_quantity=10,
        quantity=8,
    )
    upsizing_items = lines_factory(
        line_id=2,
        item_id=2,
        old_quantity=10,
        quantity=12,
    )
    order = order_factory(
        lines=downsizing_items + upsizing_items,
        fulfillment_parameters=fulfillment_parameters_factory(
            due_date="2025-01-01",
        ),
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order)
    step = SetupContext()

    step(mocked_client, context, mocked_next_step)  # act

    assert context.order["agreement"] == agreement
    assert context.order["agreement"]["licensee"] == agreement["licensee"]
    assert context.due_date.strftime("%Y-%m-%d") == "2025-01-01"
    assert context.downsize_lines == downsizing_items
    assert context.upsize_lines == upsizing_items
    mocked_get_agreement.assert_called_once_with(mocked_client, order["agreement"]["id"])
    mocked_get_licensee.assert_called_once_with(mocked_client, order["agreement"]["licensee"]["id"])
    mocked_next_step.assert_called_once_with(mocked_client, context)


def test_setup_context_step_leaves_out_administrative_items(
    mocker,
    mock_mpt_client,
    mock_get_product_onetime_items_by_ids,
    agreement,
    items_factory,
    order_factory,
    lines_factory,
):
    mocker.patch("adobe_vipm.flows.helpers.get_agreement", autospec=True, return_value=agreement)
    mocker.patch(
        "adobe_vipm.flows.helpers.get_licensee", autospec=True, return_value=agreement["licensee"]
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", autospec=True)
    mock_get_product_onetime_items_by_ids.return_value = items_factory(
        item_id=2, term_period="one-time", term_model="one-time", quantity_not_applicable=True
    )
    new_line = lines_factory(line_id=1, item_id=1, old_quantity=0, quantity=5)
    administrative_line = lines_factory(
        line_id=2, item_id=2, external_vendor_id="any-administrative-item", quantity=1
    )
    order = order_factory(lines=new_line + administrative_line)
    context = Context(order=order)
    step = SetupContext()

    step(mock_mpt_client, context, mocker.create_autospec(Cursor, instance=True))  # act

    assert (context.downsize_lines, context.upsize_lines, context.new_lines) == ([], [], new_line)
    mock_get_product_onetime_items_by_ids.assert_called_once_with(
        mock_mpt_client,
        agreement["product"]["id"],
        ["ITM-1234-1234-1234-0001", "ITM-1234-1234-1234-0002"],
    )


def test_setup_context_step_with_adobe_customer_and_order_id(
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_adobe_client,
    agreement,
    order_factory,
    lines_factory,
    fulfillment_parameters_factory,
    adobe_customer_factory,
):
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.helpers.get_agreement", return_value=agreement
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.helpers.get_licensee", return_value=agreement["licensee"]
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory(
        fulfillment_parameters=fulfillment_parameters_factory(
            customer_id="adobe-customer-id",
        ),
        external_ids={"vendor": "adobe-order-id"},
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order)
    step = SetupContext()

    step(mocked_client, context, mocked_next_step)  # act

    assert context.order["agreement"] == agreement
    assert context.order["agreement"]["licensee"] == agreement["licensee"]
    assert context.due_date is None
    assert context.downsize_lines == []
    assert context.upsize_lines == []
    assert context.new_lines == order["lines"]
    assert context.adobe_customer_id == "adobe-customer-id"
    assert context.adobe_customer == adobe_customer
    assert context.adobe_new_order_id == "adobe-order-id"
    mocked_get_agreement.assert_called_once_with(mocked_client, order["agreement"]["id"])
    mocked_get_licensee.assert_called_once_with(
        mocked_client,
        order["agreement"]["licensee"]["id"],
    )
    mocked_next_step.assert_called_once_with(mocked_client, context)


@freeze_time("2025-01-01")
def test_setup_context_step_when_retry_count_was_not_zero(
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_adobe_client,
    agreement,
    order_factory,
    lines_factory,
    fulfillment_parameters_factory,
    adobe_customer_factory,
):
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.helpers.get_agreement", return_value=agreement
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.helpers.get_licensee", return_value=agreement["licensee"]
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    fulfillment_parameters = fulfillment_parameters_factory(customer_id="adobe-customer-id")
    fulfillment_parameters.append({"externalId": Param.RETRY_COUNT.value, "value": "1"})
    order = order_factory(
        fulfillment_parameters=fulfillment_parameters,
        external_ids={"vendor": "adobe-order-id"},
    )
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order)
    step = SetupContext()

    step(mocked_client, context, mocked_next_step)  # act

    assert context.due_date == dt.date(2025, 1, 31)
    mocked_get_agreement.assert_called_once_with(mocked_client, order["agreement"]["id"])
    mocked_get_licensee.assert_called_once_with(mocked_client, order["agreement"]["licensee"]["id"])
    mocked_next_step.assert_called_once_with(mocked_client, context)


# FIX: it has multiple act blocks
def test_setup_context_step_when_adobe_get_customer_fails_with_internal_server_error(  # noqa: AAA02
    mock_get_product_onetime_items_by_ids,
    mocker,
    requests_mocker,
    settings,
    agreement,
    order_factory,
    fulfillment_parameters_factory,
    adobe_api_error_factory,
    adobe_authorizations_file,
    adobe_client_factory,
):
    customer_id = "adobe-customer-id"
    adobe_client, _, _ = adobe_client_factory()
    authorization_uk = adobe_authorizations_file["authorizations"][0]["authorization_uk"]
    adobe_api_error = adobe_api_error_factory(
        code=AdobeErrorCode.INTERNAL_SERVER_ERROR.value,
        message="Internal Server Error",
    )
    requests_mocker.get(
        urljoin(
            settings.EXTENSION_CONFIG["ADOBE_API_BASE_URL"],
            f"/v3/customers/{customer_id}",
        ),
        status=500,
        json=adobe_api_error,
    )
    # ???: why do we have this here?
    with pytest.raises(AdobeError) as exc_info:
        adobe_client.get_customer(authorization_uk, customer_id)
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=adobe_client)
    mocked_get_agreement = mocker.patch(
        "adobe_vipm.flows.helpers.get_agreement", return_value=agreement
    )
    mocked_get_licensee = mocker.patch(
        "adobe_vipm.flows.helpers.get_licensee", return_value=agreement["licensee"]
    )
    fulfillment_parameters = fulfillment_parameters_factory(customer_id=customer_id)
    external_ids = {"vendor": customer_id}
    order = order_factory(fulfillment_parameters=fulfillment_parameters, external_ids=external_ids)
    mocked_client = mocker.MagicMock()
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order)
    step = SetupContext()

    step(mocked_client, context, mocked_next_step)  # act

    assert str(exc_info.value) == f"{adobe_api_error['code']} - {adobe_api_error['message']}"
    assert context.order["agreement"] == agreement
    assert context.order["agreement"]["licensee"] == agreement["licensee"]
    assert context.due_date is None
    assert context.downsize_lines == []
    assert context.upsize_lines == []
    assert context.new_lines == order["lines"]
    assert context.adobe_customer_id == customer_id
    assert context.adobe_customer is None
    assert context.adobe_new_order_id is None
    mocked_get_agreement.assert_called_once_with(mocked_client, order["agreement"]["id"])
    mocked_get_licensee.assert_called_once_with(mocked_client, order["agreement"]["licensee"]["id"])
    mocked_next_step.assert_not_called()


# FIX: it has multiple act blocks
def test_setup_context_step_when_adobe_get_customer_fails_with_lost_customer(  # noqa: AAA02
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_mpt_client,
    requests_mocker,
    settings,
    agreement,
    order_factory,
    fulfillment_parameters_factory,
    adobe_api_error_factory,
    adobe_authorizations_file,
    adobe_client_factory,
    mock_send_warning,
):
    customer_id = "adobe-customer-id"
    adobe_client, _, _ = adobe_client_factory()
    authorization_uk = adobe_authorizations_file["authorizations"][0]["authorization_uk"]
    adobe_api_error = adobe_api_error_factory(
        code=AdobeErrorCode.INVALID_CUSTOMER.value,
        message="Invalid Customer",
    )
    requests_mocker.get(
        urljoin(
            settings.EXTENSION_CONFIG["ADOBE_API_BASE_URL"],
            f"/v3/customers/{customer_id}",
        ),
        status=400,
        json=adobe_api_error,
    )
    # ???: why do we have this here?
    with pytest.raises(AdobeError):
        adobe_client.get_customer(authorization_uk, customer_id)
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_client",
        return_value=adobe_client,
    )
    mocker.patch("adobe_vipm.flows.helpers.get_agreement", return_value=agreement)
    mocker.patch("adobe_vipm.flows.helpers.get_licensee", return_value=agreement["licensee"])
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.helpers.switch_order_to_failed",
    )
    mocker.patch("adobe_vipm.flows.helpers.sync_agreements_by_agreement_ids")
    fulfillment_parameters = fulfillment_parameters_factory(
        customer_id=customer_id,
    )
    external_ids = {"vendor": customer_id}
    order = order_factory(fulfillment_parameters=fulfillment_parameters, external_ids=external_ids)
    mocked_next_step = mocker.MagicMock()
    context = Context(order=order)
    step = SetupContext()

    step(mock_mpt_client, context, mocked_next_step)  # act

    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_CUSTOMER_LOST_EXCEPTION.to_dict(
            error=f"Received Adobe error {adobe_api_error['code']} - {adobe_api_error['message']}"
        ),
    )
    mock_send_warning.assert_called_once_with(
        "Lost customer adobe-customer-id.",
        f"Received Adobe error {adobe_api_error['code']} - {adobe_api_error['message']}",
    )
    mocked_next_step.assert_not_called()


def test_prepare_customer_data_step(mock_next_step, mock_mpt_client, mock_order, mock_update_order):
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_prepare_customer_data_step_strips_country_prefix_from_state(
    mock_next_step,
    mock_mpt_client,
    mock_update_order,
    order_factory,
    order_parameters_factory,
):
    mock_order = order_factory(order_parameters=order_parameters_factory(address={}))
    mock_order["agreement"]["licensee"]["address"] = {
        "country": "US",
        "state": "US-NC",
        "city": "Raleigh",
        "addressLine1": "1 E Edenton St",
        "addressLine2": "",
        "postCode": "27601",
    }
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    assert context.customer_data[Param.ADDRESS]["state"] == "NC"
    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_prepare_customer_data_step_strips_country_prefix_from_state_on_fulfillment(
    mock_next_step,
    mock_mpt_client,
    mock_update_order,
    order_factory,
    order_parameters_factory,
):
    mock_order = order_factory(order_parameters=order_parameters_factory(address={}))
    mock_order["agreement"]["licensee"]["address"] = {
        "country": "US",
        "state": "US-NC",
        "city": "Raleigh",
        "addressLine1": "1 E Edenton St",
        "addressLine2": "",
        "postCode": "27601",
    }
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    updated_parameters = mock_update_order.call_args.kwargs["parameters"]
    address_param = next(
        param for param in updated_parameters["ordering"] if param["externalId"] == Param.ADDRESS
    )
    assert address_param["value"]["state"] == "NC"
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_prepare_customer_data_step_licensee_address_without_state(
    mock_next_step,
    mock_mpt_client,
    order_factory,
    order_parameters_factory,
):
    mock_order = order_factory(order_parameters=order_parameters_factory(address={}))
    mock_order["agreement"]["licensee"]["address"] = {
        "country": "SG",
        "city": "Singapore",
        "addressLine1": "1 Raffles Place",
        "addressLine2": "",
        "postCode": "048616",
    }
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    assert context.customer_data[Param.ADDRESS]["state"] is None
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_prepare_customer_no_data_step(
    mock_next_step,
    mock_mpt_client,
    mock_update_order,
    fulfillment_parameters_factory,
    order_factory,
    order_parameters_factory,
):
    ordering_params = order_parameters_factory(company_name=None, address={}, contact={})
    fulfillment_params = fulfillment_parameters_factory(deployment_id=None, deployments=[])
    mock_order = order_factory(
        order_parameters=ordering_params, fulfillment_parameters=fulfillment_params
    )
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        parameters={
            "fulfillment": [
                {
                    "externalId": "customerId",
                    "id": "PAR-1234-5678",
                    "name": "Customer Id",
                    "type": "SingleLineText",
                    "value": "a-client-id",
                },
                {
                    "externalId": "dueDate",
                    "id": "PAR-7771-1777",
                    "name": "Due Date",
                    "type": "Date",
                    "value": None,
                },
                {
                    "externalId": "flexibleDiscounts",
                    "id": "PAR-7771-1778",
                    "name": "Flexible Discounts",
                    "type": "Object",
                    "value": None,
                },
                {
                    "externalId": "3YCEnrollStatus",
                    "id": "PAR-9876-5432",
                    "name": "3YC Enroll Status",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "externalId": "3YCStartDate",
                    "id": "PAR-2266-4848",
                    "name": "3YC Start Date",
                    "type": "Date",
                    "value": "",
                },
                {
                    "externalId": "3YCEndDate",
                    "id": "PAR-3528-2927",
                    "name": "3YC End Date",
                    "type": "Date",
                    "value": "",
                },
                {
                    "externalId": "3YCCommitmentRequestStatus",
                    "id": "PAR-0022-2200",
                    "name": "3YC Commitment Request Status",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "externalId": "3YCRecommitmentRequestStatus",
                    "id": "PAR-0077-7700",
                    "name": "3YC Recommitment Request Status",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "externalId": "3YCRecommit",
                    "id": "PAR-0000-6666",
                    "name": "3YCRecommitment",
                    "type": "Checkbox",
                    "value": [],
                },
                {
                    "externalId": "marketSegmentEligibilityStatus",
                    "id": "PAR-0000-6666",
                    "name": "Eligibility Status",
                    "type": "Dropdown",
                    "value": None,
                },
                {
                    "externalId": "cotermDate",
                    "id": "PAR-7373-1919",
                    "name": "Customer Coterm date",
                    "type": "Date",
                    "value": "",
                },
                {
                    "displayValue": "Yes",
                    "externalId": "globalCustomer",
                    "id": "PAR-6179-6384-0024",
                    "name": "Global Customer",
                    "type": "Checkbox",
                    "value": [None],
                },
                {
                    "externalId": "deploymentId",
                    "id": "PAR-6179-6384-0025",
                    "name": "Deployment ID",
                    "type": "SingleLineText",
                    "value": None,
                },
                {
                    "externalId": "deployments",
                    "id": "PAR-6179-6384-0026",
                    "name": "Deployments",
                    "type": "MultiLineText",
                    "value": "",
                },
            ],
            "ordering": [
                {
                    "constraints": {"hidden": False, "required": True},
                    "externalId": "companyName",
                    "id": "PAR-0000-0001",
                    "name": "Company Name",
                    "type": "SingleLineText",
                    "value": "FF Buyer good enough",
                },
                {
                    "constraints": {"hidden": False, "required": True},
                    "externalId": "address",
                    "id": "PAR-0000-0002",
                    "name": "Address",
                    "type": "Address",
                    "value": {
                        "addressLine1": "3601 Lyon St",
                        "addressLine2": "",
                        "city": "San Jose",
                        "country": "US",
                        "postCode": "94123",
                        "state": "CA",
                    },
                },
                {
                    "constraints": {"hidden": False, "required": True},
                    "externalId": "contact",
                    "id": "PAR-0000-0003",
                    "name": "Contact",
                    "type": "Contact",
                    "value": {
                        "email": "francesco.faraone@softwareone.com",
                        "firstName": "Cic",
                        "lastName": "Faraone",
                        "phone": {"number": "4082954078", "prefix": "+1"},
                    },
                },
                {
                    "constraints": {"hidden": False, "required": True},
                    "externalId": "agreementType",
                    "id": "PAR-0000-0004",
                    "name": "Account type",
                    "type": "SingleLineText",
                    "value": "New",
                },
                {
                    "constraints": {"hidden": True, "required": False},
                    "externalId": "membershipId",
                    "id": "PAR-0000-0005",
                    "name": "Membership Id",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "constraints": {"hidden": False, "required": False},
                    "externalId": "3YC",
                    "id": "PAR-0000-0006",
                    "name": "3YC",
                    "type": "Checkbox",
                    "value": None,
                },
                {
                    "constraints": {"hidden": False, "required": False},
                    "externalId": "3YCLicenses",
                    "id": "PAR-0000-0007",
                    "name": "3YCLicenses",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "constraints": {"hidden": False, "required": False},
                    "externalId": "3YCConsumables",
                    "id": "PAR-0000-0008",
                    "name": "3YCConsumables",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "error": None,
                    "externalId": "adobeOrderIds",
                    "id": "PAR-0000-0010",
                    "name": "Adobe Order IDs",
                    "type": "SingleLineText",
                    "value": "",
                },
                {
                    "id": "PAR-0000-0009",
                    "name": "Late Renewals Info",
                    "externalId": "lateRenewalsInfo",
                    "type": "DataObject",
                    "value": "",
                    "constraints": {"hidden": True, "required": False},
                },
            ],
        },
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_prepare_customer_no_data_step_in_validation_mode(
    mock_next_step,
    mock_mpt_client,
    mock_update_order,
    fulfillment_parameters_factory,
    order_factory,
    order_parameters_factory,
):
    ordering_params = order_parameters_factory(company_name=None, address={}, contact={})
    fulfillment_params = fulfillment_parameters_factory(deployment_id=None, deployments=[])
    mock_order = order_factory(
        order_parameters=ordering_params, fulfillment_parameters=fulfillment_params
    )
    context = Context(order=mock_order)
    step = PrepareCustomerData(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    ordering = {
        param["externalId"]: param["value"] for param in context.order["parameters"]["ordering"]
    }
    assert ordering["companyName"] == "FF Buyer good enough"
    assert ordering["address"] == {
        "country": "US",
        "state": "CA",
        "city": "San Jose",
        "addressLine1": "3601 Lyon St",
        "addressLine2": "",
        "postCode": "94123",
    }
    assert ordering["contact"] == {
        "firstName": "Cic",
        "lastName": "Faraone",
        "email": "francesco.faraone@softwareone.com",
        "phone": {"prefix": "+1", "number": "4082954078"},
    }
    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_no_orders(mocker, mock_mpt_client, mock_order):
    mocked_next_step = mocker.MagicMock()
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        adobe_new_order=None,
        adobe_preview_order=None,
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_with_new_order(
    mock_mpt_client,
    mock_next_step,
    mock_order,
    mock_update_order,
    adobe_order_factory,
    adobe_items_factory,
    adobe_pricing_factory,
):
    adobe_order = adobe_order_factory(order_type=ORDER_TYPE_NEW)
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        product_id=mock_order["agreement"]["product"]["id"],
        currency=mock_order["agreement"]["listing"]["priceList"]["currency"],
        adobe_new_order=adobe_order,
        adobe_preview_order=adobe_order_factory(
            order_type=ORDER_TYPE_PREVIEW,
            items=adobe_items_factory(pricing=adobe_pricing_factory()),
        ),
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_with_preview_order(
    mock_mpt_client, mock_next_step, mock_order, mock_update_order, adobe_order_factory
):
    adobe_order = adobe_order_factory(order_type=ORDER_TYPE_PREVIEW)
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        product_id=mock_order["agreement"]["product"]["id"],
        currency=mock_order["agreement"]["listing"]["priceList"]["currency"],
        adobe_preview_order=adobe_order,
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[
            {
                "id": mock_order["lines"][0]["id"],
                "price": {"unitPP": 849.16},
            },
        ],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_with_preview_order_validation_only(
    mock_mpt_client, mock_next_step, mock_order, mock_update_order, adobe_order_factory
):
    adobe_order = adobe_order_factory(order_type=ORDER_TYPE_PREVIEW)
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        product_id=mock_order["agreement"]["product"]["id"],
        currency=mock_order["agreement"]["listing"]["priceList"]["currency"],
        adobe_preview_order=adobe_order,
    )
    step = UpdatePrices(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


@freeze_time("2024-11-09")
def test_update_prices_step_with_3yc_commitment(
    mock_mpt_client,
    mock_next_step,
    mock_order,
    mock_update_order,
    adobe_order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_items_factory,
    adobe_pricing_factory,
):
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2025-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        product_id=mock_order["agreement"]["product"]["id"],
        currency=mock_order["agreement"]["listing"]["priceList"]["currency"],
        adobe_customer=adobe_customer,
        adobe_preview_order=adobe_order_factory(
            order_type=ORDER_TYPE_PREVIEW,
            items=adobe_items_factory(pricing=adobe_pricing_factory()),
        ),
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[
            {
                "id": mock_order["lines"][0]["id"],
                "price": {"unitPP": 849.16},
            },
        ],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_with_expired_3yc_commitment(
    mock_mpt_client,
    mock_next_step,
    mock_order,
    mock_update_order,
    adobe_order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_items_factory,
    adobe_pricing_factory,
):
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2023-01-01",
        end_date="2024-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment)
    context = Context(
        order=mock_order,
        order_id=mock_order["id"],
        product_id=mock_order["agreement"]["product"]["id"],
        currency=mock_order["agreement"]["listing"]["priceList"]["currency"],
        adobe_customer=adobe_customer,
        adobe_preview_order=adobe_order_factory(
            order_type=ORDER_TYPE_PREVIEW,
            items=adobe_items_factory(pricing=adobe_pricing_factory()),
        ),
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[
            {
                "id": mock_order["lines"][0]["id"],
                "price": {"unitPP": 849.16},
            },
        ],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_with_multiple_lines(
    mock_mpt_client,
    mock_next_step,
    mock_update_order,
    order_factory,
    lines_factory,
    adobe_order_factory,
    adobe_items_factory,
    adobe_pricing_factory,
):
    line_1 = lines_factory()[0]
    line_2 = lines_factory(line_id=2, item_id=2)[0]
    order = order_factory(lines=[line_1, line_2])
    context = Context(
        order=order,
        order_id=order["id"],
        product_id=order["agreement"]["product"]["id"],
        currency=order["agreement"]["listing"]["priceList"]["currency"],
        adobe_preview_order=adobe_order_factory(
            order_type=ORDER_TYPE_PREVIEW,
            items=adobe_items_factory(pricing=adobe_pricing_factory()),
        ),
    )
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[
            {
                "id": line_1["id"],
                "price": {"unitPP": 849.16},
            },
            {
                "id": line_2["id"],
                "price": {"unitPP": line_2["price"]["unitPP"]},
            },
        ],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_3yc_commitment_without_adobe_customer(
    mocker, order_factory, order_parameters_factory, mock_get_sku_adobe_mapping_model
):
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 25,
            "oldQuantity": 12,
        },
        {
            "id": "line-2",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 25,
            "oldQuantity": 12,
        },
    ]
    order = order_factory(lines=lines, order_parameters=order_parameters_factory(p3yc_licenses=10))
    context = Context(
        order=order,
        adobe_customer=None,
        adobe_customer_id=None,
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once_with(mocked_client, context)


def test_validate_3yc_commitment_without_adobe_customer_fail_license_quantity(
    mocker,
    mock_mpt_client,
    mock_next_step,
    order_factory,
    mock_get_sku_adobe_mapping_model,
    order_parameters_factory,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 2,
            "oldQuantity": 0,
        }
    ]
    order = order_factory(lines=lines, order_parameters=order_parameters_factory(p3yc_licenses=10))
    context = Context(
        order=order,
        adobe_customer=None,
        adobe_customer_id=None,
        upsize_lines=lines,
    )
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mock_mpt_client, context, mock_next_step)  # act

    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    error_expected = (
        "The quantity selected of 2 would place the account below the "
        "minimum commitment of 10 licenses for the three-year commitment."
    )
    assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_without_adobe_customer_fail_consumables_quantity(
    mocker, order_factory, order_parameters_factory, mock_get_sku_adobe_mapping_model
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 2,
            "oldQuantity": 0,
        }
    ]
    order = order_factory(
        lines=lines, order_parameters=order_parameters_factory(p3yc_consumables=10)
    )
    context = Context(
        order=order,
        adobe_customer=None,
        adobe_customer_id=None,
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    error_expected = (
        "The quantity selected of 2 would place the account below the "
        "minimum commitment of 10 consumables for the three-year commitment."
    )
    assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_requested_status(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_sku_adobe_mapping_model,
):
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.REQUESTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
    )
    mocked_switch_to_query = mocker.patch(
        "adobe_vipm.flows.helpers.switch_order_to_query",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 15,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_switch_to_query.assert_called_once_with(
        mocked_client,
        context.order,
        template_name=TEMPLATE_NAME_QUERY_3YC,
    )
    mocked_next_step.assert_not_called()


def test_validate_3yc_commitment_accepted_status(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_to_query = mocker.patch(
        "adobe_vipm.flows.helpers.switch_order_to_query",
    )
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.ACCEPTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 15,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once_with(mocked_client, context)
    mocked_switch_to_query.assert_not_called()
    mocked_switch_order_to_failed.assert_not_called()
    mock_adobe_client.get_subscriptions.assert_not_called()


def test_validate_3yc_commitment_expired_status(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.EXPIRED.value,
        start_date="2024-01-01",
        end_date="2024-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            )
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    order = order_factory(
        lines=[
            {
                "id": "line-1",
                "item": {
                    "externalIds": {"vendor": "65304578CA"},
                },
                "quantity": 15,
                "oldQuantity": 15,
            }
        ],
    )
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once()
    mocked_set_order_error.assert_not_called()
    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    error_expected = (
        "The 3-year commitment is in status EXPIRED. "
        "Please contact support to renew the commitment."
    )
    assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_item_not_found(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=8,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 16,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        upsize_lines=lines,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once()
    mocked_set_order_error.assert_not_called()
    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    assert error_dict.get("message") == "Item 65304578CA not found in Adobe subscriptions"


def test_validate_3yc_commitment_item_not_found_validation(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=8,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 16,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        upsize_lines=lines,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment(is_validation=True)

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_not_called()
    mocked_set_order_error.assert_called_once()
    mocked_switch_order_to_failed.assert_not_called()
    error_call = mocked_set_order_error.call_args
    error_dict = error_call[0][1]
    assert error_dict.get("message") == "Item 65304578CA not found in Adobe subscriptions"


# FIX: it has multiple act blocks
@pytest.mark.parametrize("is_validation", [True, False])  # noqa: AAA01
def test_validate_3yc_commitment_below_minimum_licenses(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
    is_validation,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        licenses=100,
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            )
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 5,
            "oldQuantity": 15,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    # FIX: it should be split into two tests
    if is_validation:
        step = Validate3YCCommitment(is_validation=True)
        step(mocked_client, context, mocked_next_step)
        mocked_next_step.assert_not_called()
        mocked_set_order_error.assert_called_once()
        mocked_switch_order_to_failed.assert_not_called()
        error_call = mocked_set_order_error.call_args
        error_dict = error_call[0][1]
        error_expected = (
            "The quantity selected of 5 would place the account "
            "below the minimum commitment of 100 licenses "
            "for the three-year commitment."
        )
        assert error_expected == error_dict.get("message")
    else:
        step = Validate3YCCommitment()
        step(mocked_client, context, mocked_next_step)
        mocked_next_step.assert_not_called()
        mocked_switch_order_to_failed.assert_called_once()
        mocked_set_order_error.assert_not_called()
        error_call = mocked_switch_order_to_failed.call_args
        error_dict = error_call[0][2]
        error_expected = (
            "The quantity selected of 5 would place the account "
            "below the minimum commitment of 100 licenses "
            "for the three-year commitment."
        )
        assert error_expected == error_dict.get("message")


# FIX: it has multiple act blocks
@pytest.mark.parametrize("is_validation", [True, False])  # noqa: AAA01
def test_validate_3yc_commitment_below_minimum_consumables(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
    is_validation,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        consumables=100,
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            )
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 5,
            "oldQuantity": 15,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=lines,
    )

    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    if is_validation:
        step = Validate3YCCommitment(is_validation=True)
        step(mocked_client, context, mocked_next_step)

        mocked_next_step.assert_not_called()
        mocked_set_order_error.assert_called_once()
        mocked_switch_order_to_failed.assert_not_called()
        error_call = mocked_set_order_error.call_args
        error_dict = error_call[0][1]
        error_expected = (
            "The order has failed. The reduction in quantity would "
            "place the account below the minimum commitment of "
            "100 consumables for the three-year commitment."
        )
        assert error_expected == error_dict.get("message")
    else:
        step = Validate3YCCommitment()
        step(mocked_client, context, mocked_next_step)
        mocked_next_step.assert_not_called()
        mocked_switch_order_to_failed.assert_called_once()
        mocked_set_order_error.assert_not_called()
        error_call = mocked_switch_order_to_failed.call_args
        error_dict = error_call[0][2]
        error_expected = (
            "The order has failed. The reduction in quantity would "
            "place the account below the minimum commitment of "
            "100 consumables for the three-year commitment."
        )
        assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_below_minimum_consumables_and_licenses(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        licenses=100,
        consumables=100,
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            ),
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 5,
            "oldQuantity": 15,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment(is_validation=False)

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once()
    mocked_set_order_error.assert_not_called()
    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    error_expected = (
        "The order has failed. The reduction in quantity would "
        "place the account below the minimum commitment of "
        "100 licenses or 100 consumables for the three-year commitment."
    )
    assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_success(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        licenses=10,
        consumables=5,
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            ),
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=8,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 12,
            "oldQuantity": 15,
        },
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 12,
            "oldQuantity": 7,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=[order["lines"][0]],
        upsize_lines=[order["lines"][1]],
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once_with(mocked_client, context)
    mocked_switch_order_to_failed.assert_not_called()
    mocked_set_order_error.assert_not_called()
    assert context.order.get("status") != "failed"


def test_validate_3yc_commitment_rejected(
    mocker,
    mock_adobe_client,
    order_factory,
    order_parameters_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    adobe_customer = adobe_customer_factory(commitment=None, commitment_request=None)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            )
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 15,
        }
    ]
    order = order_factory(lines=lines, order_parameters=order_parameters_factory(p3yc=["Yes"]))
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once()
    mocked_set_order_error.assert_not_called()
    error_call = mocked_switch_order_to_failed.call_args
    error_dict = error_call[0][2]
    error_expected = (
        "The 3-year commitment is in status None. Please contact support to renew the commitment."
    )
    assert error_expected == error_dict.get("message")


def test_validate_3yc_commitment_return_order_create(
    mocker,
    mock_next_step,
    mock_mpt_client,
    order_factory,
    order_parameters_factory,
    mock_get_sku_adobe_mapping_model,
):
    order = order_factory(order_parameters=order_parameters_factory(p3yc=["Yes"]))
    context = Context(
        order=order,
        adobe_customer=None,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        adobe_return_orders={
            "items": [
                {
                    "id": "return-order-1",
                    "status": "PENDING",
                }
            ]
        },
    )
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_3yc_commitment_no_commitment(
    mocker,
    mock_adobe_client,
    mock_next_step,
    mock_mpt_client,
    order_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    adobe_customer = adobe_customer_factory(commitment=None, commitment_request=None)
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            )
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    order = order_factory(
        lines=[
            {
                "id": "line-1",
                "item": {
                    "externalIds": {"vendor": "65304578CA"},
                },
                "quantity": 15,
                "oldQuantity": 15,
            }
        ],
    )
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
    )
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_3yc_commitment_requested_status_draft_validation(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_sku_adobe_mapping_model,
):
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.REQUESTED.value,
        start_date="2021-01-01",
        end_date="2023-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 15,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment(is_validation=True)

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once()


def test_validate_3yc_commitment_date_before_coterm_date(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_sku_adobe_mapping_model,
):
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2021-01-01",
        end_date="2023-01-01",
    )
    adobe_customer = adobe_customer_factory(commitment=commitment, commitment_request=commitment)
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 15,
            "oldQuantity": 15,
        }
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        upsize_lines=lines,
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once()


def test_validate_3yc_commitment_date_without_coterm_date(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
    mock_get_sku_adobe_mapping_model,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        licenses=10,
        consumables=5,
    )
    adobe_customer = adobe_customer_factory(
        commitment=commitment, commitment_request=commitment, coterm_date=None
    )
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            ),
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=8,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 12,
            "oldQuantity": 15,
        },
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 12,
            "oldQuantity": 7,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=[order["lines"][0]],
        upsize_lines=[order["lines"][1]],
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=mock_get_sku_adobe_mapping_model.from_id,
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    mocked_next_step.assert_called_once_with(mocked_client, context)
    mocked_switch_order_to_failed.assert_not_called()
    mocked_set_order_error.assert_not_called()
    assert context.order.get("status") != "failed"


def test_validate_3yc_commitment_sku_not_found(
    mocker,
    mock_adobe_client,
    order_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    adobe_subscription_factory,
):
    mocked_switch_order_to_failed = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    commitment = adobe_commitment_factory(
        status=ThreeYearCommitmentStatus.COMMITTED.value,
        start_date="2024-01-01",
        end_date="2027-01-01",
        licenses=10,
        consumables=5,
    )
    adobe_customer = adobe_customer_factory(
        commitment=commitment, commitment_request=commitment, coterm_date=None
    )
    subscriptions = {
        "items": [
            adobe_subscription_factory(
                offer_id="65304578CA",
                renewal_quantity=15,
                autorenewal_enabled=True,
            ),
            adobe_subscription_factory(
                offer_id="77777777CA",
                renewal_quantity=8,
                autorenewal_enabled=True,
            ),
        ]
    }
    mock_adobe_client.get_subscriptions.return_value = subscriptions
    lines = [
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "65304578CA"},
            },
            "quantity": 12,
            "oldQuantity": 15,
        },
        {
            "id": "line-1",
            "item": {
                "externalIds": {"vendor": "77777777CA"},
            },
            "quantity": 12,
            "oldQuantity": 7,
        },
    ]
    order = order_factory(lines=lines)
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        adobe_customer_id="test-customer-id",
        authorization_id="test-auth-id",
        downsize_lines=[order["lines"][0]],
        upsize_lines=[order["lines"][1]],
    )
    mocked_next_step = mocker.MagicMock()
    mocked_client = mocker.MagicMock()
    mocked_send_notification = mocker.patch("adobe_vipm.flows.helpers.send_exception")
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=AdobeProductNotFoundError("Product not found in Adobe configuration"),
    )
    step = Validate3YCCommitment()

    step(mocked_client, context, mocked_next_step)  # act

    assert mocked_switch_order_to_failed.call_args[0][2]["message"] == (
        "The order has failed. The reduction in quantity "
        "would place the account below the minimum commitment "
        "of 10 licenses or 5 consumables for the three-year commitment."
    )
    mocked_send_notification.assert_has_calls([
        mock.call("Adobe product not found in airtable for SKU: %s", "65304578CA")
    ])


def test_fetch_reseller_change_data_success(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    adobe_reseller_change_preview_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    adobe_transfer = adobe_reseller_change_preview_factory()
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    mock_adobe_client.reseller_change_request.return_value = adobe_transfer
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_client",
        return_value=mock_adobe_client,
    )
    context = Context(
        order=order,
        order_id="order-id",
        agreement_id="agreement-id",
        authorization_id="AUT-1234-4567",
    )
    step = FetchResellerChangeData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_called_once_with(
        context.authorization_id,
        context.order["agreement"]["seller"]["id"],
        "88888888",
        "admin@admin.com",
        ResellerChangeAction.PREVIEW,
    )
    assert context.adobe_transfer == adobe_transfer
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_fetch_reseller_change_data_already_has_customer_id(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_client",
        return_value=mock_adobe_client,
    )
    context = Context(order=order, adobe_customer_id="existing-customer-id")
    step = FetchResellerChangeData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_fetch_reseller_change_data_adobe_api_error_fulfillment_mode(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    api_error = AdobeAPIError(400, {"code": "9999", "message": "Adobe error"})
    mock_adobe_client.reseller_change_request.side_effect = api_error
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed",
    )
    context = Context(
        order=order,
        order_id="order-id",
        agreement_id="agreement-id",
        authorization_id="AUT-1234-4567",
    )
    step = FetchResellerChangeData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_called_once()
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_ADOBE_RESSELLER_CHANGE_PREVIEW.to_dict(
            reseller_change_code="88888888",
            error=str(api_error),
        ),
    )
    mock_next_step.assert_not_called()


def test_fetch_reseller_change_data_adobe_api_error_validation_mode(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    api_error = AdobeAPIError(400, {"code": "9999", "message": "Adobe error"})
    mock_adobe_client.reseller_change_request.side_effect = api_error
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    context = Context(
        order=order,
        order_id="order-id",
        agreement_id="agreement-id",
        authorization_id="AUT-1234-4567",
    )
    step = FetchResellerChangeData(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_called_once()
    assert context.validation_succeeded is False
    mock_next_step.assert_not_called()


def test_fetch_reseller_change_data_adobe_http_error_fulfillment_mode(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    http_error = AdobeHttpError(404, "Not found")
    mock_adobe_client.reseller_change_request.side_effect = http_error
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed",
    )
    context = Context(
        order=order,
        order_id="order-id",
        agreement_id="agreement-id",
        authorization_id="AUT-1234-4567",
    )
    step = FetchResellerChangeData(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_called_once()
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_ADOBE_RESSELLER_CHANGE_PREVIEW.to_dict(
            reseller_change_code="88888888",
            error=str(http_error),
        ),
    )
    mock_next_step.assert_not_called()


def test_fetch_reseller_change_data_adobe_http_error_validation_mode(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    http_error = AdobeHttpError(404, "Not found")
    mock_adobe_client.reseller_change_request.side_effect = http_error
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    context = Context(
        order=order,
        order_id="order-id",
        agreement_id="agreement-id",
        authorization_id="AUT-1234-4567",
    )
    step = FetchResellerChangeData(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_adobe_client.reseller_change_request.assert_called_once()
    assert context.validation_succeeded is False
    mock_next_step.assert_not_called()


def test_validate_reseller_change_success_when_customer_id_exists(
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    context = Context(
        order=order,
        adobe_customer_id="existing-customer-id",
    )
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_reseller_change_success_when_validation_passes(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    adobe_reseller_change_preview_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    adobe_transfer = adobe_reseller_change_preview_factory(
        approval_expiry=(dt.datetime.now(tz=dt.UTC).date() + dt.timedelta(days=5)).isoformat()
    )
    context = Context(order=order)
    context.adobe_transfer = adobe_transfer
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_reseller_change_expired_code_fulfillment_mode(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    adobe_reseller_change_preview_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    adobe_transfer = adobe_reseller_change_preview_factory(
        approval_expiry=(dt.datetime.now(tz=dt.UTC).date() - dt.timedelta(days=1)).isoformat()
    )
    context = Context(order=order)
    context.adobe_transfer = adobe_transfer
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed"
    )
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once()
    call_args = mocked_switch_order_to_failed.call_args
    error_data = call_args[0][2]  # Third argument is error_data
    assert error_data["id"] == ERR_ADOBE_RESSELLER_CHANGE_PREVIEW.id
    assert "Reseller change code has expired" in error_data["message"]


def test_validate_reseller_change_lga_product_without_lga_agency_type(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    order["product"]["id"] = "PRD-3333-3333"
    context = Context(order=order)
    context.adobe_transfer = {"customer_id": "existing-customer-id", "benefits": []}
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed"
    )
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA.to_dict(),
    )


def test_validate_reseller_change_not_lga_product_with_lga_agency_type(
    mocker,
    order_factory,
    reseller_change_order_parameters_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    order["product"]["id"] = "PRD-2222-2222"
    context = Context(order=order)
    context.adobe_transfer = {
        "customer_id": "existing-customer-id",
        "benefits": [{"type": "LARGE_GOVERNMENT_AGENCY", "status": None}],
    }
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed"
    )
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA.to_dict(),
    )


def test_validate_reseller_change_lga_product_with_lga_agency_type(
    order_factory,
    reseller_change_order_parameters_factory,
    adobe_reseller_change_preview_factory,
    mock_next_step,
    mock_mpt_client,
):
    order = order_factory(order_parameters=reseller_change_order_parameters_factory())
    adobe_transfer = adobe_reseller_change_preview_factory(
        approval_expiry=(dt.datetime.now(tz=dt.UTC).date() + dt.timedelta(days=5)).isoformat()
    )
    adobe_transfer["customerId"] = "existing-customer-id"
    adobe_transfer["benefits"] = [{"type": "LARGE_GOVERNMENT_AGENCY", "status": None}]
    order["product"]["id"] = "PRD-3333-3333"
    context = Context(order=order)
    context.adobe_transfer = adobe_transfer
    step = ValidateResellerChange(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)


@freeze_time("2024-01-01")
def test_validate_sku_availability_with_valid_3yc_commitment_skips_validation(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    # Mock 3YC commitment that expires in more than 365 days
    commitment = {
        "status": ThreeYearCommitmentStatus.COMMITTED,
        "startDate": "2024-01-01",
        "endDate": "2026-01-01",  # More than 365 days from 2024-01-01
    }
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        return_value=mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
    )
    mocked_get_3yc_commitment = mocker.patch(
        "adobe_vipm.flows.helpers.get_3yc_commitment", return_value=commitment
    )
    lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    order = order_factory(lines=lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=lines,
        upsize_lines=[],
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    # Should call next_step without doing SKU validation
    mock_next_step.assert_called_once_with(mock_mpt_client, context)
    mocked_get_3yc_commitment.assert_called_once_with(adobe_customer)


@freeze_time("2024-01-01")
def test_validate_sku_availability_with_commited_3yc_continues_validation(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    # Mock 3YC commitment that expires in less than 365 days
    commitment = {
        "startDate": "2024-01-01",
        "endDate": "2024-06-01",  # Less than 365 days from 2024-01-01
        "status": ThreeYearCommitmentStatus.COMMITTED,
    }
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=commitment)
    mocked_get_adobe_product = mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        return_value=mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
    )
    mocked_get_prices = mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices_3yc",
        return_value={"65304578CA"},
    )
    lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    order = order_factory(lines=lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=lines,
        upsize_lines=[],
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
        market_segment=MARKET_SEGMENT_COMMERCIAL,
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    # Should continue with SKU validation
    mocked_get_adobe_product.assert_called_once_with("65304578CA", MARKET_SEGMENT_COMMERCIAL)
    mocked_get_prices.assert_called_once_with(
        "PRD-123", "USD", dt.date.fromisoformat(commitment["startDate"]), ["65304578CA"]
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


@freeze_time("2024-01-01")
def test_validate_sku_availability_with_expired_3yc_commitment_continues_validation(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    # Mock 3YC commitment that expires in less than 365 days
    commitment = {
        "startDate": "2024-01-01",
        "endDate": "2024-06-01",  # Less than 365 days from 2024-01-01
        "status": ThreeYearCommitmentStatus.EXPIRED,
    }
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=commitment)
    mocked_get_adobe_product = mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        return_value=mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
    )
    mocked_get_prices = mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices",
        return_value={"65304578CA"},
    )
    lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    order = order_factory(lines=lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=lines,
        upsize_lines=[],
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
        market_segment=MARKET_SEGMENT_COMMERCIAL,
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    # Should continue with SKU validation
    mocked_get_adobe_product.assert_called_once_with("65304578CA", MARKET_SEGMENT_COMMERCIAL)
    mocked_get_prices.assert_called_once_with("PRD-123", "USD", ["65304578CA"])
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_sku_availability_success_all_skus_available(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocked_get_3yc_commitment = mocker.patch(
        "adobe_vipm.flows.helpers.get_3yc_commitment", return_value=None
    )
    mocked_get_adobe_product = mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=[
            mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
            mocker.MagicMock(sku="77777777CA01A12", vendor_external_id="77777777CA"),
            mocker.MagicMock(sku="88888888CA01A12", vendor_external_id="88888888CA"),
        ],
    )
    mocked_get_skus_with_available_prices = mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices",
        return_value={
            "65304578CA",
            "77777777CA",
            "88888888CA",
        },
    )
    # Create order with mixed line types
    new_lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    upsize_lines = lines_factory(
        line_id=2,
        item_id=2,
        external_vendor_id="77777777CA",
        quantity=5,
    )
    downsize_lines = lines_factory(
        line_id=3,
        item_id=3,
        external_vendor_id="88888888CA",
        quantity=3,
    )
    order = order_factory(lines=new_lines + upsize_lines + downsize_lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=new_lines,
        upsize_lines=upsize_lines,
        downsize_lines=downsize_lines,
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_get_3yc_commitment.assert_called_once_with(adobe_customer)
    assert mocked_get_adobe_product.call_count == 3
    mocked_get_skus_with_available_prices.assert_called_once_with(
        "PRD-123", "USD", ["65304578CA", "77777777CA", "88888888CA"]
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)
    assert context.validation_succeeded is True


def test_validate_sku_availability_missing_skus_validation_mode(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=None)
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=[
            mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
            mocker.MagicMock(sku="77777777CA01A12", vendor_external_id="77777777CA"),
        ],
    )
    mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices",
        return_value={"65304578CA01A12"},
    )
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.set_order_error")
    new_lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    upsize_lines = lines_factory(
        line_id=2,
        item_id=2,
        external_vendor_id="77777777CA",
        quantity=5,
    )
    order = order_factory(lines=new_lines + upsize_lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=new_lines,
        upsize_lines=upsize_lines,
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    assert context.validation_succeeded is False
    mocked_set_order_error.assert_called_once()


def test_validate_sku_availability_missing_skus_validation_mode_false(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=None)
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=[
            mocker.MagicMock(sku="65304578CA01A12", vendor_external_id="65304578CA"),
            mocker.MagicMock(sku="77777777CA01A12", vendor_external_id="77777777CA"),
        ],
    )
    mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices",
        return_value={"65304578CA"},
    )
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.switch_order_to_failed")
    new_lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    upsize_lines = lines_factory(
        line_id=2,
        item_id=2,
        external_vendor_id="77777777CA",
        quantity=5,
    )
    order = order_factory(lines=new_lines + upsize_lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=new_lines,
        upsize_lines=upsize_lines,
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    assert context.validation_succeeded is False
    mocked_set_order_error.assert_called_once()


def test_validate_sku_availability_empty_sku_lists(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=None)
    mocked_get_prices = mocker.patch(
        "adobe_vipm.flows.helpers.get_skus_with_available_prices", return_value={}
    )
    order = order_factory(lines=[])
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=[],
        upsize_lines=[],
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_called_once_with(mock_mpt_client, context)
    mocked_get_prices.assert_called_once_with("PRD-123", "USD", [])


def test_validate_sku_availability_missing_skus_mapping(
    mocker,
    order_factory,
    adobe_customer_factory,
    lines_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocker.patch("adobe_vipm.flows.helpers.get_3yc_commitment", return_value=None)
    mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_product_by_marketplace_sku",
        side_effect=AdobeProductNotFoundError("Adobe product not found for SKU: 65304578CA"),
    )
    mocked_set_order_error = mocker.patch("adobe_vipm.flows.helpers.manage_order_error")
    new_lines = lines_factory(
        line_id=1,
        item_id=1,
        external_vendor_id="65304578CA",
        quantity=10,
    )
    upsize_lines = lines_factory(
        line_id=2,
        item_id=2,
        external_vendor_id="77777777CA",
        quantity=5,
    )
    order = order_factory(lines=new_lines + upsize_lines)
    adobe_customer = adobe_customer_factory()
    context = Context(
        order=order,
        adobe_customer=adobe_customer,
        new_lines=new_lines,
        upsize_lines=upsize_lines,
        downsize_lines=[],
        product_id="PRD-123",
        currency="USD",
    )
    step = ValidateSkuAvailability(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_next_step.assert_not_called()
    assert context.validation_succeeded is False
    mocked_set_order_error.assert_called_once()


def test_validate_government_transfer_skips_when_not_government_segment(
    mocker,
    order_factory,
    mock_next_step,
    mock_mpt_client,
):
    mocked_get_market_segment = mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value="COMMERCIAL"
    )
    order = order_factory()
    context = Context(
        order=order,
        order_id="order-id",
        authorization_id="AUT-1234-4567",
    )
    step = ValidateGovernmentTransfer(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_get_market_segment.assert_called_once_with(order["product"]["id"])
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_government_transfer_success_when_validation_passes(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    mocked_get_market_segment = mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value=MARKET_SEGMENT_GOVERNMENT
    )
    mocked_get_adobe_client = mocker.patch(
        "adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client
    )
    mocked_validate_government_lga_data = mocker.patch(
        "adobe_vipm.flows.helpers.validate_government_lga_data",
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory()
    context = Context(
        order=order,
        order_id="order-id",
        authorization_id="AUT-1234-4567",
    )
    context.customer_id = "customer-id"
    step = ValidateGovernmentTransfer(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_get_market_segment.assert_called_once_with(order["product"]["id"])
    mocked_get_adobe_client.assert_called_once()
    mock_adobe_client.get_customer.assert_called_once_with(
        context.authorization_id, context.customer_id
    )
    mocked_validate_government_lga_data.assert_called_once_with(order, adobe_customer)
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_validate_government_transfer_government_lga_error_fulfillment_mode(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value=MARKET_SEGMENT_GOVERNMENT
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_validate_government_lga_data = mocker.patch(
        "adobe_vipm.flows.helpers.validate_government_lga_data",
        side_effect=GovernmentLGANotValidOrderError(),
    )
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed",
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory()
    context = Context(
        order=order,
        order_id="order-id",
        authorization_id="AUT-1234-4567",
    )
    context.customer_id = "customer-id"
    step = ValidateGovernmentTransfer(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_validate_government_lga_data.assert_called_once_with(order, adobe_customer)
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client, context.order, ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA.to_dict()
    )
    mock_next_step.assert_not_called()


def test_validate_government_transfer_government_lga_error_validation_mode(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value=MARKET_SEGMENT_GOVERNMENT
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_validate_government_lga_data = mocker.patch(
        "adobe_vipm.flows.helpers.validate_government_lga_data",
        side_effect=GovernmentLGANotValidOrderError(),
    )
    mocked_set_ordering_parameter_error = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.set_ordering_parameter_error",
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory()
    context = Context(
        order=order,
        order_id="order-id",
        authorization_id="AUT-1234-4567",
    )
    context.customer_id = "customer-id"
    step = ValidateGovernmentTransfer(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_validate_government_lga_data.assert_called_once_with(order, adobe_customer)
    mocked_set_ordering_parameter_error.assert_called_once_with(
        order,
        Param.MEMBERSHIP_ID,
        ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA.to_dict(),
    )
    assert context.validation_succeeded is False
    mock_next_step.assert_not_called()


def test_validate_government_transfer_government_error_fulfillment_mode(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value=MARKET_SEGMENT_GOVERNMENT
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_validate_government_lga_data = mocker.patch(
        "adobe_vipm.flows.helpers.validate_government_lga_data",
        side_effect=GovernmentNotValidOrderError(),
    )
    mocked_switch_order_to_failed = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.switch_order_to_failed",
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory()
    context = Context(order=order, order_id="order-id", authorization_id="AUT-1234-4567")
    context.customer_id = "customer-id"
    step = ValidateGovernmentTransfer(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_validate_government_lga_data.assert_called_once_with(order, adobe_customer)
    mocked_switch_order_to_failed.assert_called_once_with(
        mock_mpt_client,
        context.order,
        ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA.to_dict(),
    )
    mock_next_step.assert_not_called()


def test_validate_government_transfer_government_error_validation_mode(
    mocker,
    order_factory,
    adobe_customer_factory,
    mock_next_step,
    mock_mpt_client,
    mock_adobe_client,
):
    mocker.patch(
        "adobe_vipm.flows.helpers.get_market_segment", return_value=MARKET_SEGMENT_GOVERNMENT
    )
    mocker.patch("adobe_vipm.flows.helpers.get_adobe_client", return_value=mock_adobe_client)
    mocked_validate_government_lga_data = mocker.patch(
        "adobe_vipm.flows.helpers.validate_government_lga_data",
        side_effect=GovernmentNotValidOrderError(),
    )
    mocked_set_ordering_parameter_error = mocker.patch(
        "adobe_vipm.flows.fulfillment.shared.set_ordering_parameter_error",
    )
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    order = order_factory()
    context = Context(order=order, order_id="order-id", authorization_id="AUT-1234-4567")
    context.customer_id = "customer-id"
    step = ValidateGovernmentTransfer(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    mocked_validate_government_lga_data.assert_called_once_with(order, adobe_customer)
    mocked_set_ordering_parameter_error.assert_called_once_with(
        order,
        Param.MEMBERSHIP_ID,
        ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA.to_dict(),
    )
    assert context.validation_succeeded is False
    mock_next_step.assert_not_called()


def _late_renewal_context(order, *, excess_qty=0, renewal_unit_price=749.16, preview=None):
    info = {
        "line": order["lines"][0],
        "adobe_subscription_id": "a-sub-id",
        "offer_id": "65304578CA01A12",
        "renewal_qty": 5,
        "excess_qty": excess_qty,
    }
    if renewal_unit_price is not None:
        info["renewal_unit_price"] = renewal_unit_price
    return Context(
        order=order,
        order_id=order["id"],
        adobe_preview_order=preview,
        manual_renewal_lines={"65304578CA": info},
    )


def test_update_prices_step_prices_late_renewal_line(
    mock_mpt_client, mock_next_step, mock_update_order, order_factory, lines_factory
):
    order = order_factory(lines=lines_factory(quantity=5, unit_purchase_price=1000.0))
    context = _late_renewal_context(order)
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    line = context.order["lines"][0]
    assert line["price"]["unitPP"] == pytest.approx(749.16)
    assert line["item"]["externalIds"]["vendor"] == "65304578CA"
    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[{"id": line["id"], "price": {"unitPP": 749.16}}],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_blends_late_renewal_excess(  # noqa: WPS211
    mock_mpt_client,
    mock_next_step,
    mock_update_order,
    order_factory,
    lines_factory,
    adobe_order_factory,
    adobe_items_factory,
    adobe_pricing_factory,
):
    order = order_factory(lines=lines_factory(quantity=10, unit_purchase_price=1000.0))
    preview = adobe_order_factory(
        order_type=ORDER_TYPE_PREVIEW,
        items=adobe_items_factory(quantity=5, pricing=adobe_pricing_factory()),
    )
    context = _late_renewal_context(order, excess_qty=5, preview=preview)
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_called_once_with(
        mock_mpt_client,
        context.order_id,
        lines=[{"id": order["lines"][0]["id"], "price": {"unitPP": 799.16}}],
    )
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_late_renewal_excess_without_new_price(
    mock_mpt_client, mock_next_step, mock_update_order, order_factory, lines_factory
):
    order = order_factory(lines=lines_factory(quantity=10, unit_purchase_price=799.16))
    context = _late_renewal_context(order, excess_qty=5)
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    assert context.order["lines"][0]["price"]["unitPP"] == pytest.approx(799.16)
    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_late_renewal_without_renewal_price(
    mock_mpt_client, mock_next_step, mock_update_order, order_factory, lines_factory
):
    order = order_factory(lines=lines_factory(quantity=5, unit_purchase_price=1000.0))
    context = _late_renewal_context(order, renewal_unit_price=None)
    step = UpdatePrices(is_validation=False)

    step(mock_mpt_client, context, mock_next_step)  # act

    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_late_renewal_validation_only(
    mock_mpt_client, mock_next_step, mock_update_order, order_factory, lines_factory
):
    order = order_factory(lines=lines_factory(quantity=5, unit_purchase_price=1000.0))
    line_id = order["lines"][0]["id"]
    context = _late_renewal_context(order)
    step = UpdatePrices(is_validation=True)

    step(mock_mpt_client, context, mock_next_step)  # act

    assert context.order["lines"] == [{"id": line_id, "price": {"unitPP": 749.16}}]
    mock_update_order.assert_not_called()
    mock_next_step.assert_called_once_with(mock_mpt_client, context)


def test_update_prices_step_logs_price_sources(  # noqa: WPS211
    mock_mpt_client,
    mock_next_step,
    mock_update_order,
    order_factory,
    lines_factory,
    adobe_order_factory,
    adobe_items_factory,
    adobe_pricing_factory,
    caplog,
):
    renewal_line = lines_factory(quantity=10, unit_purchase_price=1000.0)[0]
    other_line = lines_factory(
        line_id=2, item_id=2, external_vendor_id="65322572CA", unit_purchase_price=500.0
    )[0]
    order = order_factory(lines=[renewal_line, other_line])
    preview = adobe_order_factory(
        order_type=ORDER_TYPE_PREVIEW,
        items=adobe_items_factory(quantity=5, pricing=adobe_pricing_factory()),
    )
    context = _late_renewal_context(order, excess_qty=5, preview=preview)
    context.manual_renewal_lines["65304578CA"]["flex_discount_code"] = "BONUS_10"
    step = UpdatePrices(is_validation=False)

    with caplog.at_level("INFO"):
        step(mock_mpt_client, context, mock_next_step)  # act

    assert (
        f"price of line {renewal_line['id']} (sku 65304578CA, quantity 10) updated from "
        "1000.0 to 799.16, from blend of PREVIEW_RENEWAL subscription a-sub-id offer "
        "65304578CA01A12 quantity 5 at 749.16 (flex discount BONUS_10) and PREVIEW line 1 "
        "offer 65304578CA01A12 quantity 5 at 849.16 (flex discount none)"
    ) in caplog.text
    assert (
        f"price of line {other_line['id']} (sku 65322572CA, quantity 170) unchanged at 500.0: "
        "no preview prices it"
    ) in caplog.text

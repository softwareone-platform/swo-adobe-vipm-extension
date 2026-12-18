import json
import logging
from unittest import mock

import pytest
import requests
from freezegun import freeze_time

from adobe_vipm.adobe import constants
from adobe_vipm.adobe.constants import (
    AdobeDeploymentStatus,
    AdobeErrorCode,
    AdobeSubscriptionStatus,
)
from adobe_vipm.adobe.errors import AdobeAPIError, AuthorizationNotFoundError
from adobe_vipm.airtable.models import AirTableBaseInfo, get_gc_agreement_deployment_model
from adobe_vipm.flows.constants import (
    TEMPLATE_ASSET_DEFAULT,
    TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE,
    TEMPLATE_SUBSCRIPTION_TERMINATION,
    AgreementStatus,
    ItemTermsModel,
    Param,
    SubscriptionStatus,
)
from adobe_vipm.flows.errors import MPTAPIError
from adobe_vipm.flows.sync.agreement import (
    AgreementSyncer,
    get_customer_or_process_lost_customer,
    sync_agreement,
    sync_agreements_by_3yc_end_date,
    sync_agreements_by_3yc_enroll_status,
    sync_agreements_by_agreement_ids,
    sync_agreements_by_coterm_date,
    sync_agreements_by_renewal_date,
    sync_all_agreements,
)
from adobe_vipm.flows.sync.price_manager import PriceManager
from adobe_vipm.flows.sync.subscription import SubscriptionSyncer


def test_agreement_syncer_sync_dry_run(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_subscription_factory,
    items_factory,
    mock_agreement,
    mock_get_agreement,
    mock_get_agreements_by_customer_deployments,
    mock_get_prices_for_skus,
    mock_get_product_items_by_skus,
    mock_mpt_create_asset,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_terminate_subscription,
    mock_mpt_update_agreement,
    mock_mpt_update_asset,
    mock_get_gc_agreement_deployments_by_main_agreement,
    caplog,
):
    mock_customer = adobe_customer_factory(global_sales_enabled=True)
    mock_subscriptions = [
        adobe_subscription_factory(
            subscription_id=mock_agreement["subscriptions"][0]["externalIds"]["vendor"]
        ),
        adobe_subscription_factory(subscription_id="missing-sub-usd"),
        adobe_subscription_factory(subscription_id="missing-sub-eur", currency_code="EUR"),
        adobe_subscription_factory(subscription_id="missing-asset", offer_id="99999999CA01A12"),
    ]
    mock_get_agreement.return_value = mock_agreement
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 1234.55, "99999999CA01A12": 987.54}
    mock_get_product_items_by_skus.return_value = [
        items_factory()[0],
        items_factory(
            external_vendor_id="99999999CA",
            term_model=ItemTermsModel.ONE_TIME,
            term_period=ItemTermsModel.ONE_TIME,
        )[0],
    ]
    mock_get_template_data_by_adobe_subscription.return_value = None
    mock_mpt_get_agreement_subscription.return_value = mock_agreement["subscriptions"][0]
    mock_mpt_get_asset_template_by_name.return_value = None

    AgreementSyncer(
        mock_mpt_client,
        mock_adobe_client,
        mock_agreement,
        mock_customer,
        mock_subscriptions,
        dry_run=True,
    ).sync(sync_prices=True)  # act

    mock_get_product_items_by_skus.assert_called_once()
    mock_adobe_client.update_subscription.assert_not_called()
    assert "Dry run mode: skipping update adobe subscription missing-sub-eur" in caplog.text
    mock_mpt_create_agreement_subscription.assert_not_called()
    assert (
        "Dry run mode: skipping subscription creation for agreement AGR-2119-4550-8674-5962"
        in caplog.text
    )
    mock_mpt_create_asset.assert_not_called()
    assert (
        "Dry run mode: skipping create mpt asset for agreement AGR-2119-4550-8674-5962"
        in caplog.text
    )
    mock_mpt_update_asset.assert_not_called()
    mock_mpt_terminate_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()
    assert "Dry run mode: skipping update for agreement AGR-2119-4550-8674-5962" in caplog.text
    assert (
        "Dry run mode: skipping update agreement last sync date AGR-2119-4550-8674-5962"
        in caplog.text
    )
    assert "Dry run mode: skipping update agreement gc_3yc AGR-2119-4550-8674-5962" in caplog.text
    assert (
        "Dry run mode: skipping update agreement subscription SUB-1000-2000-3000 with: "
        in caplog.text
    )


@freeze_time("2025-06-23")
def test_sync_agreement_prices(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_adobe_client,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_mpt_client,
    mock_mpt_update_agreement,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
    mock_add_missing_subscriptions_and_assets,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11),
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0001"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1234-5678",
                "status": "Terminated",
                "item": {"id": "ITM-0000-0001-0002"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1000-2000-5000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0003"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
        ],
    )
    mocked_agreement_syncer._agreement = agreement
    mpt_subscription = subscriptions_factory()[0]
    another_mpt_subscription = subscriptions_factory(
        adobe_sku="77777777CA01A12",
        adobe_subscription_id="b-sub-id",
        subscription_id="SUB-1000-2000-5000",
    )[0]
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription, another_adobe_subscription]
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [adobe_subscription, another_adobe_subscription]
    }
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_mpt_get_agreement_subscription.side_effect = [mpt_subscription, another_mpt_subscription]
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[
            {"65304578CA01A12": 1234.55, "77777777CA01A12": 20.22},
            {"65304578CA01A12": 1234.55, "77777777CA01A12": 20.22},
        ],
    )
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_get_agreement_subscription.assert_has_calls([
        mocker.call(mock_mpt_client, mpt_subscription["id"]),
        mocker.call(mock_mpt_client, another_mpt_subscription["id"]),
    ])
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            mpt_subscription["id"],
            lines=[
                {"id": "ALI-2119-4550-8674-5962-0001", "price": {"unitPP": 1234.55}, "quantity": 10}
            ],
            parameters={
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65304578CA01A12"},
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
                        "externalId": "renewalDate",
                        "value": adobe_subscription["renewalDate"],
                    },
                    {"externalId": "lastSyncDate", "value": "2025-06-23"},
                ]
            },
            commitmentDate=adobe_subscription["renewalDate"],
            autoRenew=adobe_subscription["autoRenewal"]["enabled"],
            template={"id": "TPL-1234", "name": "Renewing"},
        ),
        mocker.call(
            mock_mpt_client,
            another_mpt_subscription["id"],
            lines=[
                {"id": "ALI-2119-4550-8674-5962-0001", "price": {"unitPP": 20.22}, "quantity": 15}
            ],
            parameters={
                "fulfillment": [
                    {
                        "externalId": "adobeSKU",
                        "value": "77777777CA01A12",
                    },
                    {
                        "externalId": Param.CURRENT_QUANTITY.value,
                        "value": str(another_adobe_subscription[Param.CURRENT_QUANTITY.value]),
                    },
                    {
                        "externalId": Param.RENEWAL_QUANTITY.value,
                        "value": str(
                            another_adobe_subscription["autoRenewal"][Param.RENEWAL_QUANTITY.value]
                        ),
                    },
                    {
                        "externalId": "renewalDate",
                        "value": another_adobe_subscription["renewalDate"],
                    },
                    {"externalId": "lastSyncDate", "value": "2025-06-23"},
                ]
            },
            commitmentDate=another_adobe_subscription["renewalDate"],
            autoRenew=another_adobe_subscription["autoRenewal"]["enabled"],
            template={"id": "TPL-1234", "name": "Renewing"},
        ),
    ])
    expected_lines = lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22)
    mock_mpt_update_agreement.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-23"}]},
        ),
    ])


@freeze_time("2025-06-23")
def test_sync_agreement_update_agreement(
    mock_mpt_client, mocked_agreement_syncer, mock_get_agreement, mock_get_prices_for_skus
):
    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_get_agreement.assert_called_once_with(
        mock_mpt_client, mocked_agreement_syncer._agreement["id"]
    )


@freeze_time("2025-06-23")
def test_sync_agreement_update_agreement_education(
    mock_mpt_client,
    mocked_agreement_syncer,
    mock_get_agreement,
    mock_get_prices_for_skus,
    mock_mpt_update_agreement,
):
    mocked_agreement_syncer._agreement["product"]["id"] = "PRD-4444-4444"
    mocked_agreement_syncer._adobe_customer["companyProfile"]["marketSubSegments"] = [
        "EDU_1",
        "EDU_2",
    ]

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_update_agreement.assert_has_calls([
        mock.call(
            mock_mpt_client,
            mocked_agreement_syncer._agreement["id"],
            lines=[],
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mock.call(
            mock_mpt_client,
            mocked_agreement_syncer._agreement["id"],
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2024-01-23"},
                    {"externalId": "educationSubSegment", "value": "EDU_1,EDU_2"},
                ],
            },
            lines=[],
        ),
        mock.call(
            mock_mpt_client,
            mocked_agreement_syncer._agreement["id"],
            lines=[],
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mock.call(
            mock_mpt_client,
            mocked_agreement_syncer._agreement["id"],
            parameters={
                "fulfillment": [
                    {"externalId": "lastSyncDate", "value": "2025-06-23"},
                ],
            },
        ),
    ])


@freeze_time("2025-06-23")
def test_sync_agreement_not_prices(
    lines_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_get_template_data_by_adobe_subscription,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mocked_agreement_syncer,
    mock_get_product_items_by_skus,
):
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 1234.55}
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }
    agreement = agreement_factory(
        subscriptions=subscriptions_factory(
            adobe_subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA", lines=lines_factory()
        )
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(
                subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA",
                offer_id="65304578CA01A12",
                used_quantity=6,
            )
        ]
    }
    mock_mpt_get_agreement_subscription.return_value = agreement["subscriptions"][0]
    mocked_agreement_syncer._agreement = agreement

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_mpt_update_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        "SUB-1000-2000-3000",
        autoRenew=True,
        commitmentDate="2026-10-11",
        lines=[{"id": "ALI-2119-4550-8674-5962-0001", "quantity": 10}],
        parameters={
            "fulfillment": [
                {"externalId": "adobeSKU", "value": "65304578CA01A12"},
                {"externalId": "currentQuantity", "value": "10"},
                {"externalId": "renewalQuantity", "value": "10"},
                {"externalId": "renewalDate", "value": "2026-10-11"},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ],
        },
        template={"id": "TPL-1234", "name": "Renewing"},
    )


@pytest.mark.parametrize(
    ("agreement_status"),
    [
        AgreementStatus.TERMINATED,
        AgreementStatus.ACTIVE,
    ],
)
def test_process_orphaned_deployment_subscriptions_status(
    agreement_status,
    mock_adobe_client,
    agreement_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    fulfillment_parameters_factory,
    mock_get_prices_for_skus,
    mock_check_update_airtable_missing_deployments,
    mocked_agreement_syncer,
    adobe_subscription_factory,
    adobe_customer_factory,
):
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreement = agreement_factory(
        assets=[],
        status=agreement_status,
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id="deployment_id"
        ),
    )
    mock_get_agreements_by_customer_deployments.return_value = [deployment_agreement]
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="specific_subscription_id", deployment_id="deployment-id"
        ),
        adobe_subscription_factory(
            subscription_id="subscription_id",
            deployment_id="deployment-id",
            autorenewal_enabled=False,
        ),
    ]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_adobe_client.update_subscription.assert_called_once_with(
        "AUT-1234-5678", "a-client-id", "specific_subscription_id", auto_renewal=False
    )


def test_sync_agreement_prices_dry_run(
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_adobe_client,
    mock_mpt_client,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_mpt_update_agreement,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    mock_get_template_data_by_adobe_subscription,
):
    mocked_agreement_syncer._agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11)
    )
    mpt_subscription = subscriptions_factory()[0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[{"65327701CA01A12": 1234.55}, {"77777777CA01A12": 20.22}],
    )
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Expired",
    }
    mocked_agreement_syncer._dry_run = True

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_mpt_update_agreement_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()
    mock_get_template_data_by_adobe_subscription.assert_called_once()


def test_sync_agreement_lines_missing_prices_airtable_found_mpt(
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_mpt_client,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    mock_get_template_data_by_adobe_subscription,
    mock_notify_missing_prices,
    mock_mpt_get_item_prices_by_pricelist_id,
    mock_get_adobe_product_by_marketplace_sku,
):
    mocked_agreement_syncer._agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11)
    )
    mpt_subscription = subscriptions_factory()[0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[{"65327701CA01A12": 1234.55}, {}],
    )
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Expired",
    }
    mocked_agreement_syncer._dry_run = True
    mock_mpt_get_item_prices_by_pricelist_id.return_value = [
        {
            "id": "PRI-6095-3767-0001-0337",
            "name": "PRI-6095-3767-0001-0337",
            "unitPP": 49.92000,
            "unitLP": 52.13000,
        }
    ]

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_notify_missing_prices.assert_called_once_with(
        "AGR-2119-4550-8674-5962",
        ["77777777CA01A12"],
        "PRD-1111-1111",
        "USD",
        None,
    )
    mock_mpt_update_agreement_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()
    mock_get_template_data_by_adobe_subscription.assert_called_once()


def test_sync_agreement_lines_missing_prices_airtable_and_mpt(
    mock_get_product_onetime_items_by_ids,
    mocker,
    mock_adobe_client,
    mock_mpt_client,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_mpt_update_agreement,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    mock_get_template_data_by_adobe_subscription,
    mock_notify_missing_prices,
    mock_mpt_get_item_prices_by_pricelist_id,
):
    mocked_agreement_syncer._agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11)
    )
    mpt_subscription = subscriptions_factory()[0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[{"65327701CA01A12": 1234.55}, {}],
    )
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Expired",
    }
    mocked_agreement_syncer._dry_run = True
    mock_mpt_get_item_prices_by_pricelist_id.return_value = []

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_notify_missing_prices.assert_called_once_with(
        "AGR-2119-4550-8674-5962",
        ["77777777CA01A12"],
        "PRD-1111-1111",
        "USD",
        None,
    )
    mock_mpt_update_agreement_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()
    mock_get_template_data_by_adobe_subscription.assert_called_once()


def test_sync_agreement_prices_exception(
    mocker,
    mock_adobe_client,
    mock_mpt_client,
    agreement_factory,
    subscriptions_factory,
    adobe_api_error_factory,
    adobe_customer_factory,
    caplog,
    mock_mpt_update_agreement,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    lines_factory,
    adobe_subscription_factory,
    mocked_agreement_syncer,
    mock_mpt_get_template_by_name,
    mock_notify_agreement_unhandled_exception_in_teams,
):
    mpt_subscriptions = subscriptions_factory(
        adobe_subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA",
        lines=lines_factory(),
    )
    agreement = agreement_factory(subscriptions=mpt_subscriptions)
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription_factory(
                subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA",
                offer_id="65304578CA01A12",
                used_quantity=6,
            )
        ]
    }
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Expired"}
    mock_mpt_update_agreement_subscription.side_effect = AdobeAPIError(
        400, adobe_api_error_factory(code="9999", message="Error from Adobe.")
    )
    mpt_subscription = mpt_subscriptions[0]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription

    with caplog.at_level(logging.ERROR):
        mocked_agreement_syncer.sync(sync_prices=True)  # act

    assert f"Error synchronizing agreement {agreement['id']}" in caplog.text
    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_mpt_update_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        "SUB-1234-5678",
        template={"id": "TPL-1234", "name": "Expired"},
    )
    mock_mpt_update_agreement.assert_called_once_with(
        mock_mpt_client,
        agreement["id"],
        lines=[],
        parameters={
            "fulfillment": [
                {"externalId": "lmID", "value": None},
                {"externalId": "lmName", "value": None},
                {"externalId": "lmType", "value": None},
                {"externalId": "lmRole", "value": None},
                {"externalId": "lmCreated", "value": None},
            ]
        },
    )
    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once_with(
        agreement["id"], mocker.ANY
    )


def test_sync_agreement_prices_skip_processing(
    mock_adobe_client,
    mock_mpt_client,
    agreement_factory,
    caplog,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mocked_agreement_syncer,
):
    agreement = agreement_factory(
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Updating",
            },
            {
                "id": "SUB-1234-5678",
                "status": "Terminating",
            },
        ],
    )
    mocked_agreement_syncer._agreement = agreement

    with caplog.at_level(logging.INFO):
        mocked_agreement_syncer.sync(sync_prices=False)  # act

    assert f"Agreement {agreement['id']} has processing subscriptions, skip it" in caplog.text
    mock_mpt_update_agreement.assert_not_called()


# ???: (tests below) why are we testing the sync_agreement method in this file instead of
# flows -> sync -> test_helper


@freeze_time("2024-11-09 12:30:00")
def test_sync_agreement_prices_with_3yc(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_adobe_client,
    mock_mpt_client,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement,
    mock_mpt_get_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11)
    )
    mock_mpt_get_agreement.return_value = agreement
    adobe_subscription = adobe_subscription_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04",
        commitment=adobe_commitment_factory(licenses=9, consumables=1220),
        recommitment_request=adobe_commitment_factory(status="ACCEPTED"),
    )
    mpt_subscription = subscriptions_factory()[0]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_3yc_skus",
        side_effect=[{"65304578CA01A12": 1234.55}, {"77777777CA01A12": 20.22}],
    )
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Terminated"}
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            "SUB-1234-5678",
            template={"id": "TPL-1234", "name": TEMPLATE_SUBSCRIPTION_TERMINATION},
        ),
        mocker.call(
            mock_mpt_client,
            mpt_subscription["id"],
            lines=[
                {"id": "ALI-2119-4550-8674-5962-0001", "price": {"unitPP": 1234.55}, "quantity": 10}
            ],
            parameters={
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65304578CA01A12"},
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
                        "externalId": "renewalDate",
                        "value": adobe_subscription["renewalDate"],
                    },
                    {"externalId": "lastSyncDate", "value": "2024-11-09"},
                ]
            },
            commitmentDate=adobe_subscription["renewalDate"],
            autoRenew=adobe_subscription["autoRenewal"]["enabled"],
            template={"id": "TPL-1234", "name": TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE},
        ),
    ])
    expected_lines = lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22)
    assert mock_mpt_update_agreement.call_args_list == [
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": "COMMITTED"},
                    {"externalId": "3YCStartDate", "value": "2024-01-01"},
                    {"externalId": "3YCEndDate", "value": "2025-01-01"},
                    {"externalId": "3YCMinLicenses", "value": "9"},
                    {"externalId": "3YCMinConsumables", "value": "1220"},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": "ACCEPTED"},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": "2024-01-01"},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": "2025-01-01"},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2024-11-09"}]},
        ),
    ]
    mock_mpt_get_template_by_name.assert_called_once_with(
        mock_mpt_client, "PRD-1111-1111", TEMPLATE_SUBSCRIPTION_TERMINATION
    )
    mock_get_template_data_by_adobe_subscription.assert_called_once_with(
        adobe_subscription, "PRD-1111-1111"
    )


@freeze_time("2024-11-09 12:30:00")
def test_sync_agreement_prices_large_government_agency(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_adobe_client,
    mock_mpt_client,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement,
    mock_mpt_get_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11)
    )
    agreement["product"]["id"] = "PRD-3333-3333"
    mock_mpt_get_agreement.return_value = agreement
    adobe_subscription = adobe_subscription_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04",
        commitment=adobe_commitment_factory(licenses=9, consumables=1220),
        recommitment_request=adobe_commitment_factory(status="ACCEPTED"),
    )
    mpt_subscription = subscriptions_factory()[0]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_3yc_skus",
        side_effect=[{"65304578CA01A12": 1234.55}, {"77777777CA01A12": 20.22}],
    )
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Terminated"}
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            "SUB-1234-5678",
            template={"id": "TPL-1234", "name": TEMPLATE_SUBSCRIPTION_TERMINATION},
        ),
        mocker.call(
            mock_mpt_client,
            mpt_subscription["id"],
            lines=[
                {"id": "ALI-2119-4550-8674-5962-0001", "price": {"unitPP": 1234.55}, "quantity": 10}
            ],
            parameters={
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65304578CA01A12"},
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
                        "externalId": "renewalDate",
                        "value": adobe_subscription["renewalDate"],
                    },
                    {"externalId": "lastSyncDate", "value": "2024-11-09"},
                ]
            },
            commitmentDate=adobe_subscription["renewalDate"],
            autoRenew=adobe_subscription["autoRenewal"]["enabled"],
            template={"id": "TPL-1234", "name": TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE},
        ),
    ])
    expected_lines = lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22)
    assert mock_mpt_update_agreement.call_args_list == [
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2024-11-09"}]},
        ),
    ]
    mock_mpt_get_template_by_name.assert_called_once_with(
        mock_mpt_client, "PRD-3333-3333", TEMPLATE_SUBSCRIPTION_TERMINATION
    )
    mock_get_template_data_by_adobe_subscription.assert_called_once_with(
        adobe_subscription, "PRD-3333-3333"
    )


def test_notify_if_3yc_commitment_expired_when_expired(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    adobe_commitment_factory,
    mock_mpt_get_agreement,
):
    fulfillment_params = fulfillment_parameters_factory(p3yc_enroll_status="COMMITTED")
    agreement = agreement_factory(fulfillment_parameters=fulfillment_params)
    mock_mpt_get_agreement.return_value = agreement
    adobe_subscription = adobe_subscription_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    commitment_info = adobe_commitment_factory(status=None)
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04",
        commitment=commitment_info,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[{"65304578CA01A12": 1234.55}, {"77777777CA01A12": 20.22}],
    )
    mock_send_notification = mocker.patch(
        "adobe_vipm.flows.sync.agreement.send_3yc_expiration_notification"
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    mock_send_notification.assert_called_once_with(
        mock_mpt_client, mocker.ANY, 0, "notification_3yc_expired"
    )


def test_notify_if_3yc_commitment_expired_when_not_commited(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    adobe_commitment_factory,
):
    fulfillment_params = fulfillment_parameters_factory(p3yc_enroll_status="NOT_COMMITTED")
    agreement = agreement_factory(fulfillment_parameters=fulfillment_params)
    adobe_subscription = adobe_subscription_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    commitment_info = adobe_commitment_factory(status=None)
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04",
        commitment=commitment_info,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[{"65304578CA01A12": 1234.55}, {"77777777CA01A12": 20.22}],
    )
    mock_send_notification = mocker.patch(
        "adobe_vipm.flows.sync.agreement.send_3yc_expiration_notification"
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    mock_send_notification.assert_not_called()


@freeze_time("2024-01-19")
def test_notify_if_3yc_commitment_expired_when_commitment_has_status(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    adobe_commitment_factory,
):
    fulfillment_params = fulfillment_parameters_factory(p3yc_enroll_status="COMMITTED")
    agreement = agreement_factory(fulfillment_parameters=fulfillment_params)
    adobe_subscription = adobe_subscription_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    commitment_info = adobe_commitment_factory(
        status="COMMITTED", start_date="2024-01-30", end_date="2025-01-01"
    )
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04",
        commitment=commitment_info,
    )
    mock_send_notification = mocker.patch(
        "adobe_vipm.flows.sync.agreement.send_3yc_expiration_notification"
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    mock_send_notification.assert_not_called()


@freeze_time("2025-06-19")
def test_sync_global_customer_parameter(
    mock_get_product_onetime_items_by_ids,
    mocker,
    lines_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    subscriptions_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_update_subscriptions,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_adobe_product_by_marketplace_sku,
    mock_get_agreements_by_customer_deployments,
    mock_check_update_airtable_missing_deployments,
    caplog,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22),
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0001"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1234-5678",
                "status": "Terminated",
                "item": {"id": "ITM-0000-0001-0002"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1000-2000-5000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0003"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
        ],
    )
    mock_mpt_get_agreement.return_value = agreement
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    adobe_deployment_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=20,
        renewal_quantity=20,
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            adobe_deployment_subscription,
            {**adobe_deployment_subscription, "subscriptionId": "d-sub-id"},
        ]
    }
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04", global_sales_enabled=True
    )
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreements = [
        agreement_factory(
            agreement_id="AGR-deployment-1",
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-1", deployments=""
            ),
            lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22),
        ),
        agreement_factory(
            agreement_id="AGR-deployment-2",
            status=AgreementStatus.TERMINATED,
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-2", deployments=""
            ),
        ),
    ]
    mock_get_agreements_by_customer_deployments.return_value = deployment_agreements
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 1234.55, "77777777CA01A12": 20.22}

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_add_missing_subscriptions_and_assets.assert_called_once()
    expected_lines = lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22)
    mock_mpt_update_agreement.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={
                "fulfillment": [
                    {"externalId": "globalCustomer", "value": ["Yes"]},
                    {"externalId": "deployments", "value": "deployment-id - DE"},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            deployment_agreements[0]["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            deployment_agreements[0]["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            deployment_agreements[0]["id"],
            parameters={
                "fulfillment": [
                    {
                        "id": "PAR-3528-2927",
                        "name": "3YC End Date",
                        "externalId": "3YCEndDate",
                        "type": "Date",
                        "value": "",
                    },
                    {
                        "id": "PAR-9876-5432",
                        "name": "3YC Enroll Status",
                        "externalId": "3YCEnrollStatus",
                        "type": "SingleLineText",
                        "value": "",
                    },
                    {
                        "id": "PAR-2266-4848",
                        "name": "3YC Start Date",
                        "externalId": "3YCStartDate",
                        "type": "Date",
                        "value": "",
                    },
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-19"}]},
        ),
    ])
    assert "Getting subscriptions for update for agreement AGR-deployment-1" in caplog.messages
    assert "Getting subscriptions for update for agreement AGR-deployment-2" not in caplog.messages


def test_sync_global_customer(
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_update_subscriptions,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    mock_check_update_airtable_missing_deployments,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    caplog,
):
    mocked_agreement_syncer._agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id=""
        ),
        assets=[],
    )
    mock_mpt_get_agreement_subscription.return_value = mocked_agreement_syncer._agreement[
        "subscriptions"
    ][0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    adobe_deployment_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=20,
        renewal_quantity=20,
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            adobe_deployment_subscription,
            {**adobe_deployment_subscription, "subscriptionId": "d-sub-id"},
        ]
    }
    deployment_agreements = [
        agreement_factory(
            agreement_id="AGR-deployment-1",
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-1", deployments=""
            ),
        ),
        agreement_factory(
            agreement_id="AGR-deployment-2",
            status=AgreementStatus.TERMINATED,
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-2", deployments=""
            ),
        ),
    ]
    mock_get_agreements_by_customer_deployments.return_value = deployment_agreements

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_add_missing_subscriptions_and_assets.assert_called_once()
    mock_mpt_update_agreement.assert_called()
    assert caplog.messages == [
        "Synchronizing agreement AGR-2119-4550-8674-5962",
        "Getting assets for update for agreement AGR-2119-4550-8674-5962",
        "Getting subscriptions for update for agreement AGR-2119-4550-8674-5962",
        "Agreement updated AGR-2119-4550-8674-5962",
        "Setting global customer for agreement AGR-2119-4550-8674-5962",
        "Setting deployments for agreement AGR-2119-4550-8674-5962",
        "Looking for orphaned deployment subscriptions in Adobe.",
        "Getting subscriptions for update for agreement AGR-deployment-1",
        "Agreement updated AGR-deployment-1",
        "Updating Last Sync Date for agreement AGR-2119-4550-8674-5962",
    ]


def test_sync_global_customer_dry(
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_update_subscriptions,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    mock_mpt_get_agreement_subscription,
    mock_get_gc_agreement_deployments_by_main_agreement,
    mock_get_transfer_by_authorization_membership_or_customer,
    mocked_agreement_syncer,
    caplog,
):
    mocked_agreement_syncer._dry_run = True
    mocked_agreement_syncer._agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id=""
        ),
        assets=[],
    )
    mock_mpt_get_agreement_subscription.return_value = mocked_agreement_syncer._agreement[
        "subscriptions"
    ][0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    adobe_deployment_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=20,
        renewal_quantity=20,
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            adobe_deployment_subscription,
            {**adobe_deployment_subscription, "subscriptionId": "d-sub-id"},
        ]
    }
    deployment_agreements = [
        agreement_factory(
            agreement_id="AGR-deployment-1",
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-1", deployments=""
            ),
        ),
        agreement_factory(
            agreement_id="AGR-deployment-2",
            status=AgreementStatus.TERMINATED,
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-2", deployments=""
            ),
        ),
    ]
    mock_get_agreements_by_customer_deployments.return_value = deployment_agreements

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_add_missing_subscriptions_and_assets.assert_called_once()
    mock_mpt_update_agreement.assert_not_called()
    assert "skipping update" in caplog.text


def test_sync_deployment_agreement(
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_update_subscriptions,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    mock_process_orphaned_deployment_subscriptions,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    caplog,
):
    mocked_agreement_syncer._agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id="deployment-1"
        )
    )
    mocked_agreement_syncer._agreement["assets"] = []
    mock_mpt_get_agreement_subscription.return_value = mocked_agreement_syncer._agreement[
        "subscriptions"
    ][0]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    adobe_deployment_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=20,
        renewal_quantity=20,
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            adobe_deployment_subscription,
            {**adobe_deployment_subscription, "subscriptionId": "d-sub-id"},
        ]
    }
    deployment_agreements = [
        agreement_factory(
            agreement_id="AGR-deployment-1",
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-1", deployments=""
            ),
        ),
    ]
    mock_get_agreements_by_customer_deployments.return_value = deployment_agreements

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_add_missing_subscriptions_and_assets.assert_called_once()
    mock_mpt_update_agreement.assert_called()
    mock_get_agreements_by_customer_deployments.assert_not_called()
    mock_process_orphaned_deployment_subscriptions.assert_not_called()
    assert caplog.messages == [
        "Synchronizing agreement AGR-2119-4550-8674-5962",
        "Getting assets for update for agreement AGR-2119-4550-8674-5962",
        "Getting subscriptions for update for agreement AGR-2119-4550-8674-5962",
        "Agreement updated AGR-2119-4550-8674-5962",
        "Setting global customer for agreement AGR-2119-4550-8674-5962",
        "Setting deployments for agreement AGR-2119-4550-8674-5962",
        "Updating Last Sync Date for agreement AGR-2119-4550-8674-5962",
    ]


def test_update_agreement_profile_parameters_with_address(
    mock_mpt_update_agreement,
    agreement_factory,
    fulfillment_parameters_factory,
    mocked_agreement_syncer,
):
    deployment_agreement = agreement_factory(
        agreement_id="AGR-deployment-1",
        fulfillment_parameters=fulfillment_parameters_factory(deployment_id="deployment-1"),
    )
    address_source = {
        "country": "DE",
        "region": "SN",
        "city": "Berlin",
        "addressLine1": "Marienallee 12",
        "postalCode": "01067",
    }

    mocked_agreement_syncer._update_agreement_profile_parameters(  # act
        deployment_agreement, address_source
    )

    mock_mpt_update_agreement.assert_called_once_with(
        mocked_agreement_syncer._mpt_client,
        deployment_agreement["id"],
        lines=deployment_agreement["lines"],
        parameters={
            "ordering": [
                {"externalId": "companyName", "value": "Migrated Company"},
                {
                    "externalId": "address",
                    "value": {
                        "country": "DE",
                        "state": "SN",
                        "city": "Berlin",
                        "addressLine1": "Marienallee 12",
                        "addressLine2": "",
                        "postCode": "01067",
                    },
                },
                {
                    "externalId": "contact",
                    "value": {
                        "firstName": "firstName",
                        "lastName": "lastName",
                        "email": "email",
                        "phone": {"prefix": "+1", "number": "8004449890"},
                    },
                },
            ]
        },
    )


def test_update_agreement_profile_parameters_no_address_source(
    mock_mpt_update_agreement,
    agreement_factory,
    fulfillment_parameters_factory,
    mocked_agreement_syncer,
):
    deployment_agreement = agreement_factory(
        agreement_id="AGR-deployment-1",
        fulfillment_parameters=fulfillment_parameters_factory(deployment_id="deployment-1"),
    )

    mocked_agreement_syncer._update_agreement_profile_parameters(  # act
        deployment_agreement, {}
    )

    mock_mpt_update_agreement.assert_called_once_with(
        mocked_agreement_syncer._mpt_client,
        deployment_agreement["id"],
        lines=deployment_agreement["lines"],
        parameters={
            "ordering": [
                {"externalId": "companyName", "value": "Migrated Company"},
                {
                    "externalId": "contact",
                    "value": {
                        "firstName": "firstName",
                        "lastName": "lastName",
                        "email": "email",
                        "phone": {"prefix": "+1", "number": "8004449890"},
                    },
                },
            ]
        },
    )


def test_resolve_contact_parameter_no_match_overwrites_with_first_contact(
    agreement_factory, mocked_agreement_syncer
):
    agreement = agreement_factory()
    company_profile = mocked_agreement_syncer._adobe_customer["companyProfile"]

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result == {
        "firstName": "firstName",
        "lastName": "lastName",
        "email": "email",
        "phone": {"prefix": "+1", "number": "8004449890"},
    }


def test_resolve_contact_parameter_match_updates_differing_names(
    agreement_factory, order_parameters_factory, mocked_agreement_syncer
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "Old",
                "lastName": "Name",
                "email": "email",
                "phone": {"prefix": "+1", "number": "5551234567"},
            }
        )
    )
    company_profile = mocked_agreement_syncer._adobe_customer["companyProfile"]

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result == {
        "firstName": "firstName",
        "lastName": "lastName",
        "email": "email",
        "phone": {"prefix": "+1", "number": "5551234567"},
    }


def test_resolve_contact_parameter_match_no_changes_returns_none(
    agreement_factory, order_parameters_factory, mocked_agreement_syncer
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "firstName",
                "lastName": "lastName",
                "email": "email",
                "phone": {"prefix": "+1", "number": "5551234567"},
            }
        )
    )
    company_profile = mocked_agreement_syncer._adobe_customer["companyProfile"]

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result is None


@pytest.fixture
def adobe_company_profile_with_contacts():
    return {
        "address": {"country": "DE"},
        "contacts": [
            {
                "firstName": "Other",
                "lastName": "Person",
                "email": "other.person@example.com",
                "phoneNumber": "+4915112345678",
            },
            {
                "firstName": "John",
                "lastName": "Smith",
                "email": "JOHN.SMITH@EXAMPLE.COM",
                "phoneNumber": "+4915187654321",
            },
        ],
    }


@pytest.mark.parametrize(
    ("first_name", "last_name"),
    [("John", "Smith"), ("JOHN", "smith")],
)
def test_resolve_contact_parameter_email_differs_only_in_case_takes_adobe_contact(
    agreement_factory,
    order_parameters_factory,
    mocked_agreement_syncer,
    adobe_company_profile_with_contacts,
    first_name,
    last_name,
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": first_name,
                "lastName": last_name,
                "email": "John.Smith@Example.com",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )

    result = mocked_agreement_syncer._resolve_contact_parameter(  # act
        agreement, adobe_company_profile_with_contacts
    )

    assert result == {
        "firstName": "John",
        "lastName": "Smith",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": {"prefix": "+49", "number": "15100000000"},
    }


def test_resolve_contact_parameter_name_differs_only_in_case_takes_adobe_names(
    agreement_factory,
    order_parameters_factory,
    mocked_agreement_syncer,
    adobe_company_profile_with_contacts,
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "john",
                "lastName": "SMITH",
                "email": "JOHN.SMITH@EXAMPLE.COM",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )

    result = mocked_agreement_syncer._resolve_contact_parameter(  # act
        agreement, adobe_company_profile_with_contacts
    )

    assert result == {
        "firstName": "John",
        "lastName": "Smith",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": {"prefix": "+49", "number": "15100000000"},
    }


def test_resolve_contact_parameter_contact_equal_to_adobe_returns_none(
    agreement_factory,
    order_parameters_factory,
    mocked_agreement_syncer,
    adobe_company_profile_with_contacts,
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "John",
                "lastName": "Smith",
                "email": "JOHN.SMITH@EXAMPLE.COM",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )

    result = mocked_agreement_syncer._resolve_contact_parameter(  # act
        agreement, adobe_company_profile_with_contacts
    )

    assert result is None


def test_resolve_contact_parameter_skips_adobe_contact_without_email(
    agreement_factory, order_parameters_factory, mocked_agreement_syncer
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "John",
                "lastName": "Smith",
                "email": "john.smith@example.com",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )
    company_profile = {
        "address": {"country": "DE"},
        "contacts": [
            {"firstName": "No", "lastName": "Email", "email": None},
            {"firstName": "John", "lastName": "Smith", "email": "JOHN.SMITH@EXAMPLE.COM"},
        ],
    }

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result == {
        "firstName": "John",
        "lastName": "Smith",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": {"prefix": "+49", "number": "15100000000"},
    }


def test_resolve_contact_parameter_email_with_surrounding_spaces_takes_adobe_contact(
    agreement_factory,
    order_parameters_factory,
    mocked_agreement_syncer,
    adobe_company_profile_with_contacts,
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "John",
                "lastName": "Smith",
                "email": " john.smith@example.com ",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )

    result = mocked_agreement_syncer._resolve_contact_parameter(  # act
        agreement, adobe_company_profile_with_contacts
    )

    assert result == {
        "firstName": "John",
        "lastName": "Smith",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": {"prefix": "+49", "number": "15100000000"},
    }


def test_resolve_contact_parameter_adobe_contact_without_names_takes_empty_names(
    agreement_factory, order_parameters_factory, mocked_agreement_syncer
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "John",
                "lastName": "Smith",
                "email": "john.smith@example.com",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )
    company_profile = {
        "address": {"country": "DE"},
        "contacts": [
            {"firstName": None, "lastName": None, "email": "JOHN.SMITH@EXAMPLE.COM"},
        ],
    }

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result == {
        "firstName": "",
        "lastName": "",
        "email": "JOHN.SMITH@EXAMPLE.COM",
        "phone": {"prefix": "+49", "number": "15100000000"},
    }


def test_resolve_contact_parameter_email_differing_beyond_case_falls_back_to_first_contact(
    agreement_factory, order_parameters_factory, mocked_agreement_syncer
):
    agreement = agreement_factory(
        ordering_parameters=order_parameters_factory(
            contact={
                "firstName": "Hans",
                "lastName": "Strauss",
                "email": "hans@straße.de",
                "phone": {"prefix": "+49", "number": "15100000000"},
            }
        )
    )
    company_profile = {
        "address": {"country": "DE"},
        "contacts": [
            {"firstName": "Other", "lastName": "Person", "email": "other.person@example.com"},
            {"firstName": "Hans", "lastName": "Strauss", "email": "HANS@STRASSE.DE"},
        ],
    }

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result == {
        "firstName": "Other",
        "lastName": "Person",
        "email": "other.person@example.com",
        "phone": None,
    }


def test_resolve_contact_parameter_no_contacts_returns_none(
    agreement_factory, mocked_agreement_syncer
):
    agreement = agreement_factory()
    company_profile = {"contacts": []}

    result = mocked_agreement_syncer._resolve_contact_parameter(agreement, company_profile)  # act

    assert result is None


@freeze_time("2025-06-19")
def test_sync_global_customer_parameter_dry_run(
    mock_get_product_onetime_items_by_ids,
    mocker,
    lines_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    subscriptions_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    mock_update_subscriptions,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_adobe_product_by_marketplace_sku,
    mock_get_agreements_by_customer_deployments,
    mock_check_update_airtable_missing_deployments,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22),
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0001"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1234-5678",
                "status": "Terminated",
                "item": {"id": "ITM-0000-0001-0002"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1000-2000-5000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0003"},
                "externalIds": {"vendor": "1e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
        ],
    )
    mock_mpt_get_agreement.return_value = agreement
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    adobe_deployment_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=20,
        renewal_quantity=20,
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            adobe_deployment_subscription,
            {**adobe_deployment_subscription, "subscriptionId": "d-sub-id"},
        ]
    }
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        coterm_date="2025-04-04", global_sales_enabled=True
    )
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreements = [
        agreement_factory(
            fulfillment_parameters=fulfillment_parameters_factory(
                global_customer="", deployment_id="deployment-1", deployments=""
            ),
            lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22),
        )
    ]
    mock_get_agreements_by_customer_deployments.return_value = deployment_agreements
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 1234.55, "77777777CA01A12": 20.22}

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=True, sync_prices=True
    )  # act

    mock_add_missing_subscriptions_and_assets.assert_called_once()
    mock_mpt_update_agreement.assert_not_called()


@freeze_time("2025-06-30")
def test_sync_global_customer_update_not_required(
    mocker,
    mock_mpt_client,
    agreement_factory,
    mock_adobe_client,
    mock_mpt_update_agreement,
    adobe_customer_factory,
    mock_split_subscriptions_for_sync,
    mock_get_agreements_by_customer_deployments,
    mock_check_update_airtable_missing_deployments,
    mock_get_prices_for_skus,
    mock_mpt_get_agreement,
):
    mock_split_subscriptions_for_sync.return_value = ([], [])
    mock_get_agreements_by_customer_deployments.return_value = []
    agreement = agreement_factory(
        fulfillment_parameters=[
            {"externalId": "customerId", "value": "a-client-id"},
            {"externalId": "globalCustomer", "value": ["Yes"]},
            {"externalId": "deployments", "value": "deployment-id - DE"},
            {"externalId": "deploymentId", "value": "deployment-id"},
        ],
        subscriptions=[],
    )
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(global_sales_enabled=True)
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_mpt_update_agreement.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2024-01-23"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-30"}]},
        ),
    ])
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()


@freeze_time("2025-06-30")
def test_sync_global_customer_no_active_deployments(
    mocker,
    mock_mpt_client,
    agreement_factory,
    mock_adobe_client,
    mock_mpt_update_agreement,
    adobe_customer_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_split_subscriptions_for_sync,
    mock_get_agreements_by_customer_deployments,
    mock_get_prices_for_skus,
    mock_get_gc_agreement_deployments_by_main_agreement,
    mock_mpt_get_agreement,
):
    mock_adobe_client.get_customer_deployments_active_status.return_value = []
    mock_split_subscriptions_for_sync.return_value = ([], [])
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(global_sales_enabled=True)
    agreement = agreement_factory()
    mock_mpt_get_agreement.return_value = agreement

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_get_gc_agreement_deployments_by_main_agreement.assert_not_called()
    mock_get_agreements_by_customer_deployments.assert_not_called()
    mock_add_missing_subscriptions_and_assets.assert_called_once()
    mock_split_subscriptions_for_sync.assert_called()
    mock_adobe_client.get_customer_deployments_active_status.assert_called_once()
    assert mock_mpt_update_agreement.mock_calls == [
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2024-01-23"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            lines=[],
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            parameters={"fulfillment": [{"externalId": "globalCustomer", "value": ["Yes"]}]},
        ),
        mocker.call(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-30"}]},
        ),
    ]


@freeze_time("2025-06-30")
def test_sync_global_customer_update_adobe_error(
    adobe_api_error_factory,
    mock_adobe_client,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
    mock_notify_agreement_unhandled_exception_in_teams,
):
    mocked_agreement_syncer._adobe_customer["globalSalesEnabled"] = True
    mocked_agreement_syncer._agreement["subscriptions"] = []
    mock_adobe_client.get_customer_deployments_active_status.side_effect = AdobeAPIError(
        400, adobe_api_error_factory("9999", "some error")
    )

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once()
    assert (
        mock_notify_agreement_unhandled_exception_in_teams.call_args_list[0].args[0]
        == mocked_agreement_syncer._agreement["id"]
    )


def test_sync_global_customer_parameters_error(
    caplog,
    mock_mpt_update_agreement,
    mocked_agreement_syncer,
    mock_notify_agreement_unhandled_exception_in_teams,
):
    mock_mpt_update_agreement.side_effect = AdobeAPIError(400, {"error": "some error"})

    with caplog.at_level(logging.ERROR):
        mocked_agreement_syncer._sync_global_customer_parameters([
            {
                "deploymentId": "deployment-id",
                "status": "1000",
                "companyProfile": {"address": {"country": "DE"}},
            }
        ])  # act

    assert (
        caplog.records[0].message
        == "Error setting global customer parameters for agreement AGR-2119-4550-8674-5962."
    )


def test_sync_agreement_notify_exception(
    mocked_agreement_syncer,
    mock_add_missing_subscriptions_and_assets,
    mock_notify_agreement_unhandled_exception_in_teams,
):
    mock_add_missing_subscriptions_and_assets.side_effect = Exception("Test exception")

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once()
    assert (
        mock_notify_agreement_unhandled_exception_in_teams.call_args_list[0].args[0]
        == mocked_agreement_syncer._agreement["id"]
    )


def test_sync_agreement_updates_linked_membership_params(
    mock_mpt_client, mock_mpt_update_agreement, mocked_agreement_syncer, mocker
):
    mocked_agreement_syncer._adobe_customer["linkedMembership"] = {
        "id": "membership-id",
        "name": "Membership Name",
        "type": "member-type",
        "linkedMembershipType": "admin",
        "creationDate": "2025-06-30T12:34:56Z",
    }
    mock_is_sync_possible = mocker.patch.object(
        mocked_agreement_syncer, "_is_sync_possible", return_value=True
    )

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_is_sync_possible.assert_called_once_with()
    first_call_args = mock_mpt_update_agreement.call_args_list[0]
    assert first_call_args == mocker.call(
        mock_mpt_client,
        "AGR-2119-4550-8674-5962",
        lines=[],
        parameters={
            Param.PHASE_FULFILLMENT.value: [
                {"externalId": Param.LINKED_MEMBERSHIP_ID.value, "value": "membership-id"},
                {"externalId": Param.LINKED_MEMBERSHIP_NAME.value, "value": "Membership Name"},
                {"externalId": Param.LINKED_MEMBERSHIP_TYPE.value, "value": "member-type"},
                {"externalId": Param.LINKED_MEMBERSHIP_ROLE.value, "value": "admin"},
                {"externalId": Param.LINKED_MEMBERSHIP_CREATED.value, "value": "2025-06-30"},
            ]
        },
    )


@freeze_time("2025-06-23")
def test_sync_agreement_empty_discounts_no_active_subscriptions(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_adobe_client,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_mpt_terminate_subscription,
    mock_mpt_client,
    mock_mpt_update_agreement,
    mock_mpt_get_template_by_name,
    mocked_agreement_syncer,
    mock_add_missing_subscriptions_and_assets,
    mock_send_warning,
):
    agreement = agreement_factory(
        lines=lines_factory(external_vendor_id="77777777CA", unit_purchase_price=10.11),
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0003"},
                "externalIds": {"vendor": "terminated-sub-id"},
            },
        ],
    )
    mocked_agreement_syncer._agreement = agreement
    mpt_subscription = subscriptions_factory(
        adobe_sku="77777777CA01A12",
        adobe_subscription_id="terminated-sub-id",
        subscription_id="SUB-1000-2000-3000",
    )[0]
    adobe_subscription = adobe_subscription_factory(
        subscription_id="terminated-sub-id",
        offer_id="77777777CA01A12",
        status=AdobeSubscriptionStatus.INACTIVE,
    )
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription]
    mock_adobe_client.get_subscriptions.return_value = {"items": [adobe_subscription]}
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mocked_agreement_syncer._adobe_customer["discounts"] = []
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        return_value={"77777777CA01A12": 20.22},
    )
    mock_mpt_get_template_by_name.return_value = {
        "id": "TPL-2345",
        "name": "Expired",
    }

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mpt_subscription["id"]
    )
    mock_mpt_update_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        mpt_subscription["id"],
        template={"id": "TPL-2345", "name": "Expired"},
    )
    mock_mpt_terminate_subscription.assert_called_once_with(
        mock_mpt_client,
        mpt_subscription["id"],
        "Adobe subscription status 1004.",
    )
    expected_lines = lines_factory(external_vendor_id="77777777CA", unit_purchase_price=20.22)
    mock_mpt_update_agreement.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=expected_lines,
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-23"}]},
        ),
    ])
    # No active subscriptions means there is nothing to price-sync, so empty discounts
    # are expected and must not raise a warning, while termination still proceeds.
    mock_send_warning.assert_not_called()


def test_is_sync_possible_warns_on_empty_discounts_with_active_subscriptions(
    mocked_agreement_syncer, adobe_customer_factory, mock_send_warning
):
    # The default fixture provides active Adobe subscriptions.
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mocked_agreement_syncer._adobe_customer["discounts"] = []

    result = mocked_agreement_syncer._is_sync_possible()  # act

    assert result is True
    mock_send_warning.assert_called_once_with(
        "Customer does not have discounts information",
        "Error synchronizing agreement AGR-2119-4550-8674-5962. Customer a-client-id "
        "does not have discounts information. Cannot proceed with price synchronization.",
    )


def test_is_sync_possible_silent_on_empty_discounts_without_active_subscriptions(
    mocked_agreement_syncer,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_send_warning,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value),
    ]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mocked_agreement_syncer._adobe_customer["discounts"] = []

    result = mocked_agreement_syncer._is_sync_possible()  # act

    assert result is True
    mock_send_warning.assert_not_called()


@freeze_time("2025-06-19")
def test_sync_agreement_prices_with_missing_prices(
    mock_get_product_onetime_items_by_ids,
    mocker,
    agreement_factory,
    subscriptions_factory,
    lines_factory,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_get_adobe_product_by_marketplace_sku,
    mock_mpt_terminate_subscription,
    mock_mpt_client,
    mock_adobe_client,
    caplog,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement,
    mock_mpt_get_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
    mock_add_missing_subscriptions_and_assets,
    mock_notify_missing_prices,
    mock_mpt_get_item_prices_by_pricelist_id,
):
    agreement = agreement_factory(
        lines=lines_factory(
            external_vendor_id="77777777CA",
            unit_purchase_price=10.11,
        ),
        subscriptions=[
            {
                "id": "SUB-1000-2000-3000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0001"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1000-2000-5000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0003"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
            {
                "id": "SUB-1000-2000-6000",
                "status": "Active",
                "item": {"id": "ITM-0000-0001-0004"},
                "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            },
        ],
    )
    mocked_agreement_syncer._agreement = agreement
    mpt_subscription = subscriptions_factory()[0]
    another_mpt_subscription = subscriptions_factory(
        adobe_sku="77777777CA01A12",
        adobe_subscription_id="b-sub-id",
        subscription_id="SUB-1000-2000-5000",
    )[0]
    terminated_mpt_subscription = subscriptions_factory(
        adobe_sku="77777777CA01A13",
        adobe_subscription_id="c-sub-id",
        subscription_id="SUB-1000-2000-6000",
    )[0]
    adobe_subscription = adobe_subscription_factory()
    another_adobe_subscription = adobe_subscription_factory(
        subscription_id="b-sub-id",
        offer_id="77777777CA01A12",
        current_quantity=15,
        renewal_quantity=15,
    )
    terminated_adobe_subscription = adobe_subscription_factory(
        subscription_id="c-sub-id",
        offer_id="77777777CA01A13",
        current_quantity=10,
        renewal_quantity=10,
        status="1004",
    )
    mock_adobe_client.get_subscriptions.return_value = {
        "items": [
            adobe_subscription,
            another_adobe_subscription,
            terminated_adobe_subscription,
        ]
    }
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription,
        another_adobe_subscription,
        terminated_adobe_subscription,
    ]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(coterm_date="2025-04-04")
    mock_mpt_get_agreement_subscription.side_effect = [
        mpt_subscription,
        another_mpt_subscription,
        terminated_mpt_subscription,
    ]
    mocker.patch(
        "adobe_vipm.airtable.models.get_prices_for_skus",
        side_effect=[
            {"77777777CA01A12": 20.22},
            {"77777777CA01A12": 20.22},
        ],
    )
    mock_mpt_get_template_by_name.side_effect = [
        {"id": "TPL-2345", "name": "Expired"},
    ]
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }
    mock_mpt_get_item_prices_by_pricelist_id.return_value = []

    with caplog.at_level(logging.ERROR):
        mocked_agreement_syncer.sync(sync_prices=True)  # act

    assert "No price found for subscription" in caplog.text
    assert "65304578CA01A12" in caplog.text
    mock_notify_missing_prices.assert_called_once_with(
        "AGR-2119-4550-8674-5962", ["65304578CA01A12"], "PRD-1111-1111", "USD", None
    )
    assert mock_mpt_update_agreement.call_args_list == [
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=[
                {
                    "item": {
                        "id": "ITM-1234-1234-1234-0001",
                        "name": "Awesome product",
                        "externalIds": {"vendor": "77777777CA"},
                    },
                    "subscription": {
                        "id": "SUB-1000-2000-3000",
                        "status": "Active",
                        "name": "Subscription for Acrobat Pro for Teams; Multi Language",
                    },
                    "oldQuantity": 0,
                    "quantity": 170,
                    "price": {"unitPP": 20.22},
                    "id": "ALI-2119-4550-8674-5962-0001",
                }
            ],
            parameters={
                "fulfillment": [
                    {"externalId": "lmID", "value": None},
                    {"externalId": "lmName", "value": None},
                    {"externalId": "lmType", "value": None},
                    {"externalId": "lmRole", "value": None},
                    {"externalId": "lmCreated", "value": None},
                ]
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=[
                {
                    "item": {
                        "id": "ITM-1234-1234-1234-0001",
                        "name": "Awesome product",
                        "externalIds": {"vendor": "77777777CA"},
                    },
                    "subscription": {
                        "id": "SUB-1000-2000-3000",
                        "status": "Active",
                        "name": "Subscription for Acrobat Pro for Teams; Multi Language",
                    },
                    "oldQuantity": 0,
                    "quantity": 170,
                    "price": {"unitPP": 20.22},
                    "id": "ALI-2119-4550-8674-5962-0001",
                }
            ],
            parameters={
                "fulfillment": [
                    {"externalId": "3YCEnrollStatus", "value": None},
                    {"externalId": "3YCStartDate", "value": None},
                    {"externalId": "3YCEndDate", "value": None},
                    {"externalId": "3YCMinLicenses", "value": ""},
                    {"externalId": "3YCMinConsumables", "value": ""},
                    {"externalId": "3YCCommitmentRequestStatus", "value": None},
                    {"externalId": "3YCCommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCCommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
                    {"externalId": "3YCRecommitmentRequestStatus", "value": None},
                    {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
                    {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
                    {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
                    {"externalId": "cotermDate", "value": "2025-04-04"},
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            lines=[
                {
                    "item": {
                        "id": "ITM-1234-1234-1234-0001",
                        "name": "Awesome product",
                        "externalIds": {"vendor": "77777777CA"},
                    },
                    "subscription": {
                        "id": "SUB-1000-2000-3000",
                        "status": "Active",
                        "name": "Subscription for Acrobat Pro for Teams; Multi Language",
                    },
                    "oldQuantity": 0,
                    "quantity": 170,
                    "price": {"unitPP": 20.22},
                    "id": "ALI-2119-4550-8674-5962-0001",
                }
            ],
            parameters={
                "ordering": [
                    {"externalId": "companyName", "value": "Migrated Company"},
                    {
                        "externalId": "address",
                        "value": {
                            "country": "US",
                            "state": "region",
                            "city": "city",
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "postCode": "postalCode",
                        },
                    },
                    {
                        "externalId": "contact",
                        "value": {
                            "firstName": "firstName",
                            "lastName": "lastName",
                            "email": "email",
                            "phone": {"prefix": "+1", "number": "8004449890"},
                        },
                    },
                ],
            },
        ),
        mocker.call(
            mock_mpt_client,
            agreement["id"],
            parameters={"fulfillment": [{"externalId": "lastSyncDate", "value": "2025-06-19"}]},
        ),
    ]
    assert mock_mpt_update_agreement_subscription.mock_calls == [
        mocker.call(
            mock_mpt_client,
            terminated_mpt_subscription["id"],
            template={"id": "TPL-2345", "name": "Expired"},
        ),
        mocker.call(
            mock_mpt_client,
            mpt_subscription["id"],
            lines=[{"id": "ALI-2119-4550-8674-5962-0001", "quantity": 10}],
            parameters={
                "fulfillment": [
                    {"externalId": Param.ADOBE_SKU.value, "value": "65304578CA01A12"},
                    {"externalId": Param.CURRENT_QUANTITY.value, "value": "10"},
                    {"externalId": Param.RENEWAL_QUANTITY.value, "value": "10"},
                    {"externalId": Param.RENEWAL_DATE.value, "value": "2026-10-11"},
                    {"externalId": Param.LAST_SYNC_DATE.value, "value": "2025-06-19"},
                ]
            },
            commitmentDate="2026-10-11",
            autoRenew=True,
            template={"id": "TPL-1234", "name": "Renewing"},
        ),
        mocker.call(
            mock_mpt_client,
            another_mpt_subscription["id"],
            lines=[
                {"id": "ALI-2119-4550-8674-5962-0001", "quantity": 15, "price": {"unitPP": 20.22}}
            ],
            parameters={
                "fulfillment": [
                    {"externalId": Param.ADOBE_SKU.value, "value": "77777777CA01A12"},
                    {"externalId": Param.CURRENT_QUANTITY.value, "value": "15"},
                    {"externalId": Param.RENEWAL_QUANTITY.value, "value": "15"},
                    {"externalId": Param.RENEWAL_DATE.value, "value": "2026-10-11"},
                    {"externalId": Param.LAST_SYNC_DATE.value, "value": "2025-06-19"},
                ]
            },
            commitmentDate="2026-10-11",
            autoRenew=True,
            template={"id": "TPL-1234", "name": "Renewing"},
        ),
    ]
    mock_mpt_terminate_subscription.assert_called_once_with(
        mock_mpt_client, "SUB-1000-2000-6000", "Adobe subscription status 1004."
    )


def test_sync_agreement_empty_customer_id(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    caplog,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        fulfillment_parameters=[{"externalId": "FakeFulfillmentParam"}],
        ordering_parameters=[{"externalId": "FakeOrderingParam"}],
        external_ids={"vendor": ""},
    )
    mock_notify_agreement_unhandled_exception_in_teams = mocker.patch(
        "adobe_vipm.flows.sync.agreement.notify_agreement_unhandled_exception_in_teams"
    )
    mock_mpt_get_agreement.return_value = agreement

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    expected_params = {
        "ordering": [{"externalId": "FakeOrderingParam"}],
        "fulfillment": [{"externalId": "FakeFulfillmentParam"}],
    }
    expected_message = (
        f"CustomerId not found in Agreement AGR-2119-4550-8674-5962 with params "
        f"{expected_params}. Skipping."
    )
    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once_with(
        "AGR-2119-4550-8674-5962", expected_message
    )
    assert expected_message in caplog.messages
    mock_adobe_client.get_customer.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True])
def test_sync_agreement_sets_customer_id_from_vendor_id(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    fulfillment_parameters_factory,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mock_mpt_get_agreement,
    dry_run,
):
    agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(customer_id=""),
        external_ids={"vendor": "vendor-customer-id"},
    )
    mock_mpt_get_agreement.return_value = agreement
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_subscriptions.return_value = {"items": []}
    mock_agreement_syncer = mocker.patch(
        "adobe_vipm.flows.sync.agreement.AgreementSyncer", autospec=True
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=dry_run, sync_prices=False
    )  # act

    mock_adobe_client.get_customer.assert_called_once_with("AUT-1234-5678", "vendor-customer-id")
    mock_adobe_client.get_subscriptions.assert_called_once_with(
        "AUT-1234-5678", "vendor-customer-id"
    )
    mock_agreement_syncer.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, agreement, adobe_customer, [], dry_run=dry_run
    )
    mock_agreement_syncer.return_value.sync.assert_called_once_with(sync_prices=False)
    if dry_run:
        mock_mpt_update_agreement.assert_not_called()
    else:
        mock_mpt_update_agreement.assert_called_once_with(
            mock_mpt_client,
            "AGR-2119-4550-8674-5962",
            parameters={
                "fulfillment": fulfillment_parameters_factory(customer_id="vendor-customer-id")
            },
        )


def test_sync_agreement_sets_customer_id_from_vendor_id_dry_run_log(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    fulfillment_parameters_factory,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mock_mpt_get_agreement,
    caplog,
):
    agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(customer_id=""),
        external_ids={"vendor": "vendor-customer-id"},
    )
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.return_value = adobe_customer_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": []}
    mocker.patch("adobe_vipm.flows.sync.agreement.AgreementSyncer", autospec=True)

    with caplog.at_level(logging.INFO):
        sync_agreement(
            mock_mpt_client, mock_adobe_client, agreement, dry_run=True, sync_prices=False
        )  # act

    expected_parameters = {
        "fulfillment": fulfillment_parameters_factory(customer_id="vendor-customer-id")
    }
    assert caplog.messages == [
        (
            "Dry run mode: skipping update agreement AGR-2119-4550-8674-5962 customer id with:\n"
            f" parameters: {expected_parameters}"
        )
    ]
    mock_mpt_update_agreement.assert_not_called()


def test_sync_agreement_vendor_id_invalid_customer(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    fulfillment_parameters_factory,
    mock_mpt_update_agreement,
    mock_mpt_terminate_subscription,
    mock_send_warning,
    mock_mpt_get_agreement,
    caplog,
):
    agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(customer_id=""),
        external_ids={"vendor": "wrong-customer-id"},
    )
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.side_effect = AdobeAPIError(
        status_code=int(AdobeErrorCode.INVALID_CUSTOMER.value),
        payload={"code": "1116", "message": "Invalid Customer", "additionalDetails": []},
    )
    mock_process_lost_customer = mocker.patch(
        "adobe_vipm.flows.sync.agreement._process_lost_customer", spec=True
    )
    mock_notify_agreement_unhandled_exception_in_teams = mocker.patch(
        "adobe_vipm.flows.sync.agreement.notify_agreement_unhandled_exception_in_teams"
    )
    mock_agreement_syncer = mocker.patch(
        "adobe_vipm.flows.sync.agreement.AgreementSyncer", autospec=True
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    expected_message = (
        "CustomerId not found in Agreement AGR-2119-4550-8674-5962 and Adobe rejected "
        "externalIds.vendor wrong-customer-id. Skipping."
    )
    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once_with(
        "AGR-2119-4550-8674-5962", expected_message
    )
    assert caplog.messages == [
        (
            "Received Adobe error 1116 - Invalid Customer for customer wrong-customer-id,"
            " skipping lost customer procedure."
        ),
        expected_message,
    ]
    mock_process_lost_customer.assert_not_called()
    mock_send_warning.assert_not_called()
    mock_mpt_terminate_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()
    mock_agreement_syncer.assert_not_called()


def test_sync_agreement_vendor_id_adobe_error(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    fulfillment_parameters_factory,
    mock_mpt_update_agreement,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(customer_id=""),
        external_ids={"vendor": "vendor-customer-id"},
    )
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.side_effect = AdobeAPIError(
        status_code=500,
        payload={"code": "9999", "message": "Unexpected error", "additionalDetails": []},
    )
    mock_process_lost_customer = mocker.patch(
        "adobe_vipm.flows.sync.agreement._process_lost_customer", spec=True
    )

    with pytest.raises(AdobeAPIError):
        sync_agreement(
            mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
        )

    mock_process_lost_customer.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()


@pytest.mark.parametrize("dry_run", [False, True])
def test_sync_agreement_sets_vendor_id_from_customer_id(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mock_mpt_get_agreement,
    dry_run,
):
    agreement = agreement_factory(external_ids={"vendor": ""})
    mock_mpt_get_agreement.return_value = agreement
    adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = adobe_customer
    mock_adobe_client.get_subscriptions.return_value = {"items": []}
    mock_agreement_syncer = mocker.patch(
        "adobe_vipm.flows.sync.agreement.AgreementSyncer", autospec=True
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=dry_run, sync_prices=False
    )  # act

    mock_adobe_client.get_customer.assert_called_once_with("AUT-1234-5678", "a-client-id")
    mock_agreement_syncer.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, agreement, adobe_customer, [], dry_run=dry_run
    )
    if dry_run:
        mock_mpt_update_agreement.assert_not_called()
    else:
        mock_mpt_update_agreement.assert_called_once_with(
            mock_mpt_client, "AGR-2119-4550-8674-5962", externalIds={"vendor": "a-client-id"}
        )


def test_sync_agreement_matching_customer_and_vendor_ids(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_mpt_update_agreement,
    mock_mpt_get_agreement,
):
    agreement = agreement_factory()
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.return_value = adobe_customer_factory()
    mock_adobe_client.get_subscriptions.return_value = {"items": []}
    mock_agreement_syncer = mocker.patch(
        "adobe_vipm.flows.sync.agreement.AgreementSyncer", autospec=True
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    mock_adobe_client.get_customer.assert_called_once_with("AUT-1234-5678", "a-client-id")
    mock_agreement_syncer.return_value.sync.assert_called_once_with(sync_prices=False)
    mock_mpt_update_agreement.assert_not_called()


def test_sync_agreement_customer_and_vendor_ids_mismatch(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_mpt_update_agreement,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement,
    caplog,
):
    agreement = agreement_factory(external_ids={"vendor": "another-client-id"})
    mock_mpt_get_agreement.return_value = agreement
    mock_adobe_client.get_customer.side_effect = AdobeAPIError(
        status_code=int(AdobeErrorCode.INVALID_CUSTOMER.value),
        payload={"code": "1116", "message": "Invalid Customer", "additionalDetails": []},
    )
    mock_process_lost_customer = mocker.patch(
        "adobe_vipm.flows.sync.agreement._process_lost_customer", spec=True
    )
    mock_notify_agreement_unhandled_exception_in_teams = mocker.patch(
        "adobe_vipm.flows.sync.agreement.notify_agreement_unhandled_exception_in_teams"
    )

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=False
    )  # act

    expected_message = (
        "CustomerId a-client-id doesn't match externalIds.vendor another-client-id "
        "in Agreement AGR-2119-4550-8674-5962. Skipping."
    )
    mock_notify_agreement_unhandled_exception_in_teams.assert_called_once_with(
        "AGR-2119-4550-8674-5962", expected_message
    )
    assert caplog.messages == [expected_message]
    mock_adobe_client.get_customer.assert_not_called()
    mock_process_lost_customer.assert_not_called()
    mock_mpt_terminate_subscription.assert_not_called()
    mock_mpt_update_agreement.assert_not_called()


@pytest.mark.usefixtures("mock_get_agreements_by_customer_deployments")
def test_sync_agreement_lost_customer(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_send_warning,
    mock_mpt_terminate_subscription,
    mocked_agreement_syncer,
    caplog,
    mock_mpt_get_agreement,
):
    mock_adobe_client.get_customer.side_effect = AdobeAPIError(
        status_code=int(AdobeErrorCode.INVALID_CUSTOMER.value),
        payload={"code": "1116", "message": "Invalid Customer", "additionalDetails": []},
    )
    agreement = agreement_factory()
    mock_mpt_get_agreement.return_value = agreement

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement_factory(), dry_run=False, sync_prices=True
    )  # act

    assert mock_mpt_terminate_subscription.mock_calls == [
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
    ]
    mock_send_warning.assert_called_once_with(
        "Executing Lost Customer Procedure.",
        "Received Adobe error 1116 - Invalid Customer, assuming lost customer and proceeding"
        " with lost customer procedure.",
    )
    assert caplog.messages == [
        (
            "Received Adobe error 1116 - Invalid Customer, assuming lost customer and"
            " proceeding with lost customer procedure."
        ),
        "> Suspected Lost Customer: Terminating subscription SUB-1000-2000-3000.",
    ]


@pytest.mark.usefixtures("mock_get_agreements_by_customer_deployments")
def test_sync_agreement_lost_customer_error(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    mpt_error_factory,
    agreement_factory,
    mock_send_exception,
    mock_send_warning,
    mock_mpt_terminate_subscription,
    mocked_agreement_syncer,
    caplog,
    mock_mpt_get_agreement,
):
    mock_adobe_client.get_customer.side_effect = AdobeAPIError(
        status_code=int(AdobeErrorCode.INVALID_CUSTOMER.value),
        payload={"code": "1116", "message": "Invalid Customer", "additionalDetails": []},
    )
    mock_mpt_terminate_subscription.side_effect = MPTAPIError(
        500, mpt_error_factory(500, "Internal Server Error", "Oops!")
    )
    agreement = agreement_factory()
    mock_mpt_get_agreement.return_value = agreement

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_mpt_terminate_subscription.assert_has_calls([
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
    ])
    mock_send_exception.assert_has_calls([
        mocker.call(
            "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000",
            "500 Internal Server Error - Oops!"
            " (00-27cdbfa231ecb356ab32c11b22fd5f3c-721db10d009dfa2a-00)",
        ),
        mocker.call(
            "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000",
            "500 Internal Server Error - Oops!"
            " (00-27cdbfa231ecb356ab32c11b22fd5f3c-721db10d009dfa2a-00)",
        ),
        mocker.call(
            "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000",
            "500 Internal Server Error - Oops!"
            " (00-27cdbfa231ecb356ab32c11b22fd5f3c-721db10d009dfa2a-00)",
        ),
    ])
    mock_send_warning.assert_called_once_with(
        "Executing Lost Customer Procedure.",
        "Received Adobe error 1116 - Invalid Customer, assuming lost customer and proceeding"
        " with lost customer procedure.",
    )
    assert [rec.message for rec in caplog.records] == [
        (
            "Received Adobe error 1116 - Invalid Customer, assuming lost customer and"
            " proceeding with lost customer procedure."
        ),
        "> Suspected Lost Customer: Terminating subscription SUB-1000-2000-3000.",
        "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000.",
        "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000.",
        "> Suspected Lost Customer: Error terminating subscription SUB-1000-2000-3000.",
    ]


@pytest.mark.parametrize(
    "status",
    (s.value for s in AgreementStatus if s is not AgreementStatus.ACTIVE),
)
def test_sync_agreement_skips_inactive_agreement(
    mock_mpt_client,
    mock_adobe_client,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    status,
):
    mocked_agreement_syncer._agreement = {"id": "1", "status": status, "subscriptions": []}

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_update_last_sync_date.assert_not_called()


def test_split_subscriptions_for_sync_skip_adobe_inactive(
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mocked_agreement_syncer,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
    ]

    result = mocked_agreement_syncer._split_subscriptions_for_sync(agreement_factory())

    assert result == ([], [])


def test_terminate_inactive_subscription_dry_run(
    caplog,
    subscriptions_factory,
    mock_mpt_get_template_by_name,
    mock_mpt_terminate_subscription,
    mock_mpt_update_agreement_subscription,
    mocked_agreement_syncer,
):
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Expired"}
    mocked_agreement_syncer._dry_run = True

    with caplog.at_level(logging.INFO):
        mocked_agreement_syncer._terminate_inactive_subscription(subscriptions_factory()[0])  # act

    mock_mpt_get_template_by_name.assert_called_once()
    mock_mpt_terminate_subscription.assert_not_called()
    mock_mpt_update_agreement_subscription.assert_not_called()
    assert "Dry run mode: skipping update agreement subscription" in caplog.text
    assert "Dry run mode: skipping terminate subscription from agreement" in caplog.text


def test_split_subscriptions_for_sync_skips_scheduled(
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
):
    mpt_subscription = mpt_scheduled_subscription_factory(auto_renew=True, renewal_quantity="38")
    adobe_subscription = adobe_subscription_factory(
        subscription_id="86e53d5d5941a299e229a1da8177d3NA",
        status=AdobeSubscriptionStatus.SCHEDULED.value,
        autorenewal_enabled=False,
        current_quantity=0,
        renewal_quantity=0,
    )
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription

    result = mocked_agreement_syncer._split_subscriptions_for_sync(
        agreement_factory(subscriptions=[mpt_subscription])
    )

    assert result == ([], [(mpt_subscription, adobe_subscription)])
    mock_mpt_terminate_subscription.assert_not_called()
    mock_mpt_update_agreement_subscription.assert_not_called()


@freeze_time("2025-06-23")
def test_sync_deployment_agreements_updates_scheduled_subscription_auto_renewal(
    mocker,
    mock_mpt_client,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
):
    mocker.patch.object(AgreementSyncer, "_update_agreement_bussiness_parameters", spec=True)
    mocker.patch.object(AgreementSyncer, "_update_agreement_profile_parameters", spec=True)
    mocker.patch.object(AgreementSyncer, "_sync_gc_3yc_agreements", spec=True)
    mock_full_sync = mocker.patch.object(SubscriptionSyncer, "sync", autospec=True)
    mpt_subscription = mpt_scheduled_subscription_factory(
        auto_renew=True,
        renewal_quantity="38",
        subscription_id="SUB-2000-3000-4000",
    )
    deployment_agreement = agreement_factory(
        agreement_id="AGR-2119-4550-8674-6000", subscriptions=[mpt_subscription]
    )
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=False,
            current_quantity=0,
            renewal_quantity=0,
        )
    ]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription

    mocked_agreement_syncer._sync_deployment_agreements(  # act
        [{"deploymentId": "deployment-id", "companyProfile": {"address": {}}}],
        [deployment_agreement],
        sync_prices=False,
    )

    mock_mpt_update_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        "SUB-2000-3000-4000",
        parameters={
            "fulfillment": [
                {"externalId": "renewalQuantity", "value": "0"},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ]
        },
        autoRenew=False,
    )
    mock_full_sync.assert_not_called()


@pytest.mark.parametrize(
    ("mpt_auto_renew", "mpt_renewal_quantity", "adobe_auto_renew", "adobe_renewal_quantity"),
    [
        (True, "38", False, 0),
        (True, "0", False, 0),
        (False, "38", False, 0),
        (False, "0", True, 38),
    ],
)
@freeze_time("2025-06-23")
def test_sync_agreement_updates_scheduled_subscription_auto_renewal(
    mpt_client,
    requests_mocker,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
    mpt_auto_renew,
    mpt_renewal_quantity,
    adobe_auto_renew,
    adobe_renewal_quantity,
):
    mpt_subscription = mpt_scheduled_subscription_factory(
        auto_renew=mpt_auto_renew, renewal_quantity=mpt_renewal_quantity
    )
    mocked_agreement_syncer._mpt_client = mpt_client
    mocked_agreement_syncer._agreement = agreement_factory(
        subscriptions=[mpt_subscription], assets=[]
    )
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=adobe_auto_renew,
            current_quantity=0,
            renewal_quantity=adobe_renewal_quantity,
        )
    ]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    agreement_url = "https://localhost/public/v1/commerce/agreements/AGR-2119-4550-8674-5962"
    requests_mocker.put(agreement_url, json={})
    requests_mocker.get(agreement_url, json=mocked_agreement_syncer._agreement)
    update_subscription = requests_mocker.put(
        "https://localhost/public/v1/commerce/subscriptions/SUB-1000-2000-3000",
        json=mpt_subscription,
    )

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    assert update_subscription.call_count == 1
    assert json.loads(update_subscription.calls[0].request.body) == {
        "parameters": {
            "fulfillment": [
                {"externalId": "renewalQuantity", "value": str(adobe_renewal_quantity)},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ]
        },
        "autoRenew": adobe_auto_renew,
    }


@pytest.mark.parametrize(
    "adobe_auto_renewal",
    [
        {"enabled": False, "renewalQuantity": None},
        {"enabled": False},
    ],
)
@freeze_time("2025-06-23")
def test_sync_agreement_scheduled_subscription_without_renewal_quantity(
    mpt_client,
    requests_mocker,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
    adobe_auto_renewal,
):
    mpt_subscription = mpt_scheduled_subscription_factory(auto_renew=True, renewal_quantity="38")
    mocked_agreement_syncer._mpt_client = mpt_client
    mocked_agreement_syncer._agreement = agreement_factory(
        subscriptions=[mpt_subscription], assets=[]
    )
    adobe_subscription = adobe_subscription_factory(
        subscription_id="86e53d5d5941a299e229a1da8177d3NA",
        status=AdobeSubscriptionStatus.SCHEDULED.value,
        current_quantity=0,
    )
    adobe_subscription["autoRenewal"] = adobe_auto_renewal
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    agreement_url = "https://localhost/public/v1/commerce/agreements/AGR-2119-4550-8674-5962"
    requests_mocker.put(agreement_url, json={})
    requests_mocker.get(agreement_url, json=mocked_agreement_syncer._agreement)
    update_subscription = requests_mocker.put(
        "https://localhost/public/v1/commerce/subscriptions/SUB-1000-2000-3000",
        json=mpt_subscription,
    )

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    assert json.loads(update_subscription.calls[0].request.body) == {
        "parameters": {
            "fulfillment": [
                {"externalId": "renewalQuantity", "value": ""},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ]
        },
        "autoRenew": False,
    }


@pytest.mark.parametrize(
    "failed_response",
    [
        {"status": 400, "json": {"status": 400, "title": "Bad Request"}},
        {"body": requests.ConnectionError("connection reset")},
    ],
)
@freeze_time("2025-06-23")
def test_sync_agreement_continues_after_scheduled_subscription_update_error(
    caplog,
    mpt_client,
    requests_mocker,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
    failed_response,
):
    failing_subscription = mpt_scheduled_subscription_factory(
        auto_renew=True, renewal_quantity="38"
    )
    next_subscription = mpt_scheduled_subscription_factory(
        auto_renew=True,
        renewal_quantity="10",
        subscription_id="SUB-1000-2000-4000",
        adobe_subscription_id="2f1c3e8a7b6d5c4e3f2a1b0c9d8e7fNA",
    )
    mocked_agreement_syncer._mpt_client = mpt_client
    mocked_agreement_syncer._agreement = agreement_factory(
        subscriptions=[failing_subscription, next_subscription], assets=[]
    )
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=False,
            current_quantity=0,
            renewal_quantity=0,
        ),
        adobe_subscription_factory(
            subscription_id="2f1c3e8a7b6d5c4e3f2a1b0c9d8e7fNA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=False,
            current_quantity=0,
            renewal_quantity=0,
        ),
    ]
    mock_mpt_get_agreement_subscription.side_effect = [failing_subscription, next_subscription]
    agreement_url = "https://localhost/public/v1/commerce/agreements/AGR-2119-4550-8674-5962"
    requests_mocker.put(agreement_url, json={})
    requests_mocker.get(agreement_url, json=mocked_agreement_syncer._agreement)
    requests_mocker.put(
        "https://localhost/public/v1/commerce/subscriptions/SUB-1000-2000-3000",
        **failed_response,
    )
    next_update = requests_mocker.put(
        "https://localhost/public/v1/commerce/subscriptions/SUB-1000-2000-4000",
        json=next_subscription,
    )

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    assert json.loads(next_update.calls[0].request.body) == {
        "parameters": {
            "fulfillment": [
                {"externalId": "renewalQuantity", "value": "0"},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ]
        },
        "autoRenew": False,
    }
    assert (
        "Failed to update auto-renewal of scheduled subscription SUB-1000-2000-3000."
        in caplog.messages
    )
    mock_update_last_sync_date.assert_called_once()


@pytest.mark.parametrize(
    "scheduled_update_result",
    [None, requests.ConnectionError("connection reset")],
)
@freeze_time("2025-06-23")
def test_sync_agreement_full_syncs_active_next_to_scheduled_subscription(
    mocker,
    mock_mpt_client,
    agreement_factory,
    subscriptions_factory,
    adobe_subscription_factory,
    mock_get_prices_for_skus,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
    scheduled_update_result,
):
    mock_full_update = mocker.patch.object(
        SubscriptionSyncer, "_update_subscription", autospec=True
    )
    mocker.patch.object(
        PriceManager, "get_sku_prices_for_agreement_lines", autospec=True, return_value={}
    )
    mock_get_prices_for_skus.return_value = {}
    active_subscription = subscriptions_factory(subscription_id="SUB-1000-2000-5000")[0]
    scheduled_subscription = mpt_scheduled_subscription_factory(
        auto_renew=True, renewal_quantity="38"
    )
    mocked_agreement_syncer._agreement = agreement_factory(
        subscriptions=[active_subscription, scheduled_subscription]
    )
    active_adobe_subscription = adobe_subscription_factory(
        subscription_id="a-sub-id", offer_id="65327701CA01A12"
    )
    mocked_agreement_syncer._adobe_subscriptions = [
        active_adobe_subscription,
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=False,
            current_quantity=0,
            renewal_quantity=0,
        ),
    ]
    mock_mpt_get_agreement_subscription.side_effect = [active_subscription, scheduled_subscription]
    mock_mpt_update_agreement_subscription.side_effect = [scheduled_update_result]

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_mpt_update_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        "SUB-1000-2000-3000",
        parameters={
            "fulfillment": [
                {"externalId": "renewalQuantity", "value": "0"},
                {"externalId": "lastSyncDate", "value": "2025-06-23"},
            ]
        },
        autoRenew=False,
    )
    mock_full_update.assert_called_once_with(
        mock.ANY,
        mock.ANY,
        active_adobe_subscription,
        mock.ANY,
        active_subscription,
        sync_prices=True,
    )
    mock_update_last_sync_date.assert_called_once()


def test_sync_agreement_skips_up_to_date_scheduled_subscription_auto_renewal(
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
):
    mpt_subscription = mpt_scheduled_subscription_factory(auto_renew=True, renewal_quantity="38")
    mocked_agreement_syncer._agreement = agreement_factory(subscriptions=[mpt_subscription])
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            current_quantity=0,
            renewal_quantity=38,
        )
    ]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription

    mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_mpt_update_agreement_subscription.assert_not_called()
    mock_update_last_sync_date.assert_called_once()


@freeze_time("2025-06-23")
def test_sync_agreement_scheduled_subscription_auto_renewal_dry_run(
    caplog,
    agreement_factory,
    adobe_subscription_factory,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_update_last_sync_date,
    mocked_agreement_syncer,
    mpt_scheduled_subscription_factory,
):
    mpt_subscription = mpt_scheduled_subscription_factory(auto_renew=True, renewal_quantity="38")
    mocked_agreement_syncer._agreement = agreement_factory(subscriptions=[mpt_subscription])
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="86e53d5d5941a299e229a1da8177d3NA",
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            autorenewal_enabled=False,
            current_quantity=0,
            renewal_quantity=0,
        )
    ]
    mock_mpt_get_agreement_subscription.return_value = mpt_subscription
    mocked_agreement_syncer._dry_run = True

    with caplog.at_level(logging.INFO):
        mocked_agreement_syncer.sync(sync_prices=False)  # act

    mock_mpt_update_agreement_subscription.assert_not_called()
    assert (
        "Dry run mode: skipping auto-renewal update of scheduled subscription "
        "SUB-1000-2000-3000 with: autoRenew: False, parameters: "
        "{'fulfillment': [{'externalId': 'renewalQuantity', 'value': '0'}, "
        "{'externalId': 'lastSyncDate', 'value': '2025-06-23'}]}"
    ) in caplog.messages


def test_get_processable_agreement_lines_skips_administrative_items(
    mocker,
    mock_mpt_client,
    agreement_factory,
    items_factory,
    lines_factory,
    mocked_agreement_syncer,
):
    mock_get_adobe_sku = mocker.patch(
        "adobe_vipm.airtable.models.get_adobe_sku", return_value="65304578CA01A12"
    )
    mocked_get_items = mocker.patch(
        "adobe_vipm.flows.utils.order.get_product_onetime_items_by_ids",
        autospec=True,
        return_value=items_factory(
            item_id=2, term_period="one-time", term_model="one-time", quantity_not_applicable=True
        ),
    )
    adobe_line = lines_factory(line_id=1, item_id=1, external_vendor_id="65304578CA")
    administrative_line = lines_factory(
        line_id=2, item_id=2, external_vendor_id="any-administrative-item"
    )
    agreement = agreement_factory(lines=adobe_line + administrative_line)

    result = mocked_agreement_syncer._get_processable_agreement_lines(agreement)

    assert result == [(adobe_line[0], "65304578CA01A12")]
    mock_get_adobe_sku.assert_called_once_with("65304578CA", "COM")
    mocked_get_items.assert_called_once_with(
        mock_mpt_client,
        mocked_agreement_syncer.product_id,
        ["ITM-1234-1234-1234-0001", "ITM-1234-1234-1234-0002"],
    )


@freeze_time("2025-07-23")
def test_split_subscriptions_for_sync_terminated(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_template_by_name,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
    ]
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Expired"}
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions

    mocked_agreement_syncer._split_subscriptions_for_sync(agreement_factory())  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mock_mpt_get_agreement_subscription.return_value["id"]
    )
    mock_mpt_terminate_subscription.assert_called_once_with(
        mock_mpt_client,
        mock_mpt_get_agreement_subscription.return_value["id"],
        "Adobe subscription status 1004.",
    )
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            mock_mpt_get_agreement_subscription.return_value["id"],
            template={"id": "TPL-1234", "name": "Expired"},
        ),
        mocker.call(
            mock_mpt_client,
            "SUB-1234-5678",
            template={"id": "TPL-1234", "name": "Expired"},
        ),
    ])


@freeze_time("2025-07-23")
def test_split_subscriptions_for_sync_terminated_with_expired_template(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_template_by_name,
    mocked_agreement_syncer,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
    ]
    mock_mpt_get_template_by_name.return_value = {"id": "TPL-1234", "name": "Expired"}

    mocked_agreement_syncer._split_subscriptions_for_sync(agreement_factory())  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mock_mpt_get_agreement_subscription.return_value["id"]
    )
    mock_mpt_terminate_subscription.assert_called_once_with(
        mock_mpt_client,
        mock_mpt_get_agreement_subscription.return_value["id"],
        "Adobe subscription status 1004.",
    )
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            mock_mpt_get_agreement_subscription.return_value["id"],
            template={"id": "TPL-1234", "name": "Expired"},
        ),
        mocker.call(
            mock_mpt_client,
            "SUB-1234-5678",
            template={"id": "TPL-1234", "name": "Expired"},
        ),
    ])


@freeze_time("2025-07-23")
def test_split_subscriptions_for_sync_terminated_without_template(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_mpt_get_template_by_name,
    mocked_agreement_syncer,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
    ]
    mock_mpt_get_template_by_name.side_effect = [{"id": "TPL-1234", "name": "Expired"}, None]

    mocked_agreement_syncer._split_subscriptions_for_sync(agreement_factory())  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, mock_mpt_get_agreement_subscription.return_value["id"]
    )
    mock_mpt_terminate_subscription.assert_called_once_with(
        mock_mpt_client,
        mock_mpt_get_agreement_subscription.return_value["id"],
        "Adobe subscription status 1004.",
    )
    mock_mpt_update_agreement_subscription.assert_has_calls([
        mocker.call(
            mock_mpt_client,
            mock_mpt_get_agreement_subscription.return_value["id"],
            template={"id": "TPL-1234", "name": "Expired"},
        )
    ])


@freeze_time("2025-07-23")
def test_split_subscriptions_for_sync_terminated_with_assigned_template(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.INACTIVE.value)
    ]
    mock_get_template_data_by_adobe_subscription.side_effect = [
        {"id": "TPL-1234", "name": "Expired"}
    ]
    agreement = agreement_factory()
    agreement["subscriptions"][1]["template"] = {"id": "TPL-1234", "name": "Expired"}
    agreement["subscriptions"] = [agreement["subscriptions"][1]]

    mocked_agreement_syncer._split_subscriptions_for_sync(agreement)  # act

    mock_mpt_get_agreement_subscription.assert_not_called()
    mock_mpt_update_agreement_subscription.assert_not_called()


@freeze_time("2025-07-23")
def test_split_subscriptions_for_sync_with_no_lines(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    subscriptions_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_mpt_terminate_subscription,
    mock_mpt_get_agreement_subscription,
    mock_mpt_update_agreement_subscription,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
    mock_send_warning,
):
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(status=AdobeSubscriptionStatus.ACTIVE.value)
    ]
    mock_get_template_data_by_adobe_subscription.side_effect = [
        {"id": "TPL-1234", "name": "Expired"}
    ]
    agreement = agreement_factory()
    agreement["subscriptions"] = [agreement["subscriptions"][0]]
    mock_mpt_get_agreement_subscription.return_value = {"id": "SUB-1000-2000-3000", "lines": []}

    mocked_agreement_syncer._split_subscriptions_for_sync(agreement)  # act

    mock_mpt_get_agreement_subscription.assert_called_once_with(
        mock_mpt_client, "SUB-1000-2000-3000"
    )
    mock_send_warning.assert_called_once_with(
        "Subscription has no lines",
        "Subscription SUB-1000-2000-3000 has no lines",
    )
    mock_mpt_update_agreement_subscription.assert_not_called()


def test_add_missing_subscriptions_none(
    mock_mpt_client,
    mock_adobe_client,
    agreement,
    agreement_factory,
    assets_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(subscription_id="a-sub-id", offer_id="65327701CA01A12"),
        adobe_subscription_factory(
            subscription_id="55feb5038045e0b1ebf026e7522e17NA",
            offer_id="65304578CA01A12",
            status=AdobeSubscriptionStatus.INACTIVE.value,
        ),
        adobe_subscription_factory(
            subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="65304578CA01A12"
        ),
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mock_get_product_items_by_period.return_value = []

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_period.assert_not_called()
    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_not_called()


def test_add_missing_subscriptions_without_vendor_id(
    mock_mpt_client,
    mock_adobe_client,
    agreement,
    agreement_factory,
    assets_factory,
    adobe_customer_factory,
    adobe_subscription_factory,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mocked_agreement_syncer,
    mock_send_warning,
):
    adobe_subscriptions = [
        adobe_subscription_factory(subscription_id="a-sub-id", offer_id="65327701CA01A12"),
        adobe_subscription_factory(
            subscription_id="55feb5038045e0b1ebf026e7522e17NA",
            offer_id="65304578CA01A12",
            status=AdobeSubscriptionStatus.INACTIVE.value,
        ),
        adobe_subscription_factory(
            subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="65304578CA01A12"
        ),
    ]
    agreement = agreement_factory()
    agreement["subscriptions"].append({"id": "SUB-1234-5678", "status": "1004"})
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement
    mock_get_product_items_by_period.return_value = []

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_send_warning.assert_called_once_with(
        "Missing external IDs",
        "Missing external IDs for entitlements: SUB-1234-5678 "
        "in the agreement AGR-2119-4550-8674-5962",
    )
    mock_get_product_items_by_period.assert_not_called()
    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_not_called()


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_recreates_when_mpt_subscription_is_expired(
    items_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    expired_external_id = "1e5b9c974c4ea1bcabdb0fe697a2f1NA"
    adobe_subscriptions = [
        adobe_subscription_factory(subscription_id=expired_external_id, offer_id="65304578CA01A12"),
    ]
    agreement = agreement_factory()
    agreement["subscriptions"] = [agreement["subscriptions"][0]]
    agreement["subscriptions"][0]["status"] = SubscriptionStatus.EXPIRED.value
    agreement["assets"] = []
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 12.14}
    mock_item = items_factory()[0]
    mock_get_product_items_by_skus.return_value = [mock_item]
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_mpt_get_asset_template_by_name.assert_not_called()
    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_called_once()
    create_payload = mock_mpt_create_agreement_subscription.call_args[0][1]
    assert create_payload["externalIds"]["vendor"] == expired_external_id


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_scheduled(
    items_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    scheduled_external_id = "9e5b9c974c4ea1bcabdb0fe697a2f1NA"
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id=scheduled_external_id,
            offer_id="65304578CA01A12",
            current_quantity=0,
            renewal_quantity=10,
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            renewal_date="2025-08-05",
        ),
    ]
    agreement = agreement_factory()
    agreement["subscriptions"] = []
    agreement["assets"] = []
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 12.14}
    mock_get_product_items_by_skus.return_value = items_factory()
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_mpt_get_asset_template_by_name.assert_not_called()
    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_called_once()
    create_payload = mock_mpt_create_agreement_subscription.call_args[0][1]
    assert create_payload["status"] == "Active"
    assert create_payload["startDate"] == "2025-08-05"
    assert create_payload["commitmentDate"] == "2025-08-05"
    assert create_payload["externalIds"]["vendor"] == scheduled_external_id
    assert create_payload["lines"][0]["quantity"] == 10


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_scheduled_auto_renewal_disabled(
    items_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="9e5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="65304578CA01A12",
            current_quantity=0,
            renewal_quantity=0,
            autorenewal_enabled=False,
            status=AdobeSubscriptionStatus.SCHEDULED.value,
            renewal_date="2025-08-05",
        ),
    ]
    agreement = agreement_factory()
    agreement["subscriptions"] = []
    agreement["assets"] = []
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 12.14}
    mock_get_product_items_by_skus.return_value = items_factory()
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Expiring",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_mpt_create_agreement_subscription.assert_not_called()
    mock_mpt_create_asset.assert_not_called()
    mock_get_product_items_by_skus.assert_not_called()


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_active_auto_renewal_disabled(
    items_factory,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    active_external_id = "8e5b9c974c4ea1bcabdb0fe697a2f1NA"
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id=active_external_id,
            offer_id="65304578CA01A12",
            current_quantity=10,
            renewal_quantity=10,
            autorenewal_enabled=False,
            status=AdobeSubscriptionStatus.ACTIVE.value,
        ),
    ]
    agreement = agreement_factory()
    agreement["subscriptions"] = []
    agreement["assets"] = []
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.return_value = {"65304578CA01A12": 12.14}
    mock_get_product_items_by_skus.return_value = items_factory()
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Expiring",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_mpt_create_agreement_subscription.assert_called_once()
    create_payload = mock_mpt_create_agreement_subscription.call_args[0][1]
    assert create_payload["externalIds"]["vendor"] == active_external_id
    assert create_payload["autoRenew"] is False


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_scheduled_already_in_mpt(
    agreement_factory,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="65304578CA01A12",
            current_quantity=0,
            renewal_quantity=10,
            status=AdobeSubscriptionStatus.SCHEDULED.value,
        ),
    ]
    agreement = agreement_factory()
    agreement["assets"] = []
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._agreement = agreement

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_not_called()


@freeze_time("2025-07-24")
def test_add_missing_subscriptions(
    mocker,
    items_factory,
    mock_mpt_client,
    mock_setup_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_send_warning,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="65322572CAT1A10"
        ),
        adobe_subscription_factory(
            subscription_id="2e5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="65322572CAT1A13",
            current_quantity=7,
            renewal_quantity=10,
        ),
        adobe_subscription_factory(
            subscription_id="ae5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="75322572CAT1A11"
        ),
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.side_effect = [
        {
            "65322572CAT1A10": 12.14,
            "65322572CAT1A11": 11.14,
            "65322572CAT1A12": 10.14,
            "65322572CAT1A13": 9.14,
        },
        {"75322572CAT1A11": 22.14},
    ]
    mock_yearly_item = items_factory(item_id=193, external_vendor_id="65322572CA")[0]
    mock_one_time_item = items_factory(
        item_id=194,
        name="One time item",
        external_vendor_id="75322572CA",
        term_period=ItemTermsModel.ONE_TIME.value,
        term_model=ItemTermsModel.ONE_TIME.value,
    )[0]
    mock_mpt_get_asset_template_by_name.return_value = None
    mock_get_product_items_by_skus.return_value = [mock_yearly_item, mock_one_time_item]
    mock_get_product_items_by_period.return_value = [mock_yearly_item, mock_one_time_item]
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_skus.assert_called_once_with(
        mock_mpt_client, "PRD-1111-1111", {"65322572CA", "75322572CA"}
    )
    mock_get_product_items_by_period.assert_not_called()
    mock_mpt_get_asset_template_by_name.assert_called_once_with(
        mock_setup_client, "PRD-1111-1111", TEMPLATE_ASSET_DEFAULT
    )
    mock_mpt_create_asset.assert_called_once_with(
        mock_mpt_client,
        {
            "status": "Active",
            "name": "Asset for One time item",
            "agreement": {"id": "AGR-2119-4550-8674-5962"},
            "parameters": {
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "75322572CAT1A11"},
                    {"externalId": "currentQuantity", "value": "10"},
                    {"externalId": "usedQuantity", "value": "10"},
                ]
            },
            "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            "lines": [{"quantity": 10, "item": mock_one_time_item, "price": {"unitPP": 22.14}}],
            "startDate": "2019-05-20T22:49:55Z",
            "product": {"id": "PRD-1111-1111"},
            "buyer": {"id": "BUY-3731-7971"},
            "licensee": {"id": "LC-321-321-321"},
            "seller": {"id": "SEL-9121-8944"},
            "template": None,
        },
    )
    mock_mpt_create_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        {
            "status": "Active",
            "commitmentDate": "2026-10-11",
            "price": {
                "unitPP": {
                    "65322572CAT1A10": 12.14,
                    "65322572CAT1A11": 11.14,
                    "65322572CAT1A12": 10.14,
                    "65322572CAT1A13": 9.14,
                }
            },
            "parameters": {
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65322572CAT1A13"},
                    {"externalId": "currentQuantity", "value": "7"},
                    {"externalId": "renewalQuantity", "value": "10"},
                    {"externalId": "renewalDate", "value": "2026-10-11"},
                ]
            },
            "agreement": {"id": "AGR-2119-4550-8674-5962"},
            "buyer": {"id": "BUY-3731-7971"},
            "licensee": {"id": "LC-321-321-321"},
            "seller": {"id": "SEL-9121-8944"},
            "lines": [
                {
                    "quantity": 10,
                    "item": mock_yearly_item,
                    "price": {"unitPP": 9.14},
                }
            ],
            "name": ("Subscription for Awesome product"),
            "startDate": "2019-05-20T22:49:55Z",
            "externalIds": {"vendor": "2e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            "product": {"id": "PRD-1111-1111"},
            "autoRenew": True,
            "template": {"id": "TPL-1234", "name": "Renewing"},
        },
    )


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_fail_recovery_skus(
    mocker,
    adobe_customer_factory,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mocked_agreement_syncer,
    mock_notify_missing_discount_levels,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="2e5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="65304578CAT1A13"
        )
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mocked_agreement_syncer._adobe_customer["discounts"] = []
    mock_get_prices_for_skus.return_value = {
        "65304578CAT1A10": 12.14,
        "65304578CAT1A11": 11.14,
        "65304578CAT1A12": 10.14,
        "65304578CAT1A13": 9.14,
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_skus.assert_called_once()
    assert (
        mock_notify_missing_discount_levels.mock_calls
        == [
            mocker.call(
                "65304578CAT1A13",
                {
                    "customerId": "a-client-id",
                    "companyProfile": {
                        "companyName": "Migrated Company",
                        "preferredLanguage": "en-US",
                        "contacts": [
                            {
                                "firstName": "firstName",
                                "lastName": "lastName",
                                "email": "email",
                                "phoneNumber": "+18004449890",
                            }
                        ],
                        "address": {
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "city": "city",
                            "region": "region",
                            "postalCode": "postalCode",
                            "country": "US",
                            "phoneNumber": "+18004449890",
                        },
                    },
                    "discounts": [],
                    "cotermDate": "2024-01-23",
                    "globalSalesEnabled": False,
                },
            ),
            mocker.call(
                "65304578CAT1A13",
                {
                    "customerId": "a-client-id",
                    "companyProfile": {
                        "companyName": "Migrated Company",
                        "preferredLanguage": "en-US",
                        "contacts": [
                            {
                                "firstName": "firstName",
                                "lastName": "lastName",
                                "email": "email",
                                "phoneNumber": "+18004449890",
                            }
                        ],
                        "address": {
                            "addressLine1": "addressLine1",
                            "addressLine2": "addressLine2",
                            "city": "city",
                            "region": "region",
                            "postalCode": "postalCode",
                            "country": "US",
                            "phoneNumber": "+18004449890",
                        },
                    },
                    "discounts": [],
                    "cotermDate": "2024-01-23",
                    "globalSalesEnabled": False,
                },
            ),
        ]
        != []
    )


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_deployment(
    items_factory,
    mock_mpt_client,
    mock_setup_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_send_warning,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    fulfillment_parameters_factory,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="1e5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="65322572CAT1A10",
            deployment_id="deploymentId",
        ),
        adobe_subscription_factory(
            subscription_id="2e5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="65322572CAT1A13",
            deployment_id="deploymentId",
        ),
        adobe_subscription_factory(
            subscription_id="ae5b9c974c4ea1bcabdb0fe697a2f1NA",
            offer_id="75322572CAT1A11",
            deployment_id="deploymentId",
        ),
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()
    mock_get_prices_for_skus.side_effect = [
        {
            "65322572CAT1A10": 12.14,
            "65322572CAT1A11": 11.14,
            "65322572CAT1A12": 10.14,
            "65322572CAT1A13": 9.14,
        },
        {"75322572CAT1A11": 22.14},
    ]
    mock_yearly_item = items_factory(item_id=193, external_vendor_id="65322572CA")[0]
    mock_one_time_item = items_factory(
        item_id=194,
        name="One time item",
        external_vendor_id="75322572CA",
        term_period=ItemTermsModel.ONE_TIME.value,
        term_model=ItemTermsModel.ONE_TIME.value,
    )[0]
    mock_get_product_items_by_skus.return_value = [mock_yearly_item, mock_one_time_item]
    agreement = agreement_factory(
        fulfillment_parameters=fulfillment_parameters_factory(deployment_id="deploymentId")
    )
    mocked_agreement_syncer._agreement = agreement
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }
    mock_mpt_get_asset_template_by_name.return_value = {"id": "fake_id", "name": "fake_name"}

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_skus.assert_called_once_with(
        mock_mpt_client, "PRD-1111-1111", {"65322572CA", "75322572CA"}
    )
    mock_mpt_get_asset_template_by_name.assert_called_once_with(
        mock_setup_client, "PRD-1111-1111", TEMPLATE_ASSET_DEFAULT
    )
    mock_mpt_create_asset.assert_called_once_with(
        mock_mpt_client,
        {
            "status": "Active",
            "name": "Asset for One time item",
            "agreement": {"id": "AGR-2119-4550-8674-5962"},
            "parameters": {
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "75322572CAT1A11"},
                    {"externalId": "currentQuantity", "value": "10"},
                    {"externalId": "usedQuantity", "value": "10"},
                ]
            },
            "externalIds": {"vendor": "ae5b9c974c4ea1bcabdb0fe697a2f1NA"},
            "lines": [{"quantity": 10, "item": mock_one_time_item, "price": {"unitPP": 22.14}}],
            "startDate": "2019-05-20T22:49:55Z",
            "product": {"id": "PRD-1111-1111"},
            "buyer": {"id": "BUY-3731-7971"},
            "licensee": {"id": "LC-321-321-321"},
            "seller": {"id": "SEL-9121-8944"},
            "template": {"id": "fake_id", "name": "fake_name"},
        },
    )
    mock_mpt_create_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        {
            "status": "Active",
            "commitmentDate": "2026-10-11",
            "price": {
                "unitPP": {
                    "65322572CAT1A10": 12.14,
                    "65322572CAT1A11": 11.14,
                    "65322572CAT1A12": 10.14,
                    "65322572CAT1A13": 9.14,
                }
            },
            "parameters": {
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65322572CAT1A13"},
                    {"externalId": "currentQuantity", "value": "10"},
                    {"externalId": "renewalQuantity", "value": "10"},
                    {"externalId": "renewalDate", "value": "2026-10-11"},
                ]
            },
            "agreement": {"id": "AGR-2119-4550-8674-5962"},
            "buyer": {"id": "BUY-3731-7971"},
            "licensee": {"id": "LC-321-321-321"},
            "seller": {"id": "SEL-9121-8944"},
            "lines": [
                {
                    "quantity": 10,
                    "item": mock_yearly_item,
                    "price": {"unitPP": 9.14},
                }
            ],
            "name": "Subscription for Awesome product",
            "startDate": "2019-05-20T22:49:55Z",
            "externalIds": {"vendor": "2e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            "product": {"id": "PRD-1111-1111"},
            "autoRenew": True,
            "template": {"id": "TPL-1234", "name": "Renewing"},
        },
    )


@freeze_time("2025-07-27")
def test_add_missing_subscriptions_wrong_currency(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mock_send_exception,
    adobe_customer_factory,
    mock_send_warning,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="2e5b9c974c4ea1bcabdb0fe697a2f1NA",
            currency_code="GBP",
            offer_id="65322572CAT1A13",
        )
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory()

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_skus.assert_called_once_with(
        mock_mpt_client, "PRD-1111-1111", {"65322572CA"}
    )
    mock_adobe_client.update_subscription.assert_called_once_with(
        "AUT-1234-5678", "a-client-id", "2e5b9c974c4ea1bcabdb0fe697a2f1NA", auto_renewal=False
    )
    mock_send_exception.assert_called_once_with(
        title="Price currency mismatch detected!",
        text="{'subscriptionId': '2e5b9c974c4ea1bcabdb0fe697a2f1NA', 'offerId': '65322572CAT1A13', "
        "'currentQuantity': 10, 'usedQuantity': 10, 'currencyCode': 'GBP', 'autoRenewal': "
        "{'enabled': True, 'renewalQuantity': 10}, 'creationDate': "
        "'2019-05-20T22:49:55Z', 'renewalDate': '2026-10-11', 'status': "
        "'1000', 'deploymentId': ''}",
    )
    mock_mpt_create_asset.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_not_called()


def test_process_orphaned_deployment_subscriptions_none(
    mock_adobe_client,
    agreement_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    fulfillment_parameters_factory,
    mock_get_prices_for_skus,
    mock_check_update_airtable_missing_deployments,
    mocked_agreement_syncer,
    adobe_subscription_factory,
    adobe_customer_factory,
    subscriptions_factory,
):
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreement = agreement_factory(
        assets=[],
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes",
            deployment_id="deployment-id",
        ),
        subscriptions=subscriptions_factory(
            subscription_id="mpt_subscription_id",
            adobe_subscription_id="specific_subscription_id",
        ),
    )
    mock_get_agreements_by_customer_deployments.return_value = [deployment_agreement]
    adobe_subscription = adobe_subscription_factory(
        subscription_id="specific_subscription_id",
        deployment_id="deployment-id",
    )
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_adobe_client.update_subscription.assert_not_called()


def test_process_orphaned_deployment_subscriptions_error(
    mock_adobe_client,
    agreement_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    fulfillment_parameters_factory,
    mock_get_prices_for_skus,
    mock_check_update_airtable_missing_deployments,
    mocked_agreement_syncer,
    adobe_subscription_factory,
    adobe_customer_factory,
    mock_send_exception,
    caplog,
):
    mock_adobe_client.update_subscription.side_effect = Exception("Boom!")
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreement = agreement_factory(
        assets=[],
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id="deployment_id"
        ),
    )
    mock_get_agreements_by_customer_deployments.return_value = [deployment_agreement]
    adobe_subscription = adobe_subscription_factory(
        subscription_id="specific_subscription_id", deployment_id="deployment-id"
    )
    mocked_agreement_syncer._adobe_subscriptions = [adobe_subscription]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)

    mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_adobe_client.update_subscription.assert_called_once_with(
        "AUT-1234-5678", "a-client-id", "specific_subscription_id", auto_renewal=False
    )
    mock_send_exception.assert_called_once_with(
        "Error disabling auto-renewal for orphaned Adobe subscription specific_subscription_id.",
        "Boom!",
    )


@pytest.mark.parametrize(
    "subscription_status",
    [AdobeSubscriptionStatus.INACTIVE.value, AdobeSubscriptionStatus.PENDING.value],
)
def test_process_orphaned_deployment_subscriptions_skip_on_status(
    subscription_status,
    mock_adobe_client,
    agreement_factory,
    mock_add_missing_subscriptions_and_assets,
    mock_get_agreements_by_customer_deployments,
    fulfillment_parameters_factory,
    mock_get_prices_for_skus,
    mock_check_update_airtable_missing_deployments,
    mocked_agreement_syncer,
    adobe_subscription_factory,
    adobe_customer_factory,
    caplog,
):
    """Test that orphaned subscriptions with inactive/1004 or pending/1002 status are skipped."""
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreement = agreement_factory(
        assets=[],
        status=AgreementStatus.ACTIVE.value,
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id="deployment_id"
        ),
    )
    mock_get_agreements_by_customer_deployments.return_value = [deployment_agreement]
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="inactive_subscription_id",
            deployment_id="deployment-id",
            autorenewal_enabled=True,
            status=subscription_status,
        ),
    ]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)

    with caplog.at_level(logging.INFO):
        mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_adobe_client.update_subscription.assert_not_called()
    assert "Skipping orphaned subscription inactive_subscription_id" in caplog.text


def test_process_orphaned_deployment_subscriptions_skip_autorenewal_false_with_logging(
    mock_adobe_client,
    agreement_factory,
    mock_get_agreements_by_customer_deployments,
    fulfillment_parameters_factory,
    mock_get_prices_for_skus,
    mock_check_update_airtable_missing_deployments,
    mocked_agreement_syncer,
    adobe_subscription_factory,
    adobe_customer_factory,
    caplog,
):
    """Test that orphaned subscriptions with auto-renewal disabled are skipped and logged."""
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]
    deployment_agreement = agreement_factory(
        assets=[],
        status=AgreementStatus.ACTIVE.value,
        fulfillment_parameters=fulfillment_parameters_factory(
            global_customer="yes", deployment_id="deployment_id"
        ),
    )
    mock_get_agreements_by_customer_deployments.return_value = [deployment_agreement]
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="no_autorenewal_subscription_id",
            deployment_id="deployment-id",
            autorenewal_enabled=False,
            status=AdobeSubscriptionStatus.ACTIVE.value,
        ),
    ]
    mocked_agreement_syncer._adobe_customer = adobe_customer_factory(global_sales_enabled=True)

    with caplog.at_level(logging.INFO):
        mocked_agreement_syncer.sync(sync_prices=True)  # act

    mock_adobe_client.update_subscription.assert_not_called()
    assert "Skipping orphaned subscription no_autorenewal_subscription_id" in caplog.text
    assert "(auto-renewal: False, status: 1000)" in caplog.text


def test_sync_agreement_without_subscriptions(
    mocked_agreement_syncer,
    mock_mpt_client,
    mock_adobe_client,
    mock_agreement,
    caplog,
    mock_mpt_get_agreement,
):
    mock_adobe_client.get_subscriptions.return_value = {"items": []}
    agreement = mock_agreement
    mock_mpt_get_agreement.return_value = mock_agreement

    with caplog.at_level(logging.INFO):
        sync_agreement(
            mock_mpt_client, mock_adobe_client, agreement, dry_run=True, sync_prices=True
        )  # act

    assert "Skipping price sync - no subscriptions found for the customer" in caplog.text


@freeze_time("2025-07-24")
def test_add_missing_subscriptions_without_price(
    mocker,
    items_factory,
    mock_mpt_client,
    mock_setup_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    mock_send_warning,
    mock_get_prices_for_skus,
    adobe_subscription_factory,
    mock_get_product_items_by_skus,
    mock_get_product_items_by_period,
    mock_mpt_create_asset,
    mock_mpt_create_agreement_subscription,
    mock_mpt_get_asset_template_by_name,
    mock_get_template_data_by_adobe_subscription,
    mocked_agreement_syncer,
):
    adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id="2e5b9c974c4ea1bcabdb0fe697a2f1NA", offer_id="65322572CAT1A13"
        ),
    ]
    mocked_agreement_syncer._adobe_subscriptions = adobe_subscriptions
    mocked_agreement_syncer._customer = adobe_customer_factory()
    mock_get_prices_for_skus.side_effect = [
        {},
    ]
    mock_yearly_item = items_factory(item_id=193, external_vendor_id="65322572CA")[0]
    mock_one_time_item = items_factory(
        item_id=194,
        name="One time item",
        external_vendor_id="75322572CA",
        term_period=ItemTermsModel.ONE_TIME.value,
        term_model=ItemTermsModel.ONE_TIME.value,
    )[0]
    mock_mpt_get_asset_template_by_name.return_value = None
    mock_get_product_items_by_skus.return_value = [mock_yearly_item, mock_one_time_item]
    mock_get_product_items_by_period.return_value = [mock_yearly_item, mock_one_time_item]
    mock_get_template_data_by_adobe_subscription.return_value = {
        "id": "TPL-1234",
        "name": "Renewing",
    }

    mocked_agreement_syncer._add_missing_subscriptions_and_assets()  # act

    mock_get_product_items_by_skus.assert_called_once_with(
        mock_mpt_client, "PRD-1111-1111", {"65322572CA"}
    )
    mock_get_product_items_by_period.assert_not_called()
    mock_mpt_create_agreement_subscription.assert_called_once_with(
        mock_mpt_client,
        {
            "status": "Active",
            "commitmentDate": "2026-10-11",
            "price": {"unitPP": {}},
            "parameters": {
                "fulfillment": [
                    {"externalId": "adobeSKU", "value": "65322572CAT1A13"},
                    {"externalId": "currentQuantity", "value": "10"},
                    {"externalId": "renewalQuantity", "value": "10"},
                    {"externalId": "renewalDate", "value": "2026-10-11"},
                ]
            },
            "agreement": {"id": "AGR-2119-4550-8674-5962"},
            "buyer": {"id": "BUY-3731-7971"},
            "licensee": {"id": "LC-321-321-321"},
            "seller": {"id": "SEL-9121-8944"},
            "lines": [
                {
                    "quantity": 10,
                    "item": mock_yearly_item,
                }
            ],
            "name": ("Subscription for Awesome product"),
            "startDate": "2019-05-20T22:49:55Z",
            "externalIds": {"vendor": "2e5b9c974c4ea1bcabdb0fe697a2f1NA"},
            "product": {"id": "PRD-1111-1111"},
            "autoRenew": True,
            "template": {"id": "TPL-1234", "name": "Renewing"},
        },
    )


def test_check_update_airtable_missing_deployments(
    mocker,
    agreement_factory,
    mock_send_warning,
    mock_airtable_base_info,
    adobe_deployment_factory,
    adobe_subscription_factory,
    fulfillment_parameters_factory,
    mock_get_gc_agreement_deployments_by_main_agreement,
    mocked_agreement_syncer,
    mock_get_gc_agreement_deployment_model,
):
    deployments = [
        get_gc_agreement_deployment_model(AirTableBaseInfo(api_key="api-key", base_id="base-id"))(
            deployment_id=f"{i}"
        )
        for i in range(1, 4)
    ]
    mock_get_gc_agreement_deployments_by_main_agreement.return_value = deployments
    agreement = agreement_factory(fulfillment_parameters=fulfillment_parameters_factory())
    mocked_agreement_syncer._agreement = agreement
    adobe_deployments = [
        adobe_deployment_factory(deployment_id=f"deployment-{i}") for i in range(1, 4)
    ]
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(
            subscription_id=f"subscriptionId{i}", deployment_id=f"deployment-{i}"
        )
        for i in range(3)
    ]
    mocker.patch(
        "adobe_vipm.airtable.models.get_transfer_by_authorization_membership_or_customer",
        side_effect=[
            mocker.MagicMock(
                name="Transfer", membership_id="membership_id", transfer_id="transfer_id"
            )
            for _ in range(2)
        ]
        + [None],
        spec=True,
    )

    mocked_agreement_syncer._check_update_airtable_missing_deployments(adobe_deployments)  # act

    assert mock_get_gc_agreement_deployment_model.mock_calls[:2] == [
        mocker.call(
            deployment_id="deployment-1",
            main_agreement_id="AGR-2119-4550-8674-5962",
            account_id="ACC-9121-8944",
            seller_id="SEL-9121-8944",
            product_id="PRD-1111-1111",
            membership_id="membership_id",
            transfer_id="transfer_id",
            status="pending",
            customer_id=mocked_agreement_syncer._adobe_customer["customerId"],
            deployment_currency="USD",
            deployment_country="DE",
            licensee_id="LC-321-321-321",
        ),
        mocker.call(
            deployment_id="deployment-2",
            main_agreement_id="AGR-2119-4550-8674-5962",
            account_id="ACC-9121-8944",
            seller_id="SEL-9121-8944",
            product_id="PRD-1111-1111",
            membership_id="membership_id",
            transfer_id="transfer_id",
            status="pending",
            customer_id=mocked_agreement_syncer._adobe_customer["customerId"],
            deployment_currency="USD",
            deployment_country="DE",
            licensee_id="LC-321-321-321",
        ),
    ]
    assert mock_get_gc_agreement_deployment_model.mock_calls[2][0] == "batch_save"
    assert len(mock_get_gc_agreement_deployment_model.mock_calls[2].args[0]) == 2
    mock_send_warning.assert_called_once()


def test_check_update_airtable_missing_deployments_none(
    agreement_factory,
    mock_send_warning,
    mock_airtable_base_info,
    adobe_subscription_factory,
    mock_create_gc_agreement_deployments,
    mock_get_gc_agreement_deployments_by_main_agreement,
    mocked_agreement_syncer,
):
    deployments = [
        get_gc_agreement_deployment_model(AirTableBaseInfo(api_key="api-key", base_id="base-id"))(
            deployment_id=f"deployment-{i}"
        )
        for i in range(1, 4)
    ]
    mock_get_gc_agreement_deployments_by_main_agreement.return_value = deployments
    mocked_agreement_syncer._adobe_subscriptions = [
        adobe_subscription_factory(subscription_id=f"subscriptionId{i}") for i in range(4)
    ]

    mocked_agreement_syncer._check_update_airtable_missing_deployments([
        {"deploymentId": "deployment-1"},
        {"deploymentId": "deployment-2"},
        {"deploymentId": "deployment-3"},
    ])  # act

    mock_create_gc_agreement_deployments.assert_not_called()
    mock_send_warning.assert_not_called()


def test_not_syncing_unknown_products(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    mocked_agreement_syncer,
    caplog,
    mock_mpt_get_agreement,
):
    mock_get_customer_or_process_lost_customer = mocker.patch(
        "adobe_vipm.flows.sync.agreement.get_customer_or_process_lost_customer", spec=True
    )
    agreement = agreement_factory()
    agreement["product"]["id"] = "NOT_CONFIGURED_PRODUCT"
    mock_mpt_get_agreement.return_value = agreement

    sync_agreement(
        mock_mpt_client, mock_adobe_client, agreement, dry_run=False, sync_prices=True
    )  # act

    mock_get_customer_or_process_lost_customer.assert_not_called()
    assert caplog.messages == ["Product NOT_CONFIGURED_PRODUCT not in MPT_PRODUCTS_IDS. Skipping."]


@freeze_time("2024-11-09")
@pytest.mark.parametrize("dry_run", [True, False])
def test_sync_agreements_by_3yc_end_date(
    mock_mpt_client,
    agreement_factory,
    dry_run,
    mock_mpt_get_agreements_by_query,
    mock_sync_agreement,
    mock_agreement,
    mock_adobe_client,
):
    mock_mpt_get_agreements_by_query.return_value = [mock_agreement]

    sync_agreements_by_3yc_end_date(mock_mpt_client, mock_adobe_client, dry_run=dry_run)  # act

    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=dry_run, sync_prices=True
    )
    mock_mpt_get_agreements_by_query.assert_called_once_with(
        mock_mpt_client,
        "eq(status,'Active')&"
        "in(product.id,(PRD-1111-1111,PRD-3333-3333))&"
        "any(parameters.fulfillment,and(eq(externalId,'3YCEndDate'),eq(displayValue,'2024-11-08')))&"
        "any(parameters.fulfillment,and(eq(externalId,'lastSyncDate'),ne(displayValue,'2024-11-09')))&"
        "select=lines,parameters,assets,subscriptions,product,listing",
    )


@freeze_time("2025-06-16")
@pytest.mark.parametrize("dry_run", [True, False])
def test_sync_agreements_by_coterm_date(
    mocker,
    mock_mpt_client,
    agreement_factory,
    dry_run,
    mock_mpt_get_agreements_by_query,
    mock_sync_agreement,
    mock_agreement,
    mock_adobe_client,
):
    mock_mpt_get_agreements_by_query.return_value = [mock_agreement]

    sync_agreements_by_coterm_date(mock_mpt_client, mock_adobe_client, dry_run=dry_run)  # act

    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=dry_run, sync_prices=True
    )
    mock_mpt_get_agreements_by_query.assert_called_once_with(
        mock_mpt_client,
        "eq(status,'Active')&"
        "in(product.id,(PRD-1111-1111,PRD-3333-3333))&"
        "any(parameters.fulfillment,and(eq(externalId,'cotermDate'),eq(displayValue,'2025-06-15')))&"
        "any(parameters.fulfillment,and(eq(externalId,'lastSyncDate'),ne(displayValue,'2025-06-16')))&"
        "select=lines,parameters,assets,subscriptions,product,listing",
    )


@freeze_time("2025-07-16")
@pytest.mark.parametrize("dry_run", [True, False])
def test_sync_agreements_by_renewal_date(
    mock_mpt_client,
    agreement_factory,
    dry_run,
    mock_mpt_get_agreements_by_query,
    mock_sync_agreement,
    mock_adobe_client,
    mock_agreement,
):
    mock_mpt_get_agreements_by_query.return_value = [mock_agreement]

    sync_agreements_by_renewal_date(mock_mpt_client, mock_adobe_client, dry_run=dry_run)  # act

    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=dry_run, sync_prices=True
    )
    mock_mpt_get_agreements_by_query.assert_called_once_with(
        mock_mpt_client,
        "eq(status,'Active')&"
        "in(product.id,(PRD-1111-1111,PRD-3333-3333))&"
        "any(subscriptions,any(parameters.fulfillment,and(eq(externalId,'renewalDate'),in(displayValue,(2026-07-15,2026-06-15,2026-05-15,2026-04-15,2026-03-15,2026-02-15,2026-01-15,2025-12-15,2025-11-15,2025-10-15,2025-09-15,2025-08-15,2025-07-15,2025-06-15,2025-05-15,2025-04-15,2025-03-15,2025-02-15,2025-01-15,2024-12-15,2024-11-15,2024-10-15,2024-09-15,2024-08-15)))))&"
        "any(parameters.fulfillment,and(eq(externalId,'lastSyncDate'),ne(displayValue,'2025-07-16')))&"
        "select=lines,parameters,assets,subscriptions,product,listing",
    )


@pytest.mark.parametrize(
    "status",
    [
        constants.ThreeYearCommitmentStatus.ACCEPTED,
        constants.ThreeYearCommitmentStatus.REQUESTED,
    ],
)
def test_sync_agreements_by_3yc_enroll_status_status(
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_commitment_factory,
    agreement_factory,
    status,
    mock_sync_agreement,
    mock_agreement,
    mock_get_agreements_by_3yc_commitment_request_invitation,
):
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        commitment=adobe_commitment_factory(status=status)
    )

    sync_agreements_by_3yc_enroll_status(mock_mpt_client, mock_adobe_client, dry_run=False)  # act

    mock_get_agreements_by_3yc_commitment_request_invitation.assert_called_once_with(
        mock_mpt_client, constants.THREE_YC_TEMP_3YC_STATUSES
    )
    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=False, sync_prices=True
    )


@pytest.mark.parametrize(
    "status",
    [
        constants.ThreeYearCommitmentStatus.COMMITTED,
        constants.ThreeYearCommitmentStatus.ACTIVE,
        constants.ThreeYearCommitmentStatus.DECLINED,
        constants.ThreeYearCommitmentStatus.NONCOMPLIANT,
        constants.ThreeYearCommitmentStatus.EXPIRED,
    ],
)
def test_sync_agreements_by_3yc_enroll_status_full(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_commitment_factory,
    agreement_factory,
    status,
    mock_mpt_update_agreement,
    mock_sync_agreement,
    mock_agreement,
    mock_get_agreements_by_3yc_commitment_request_invitation,
):
    mock_get_agreements_by_3yc_commitment_request_invitation.return_value = [mock_agreement]
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        commitment=adobe_commitment_factory(status=status)
    )

    sync_agreements_by_3yc_enroll_status(mock_mpt_client, mock_adobe_client, dry_run=False)  # act

    mock_get_agreements_by_3yc_commitment_request_invitation.assert_called_once_with(
        mock_mpt_client, constants.THREE_YC_TEMP_3YC_STATUSES
    )
    mock_mpt_update_agreement.assert_not_called()
    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=False, sync_prices=True
    )


def test_sync_agreements_by_3yc_enroll_status_status_error(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_commitment_factory,
    agreement_factory,
    caplog,
    mock_sync_agreement,
):
    mocker.patch(
        "adobe_vipm.flows.sync.agreement.get_agreements_by_3yc_commitment_request_invitation",
        side_effect=MPTAPIError(400, {"rql_validation": ["Value has to be a non empty array."]}),
        autospec=True,
    )
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        commitment=adobe_commitment_factory(status=constants.ThreeYearCommitmentStatus.EXPIRED)
    )

    with pytest.raises(MPTAPIError):
        sync_agreements_by_3yc_enroll_status(mock_mpt_client, mock_adobe_client, dry_run=False)

    assert "Unknown exception getting agreements by 3YC enroll status" in caplog.text
    mock_sync_agreement.assert_not_called()


def test_sync_agreements_by_3yc_enroll_status_error_sync(
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_commitment_factory,
    agreement_factory,
    caplog,
    mock_mpt_update_agreement,
    mock_sync_agreement,
    mock_agreement,
    mock_get_agreements_by_3yc_commitment_request_invitation,
):
    mock_get_agreements_by_3yc_commitment_request_invitation.return_value = [mock_agreement]
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        commitment=adobe_commitment_factory(status=constants.ThreeYearCommitmentStatus.COMMITTED)
    )
    mock_sync_agreement.side_effect = AuthorizationNotFoundError(
        "Authorization with uk/id ID not found."
    )

    sync_agreements_by_3yc_enroll_status(mock_mpt_client, mock_adobe_client, dry_run=False)  # act

    mock_get_agreements_by_3yc_commitment_request_invitation.assert_called_once_with(
        mock_mpt_client, constants.THREE_YC_TEMP_3YC_STATUSES
    )
    mock_mpt_update_agreement.assert_not_called()
    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=False, sync_prices=True
    )
    assert "Authorization with uk/id ID not found." in caplog.text


def test_sync_agreements_by_3yc_enroll_status_error_sync_unkn(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    adobe_customer_factory,
    adobe_commitment_factory,
    agreement_factory,
    caplog,
    mock_mpt_update_agreement,
    mock_sync_agreement,
    mock_agreement,
    mock_get_agreements_by_3yc_commitment_request_invitation,
):
    mock_get_agreements_by_3yc_commitment_request_invitation.return_value = [
        mock_agreement,
        mock_agreement,
    ]
    mock_adobe_client.get_customer.return_value = adobe_customer_factory(
        commitment=adobe_commitment_factory(status=constants.ThreeYearCommitmentStatus.COMMITTED)
    )
    mock_sync_agreement.side_effect = Exception(
        "Unknown exception getting agreements by 3YC enroll status"
    )

    sync_agreements_by_3yc_enroll_status(mock_mpt_client, mock_adobe_client, dry_run=False)  # act

    mock_get_agreements_by_3yc_commitment_request_invitation.assert_called_once_with(
        mock_mpt_client, constants.THREE_YC_TEMP_3YC_STATUSES
    )
    mock_mpt_update_agreement.assert_not_called()
    mock_sync_agreement.assert_has_calls([
        mocker.call(
            mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=False, sync_prices=True
        ),
        mocker.call(
            mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=False, sync_prices=True
        ),
    ])
    assert (
        "Unknown exception synchronizing 3YC enroll status for agreement AGR-2119-4550-8674-5962"
        in caplog.text
    )
    assert caplog.messages == [
        "Unknown exception synchronizing 3YC enroll status for agreement AGR-2119-4550-8674-5962",
        "Unknown exception synchronizing 3YC enroll status for agreement AGR-2119-4550-8674-5962",
    ]


@pytest.mark.parametrize("dry_run", [True, False])
def test_sync_agreements_by_agreement_ids(
    mocker,
    mock_mpt_client,
    agreement_factory,
    dry_run,
    mock_sync_agreement,
    mock_agreement,
    mock_adobe_client,
):
    mocker.patch(
        "mpt_extension_sdk.mpt_http.mpt.get_agreements_by_ids", return_value=[mock_agreement]
    )

    sync_agreements_by_agreement_ids(
        mock_mpt_client,
        mock_adobe_client,
        [mock_agreement["id"]],
        dry_run=dry_run,
        sync_prices=False,
    )  # act

    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=dry_run, sync_prices=False
    )


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("sync_prices", [True, False])
def test_sync_all_agreements(
    mocker,
    mock_mpt_client,
    agreement_factory,
    mock_sync_agreement,
    mock_adobe_client,
    mock_agreement,
    dry_run,
    sync_prices,
):
    mocker.patch("mpt_extension_sdk.mpt_http.mpt.get_all_agreements", return_value=[mock_agreement])

    sync_all_agreements(
        mock_mpt_client, mock_adobe_client, dry_run=dry_run, sync_prices=sync_prices
    )  # act

    mock_sync_agreement.assert_called_once_with(
        mock_mpt_client, mock_adobe_client, mock_agreement, dry_run=dry_run, sync_prices=sync_prices
    )


def test_get_customer_or_process_lost_customer(
    mock_mpt_client, mock_adobe_client, agreement, adobe_customer_factory
):
    mock_adobe_customer = adobe_customer_factory()
    mock_adobe_client.get_customer.return_value = mock_adobe_customer

    result = get_customer_or_process_lost_customer(
        mock_mpt_client, mock_adobe_client, agreement, "fake_customer_id", dry_run=False
    )

    assert result == mock_adobe_customer
    mock_adobe_client.get_customer.assert_called_once_with("AUT-4785-7184", "fake_customer_id")


def test_get_customer_or_process_lost_customer_error(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    mock_send_warning,
    mock_mpt_terminate_subscription,
    mock_get_agreements_by_customer_deployments,
    agreement,
    adobe_customer_factory,
):
    mock_adobe_client.get_customer.side_effect = [
        AdobeAPIError(400, {"code": AdobeErrorCode.INVALID_CUSTOMER.value, "message": "Test error"})
    ]
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]

    result = get_customer_or_process_lost_customer(
        mock_mpt_client, mock_adobe_client, agreement, "fake_customer_id", dry_run=False
    )

    assert result is None
    mock_adobe_client.get_customer.assert_called_once_with("AUT-4785-7184", "fake_customer_id")
    mock_send_warning.assert_called_once()
    mock_mpt_terminate_subscription.assert_has_calls([
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
        mocker.call(mock_mpt_client, "SUB-1000-2000-3000", "Suspected Lost Customer"),
    ])
    mock_get_agreements_by_customer_deployments.assert_called_once()


def test_get_customer_or_process_lost_customer_deployment_error(
    mocker,
    mock_mpt_client,
    mock_adobe_client,
    mock_send_warning,
    mock_send_exception,
    mock_mpt_terminate_subscription,
    mock_get_agreements_by_customer_deployments,
    agreement,
    adobe_customer_factory,
):
    mock_adobe_client.get_customer.side_effect = [
        AdobeAPIError(400, {"code": AdobeErrorCode.INVALID_CUSTOMER.value, "message": "Test error"})
    ]
    mock_adobe_client.get_customer_deployments_active_status.side_effect = [
        AdobeAPIError(
            500,
            {
                "code": AdobeDeploymentStatus.INACTIVE.value,
                "message": "Inactive or generic failure",
            },
        )
    ]

    result = get_customer_or_process_lost_customer(
        mock_mpt_client, mock_adobe_client, agreement, "fake_customer_id", dry_run=False
    )

    assert result is None
    mock_adobe_client.get_customer.assert_called_once_with("AUT-4785-7184", "fake_customer_id")
    mock_send_warning.assert_called_once()
    mock_send_exception.assert_called_once()


def test_get_customer_or_process_lost_customer_dry_run(
    mock_mpt_client,
    mock_adobe_client,
    mock_send_exception,
    mock_mpt_terminate_subscription,
    mock_get_agreements_by_customer_deployments,
    agreement,
    adobe_customer_factory,
):
    mock_adobe_client.get_customer.side_effect = [
        AdobeAPIError(400, {"code": AdobeErrorCode.INVALID_CUSTOMER.value, "message": "Test error"})
    ]
    mock_adobe_client.get_customer_deployments_active_status.return_value = [
        {
            "deploymentId": "deployment-id",
            "status": "1000",
            "companyProfile": {"address": {"country": "DE"}},
        }
    ]

    result = get_customer_or_process_lost_customer(
        mock_mpt_client, mock_adobe_client, agreement, "fake_customer_id", dry_run=True
    )

    assert result is None
    mock_adobe_client.get_customer.assert_called_once_with("AUT-4785-7184", "fake_customer_id")
    mock_send_exception.assert_not_called()
    mock_mpt_terminate_subscription.assert_not_called()


def _build_agreement_syncer(mock_mpt_client, mock_adobe_client, agreement_factory, adobe_customer):
    return AgreementSyncer(
        mock_mpt_client,
        mock_adobe_client,
        agreement_factory(),
        adobe_customer,
        [],
        dry_run=False,
    )


def test_update_3yc_commitment_parameters_with_commitment(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
):
    customer = adobe_customer_factory(
        commitment=adobe_commitment_factory(licenses=9, consumables=1220)
    )
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_commitment_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCEnrollStatus", "value": "COMMITTED"},
            {"externalId": "3YCStartDate", "value": "2024-01-01"},
            {"externalId": "3YCEndDate", "value": "2025-01-01"},
            {"externalId": "3YCMinLicenses", "value": "9"},
            {"externalId": "3YCMinConsumables", "value": "1220"},
        ],
    }


def test_update_3yc_commitment_parameters_without_commitment(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
):
    customer = adobe_customer_factory()
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_commitment_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCEnrollStatus", "value": None},
            {"externalId": "3YCStartDate", "value": None},
            {"externalId": "3YCEndDate", "value": None},
            {"externalId": "3YCMinLicenses", "value": ""},
            {"externalId": "3YCMinConsumables", "value": ""},
        ],
    }


def test_update_3yc_commitment_parameters_preserves_existing_parameters(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
):
    customer = adobe_customer_factory(
        commitment=adobe_commitment_factory(licenses=5, consumables=10)
    )
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {
        "ordering": [{"externalId": "companyName", "value": "ACME"}],
        "fulfillment": [{"externalId": "cotermDate", "value": "2025-04-04"}],
    }

    syncer._update_3yc_commitment_parameters(customer, parameters)  # act

    assert parameters["ordering"][0] == {"externalId": "companyName", "value": "ACME"}
    assert parameters["fulfillment"][0] == {"externalId": "cotermDate", "value": "2025-04-04"}
    assert {"externalId": "3YCEnrollStatus", "value": "COMMITTED"} in parameters["fulfillment"]


def test_update_3yc_commitment_request_parameters_with_request(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
):
    customer = adobe_customer_factory(
        commitment_request=adobe_commitment_factory(licenses=4, consumables=8, status="REQUESTED")
    )
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_commitment_request_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCCommitmentRequestStatus", "value": "REQUESTED"},
            {"externalId": "3YCCommitmentRequestStartDate", "value": "2024-01-01"},
            {"externalId": "3YCCommitmentRequestEndDate", "value": "2025-01-01"},
            {"externalId": "3YCCommitmentRequestLicenses", "value": "4"},
            {"externalId": "3YCCommitmentRequestConsumables", "value": "8"},
        ],
    }


def test_update_3yc_commitment_request_parameters_without_request(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
):
    customer = adobe_customer_factory()
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_commitment_request_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCCommitmentRequestStatus", "value": None},
            {"externalId": "3YCCommitmentRequestStartDate", "value": None},
            {"externalId": "3YCCommitmentRequestEndDate", "value": None},
            {"externalId": "3YCCommitmentRequestLicenses", "value": ""},
            {"externalId": "3YCCommitmentRequestConsumables", "value": ""},
        ],
    }


def test_update_3yc_recommitment_request_parameters_with_request(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
    adobe_commitment_factory,
):
    customer = adobe_customer_factory(
        recommitment_request=adobe_commitment_factory(licenses=6, consumables=12, status="ACCEPTED")
    )
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_recommitment_request_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCRecommitmentRequestStatus", "value": "ACCEPTED"},
            {"externalId": "3YCRecommitmentRequestStartDate", "value": "2024-01-01"},
            {"externalId": "3YCRecommitmentRequestEndDate", "value": "2025-01-01"},
            {"externalId": "3YCRecommitmentRequestLicenses", "value": "6"},
            {"externalId": "3YCRecommitmentRequestConsumables", "value": "12"},
        ],
    }


def test_update_3yc_recommitment_request_parameters_without_request(
    mock_mpt_client,
    mock_adobe_client,
    agreement_factory,
    adobe_customer_factory,
):
    customer = adobe_customer_factory()
    syncer = _build_agreement_syncer(
        mock_mpt_client, mock_adobe_client, agreement_factory, customer
    )
    parameters = {}

    syncer._update_3yc_recommitment_request_parameters(customer, parameters)  # act

    assert parameters == {
        "fulfillment": [
            {"externalId": "3YCRecommitmentRequestStatus", "value": None},
            {"externalId": "3YCRecommitmentRequestStartDate", "value": None},
            {"externalId": "3YCRecommitmentRequestEndDate", "value": None},
            {"externalId": "3YCRecommitmentRequestLicenses", "value": ""},
            {"externalId": "3YCRecommitmentRequestConsumables", "value": ""},
        ],
    }

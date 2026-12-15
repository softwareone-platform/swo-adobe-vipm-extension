import datetime as dt
from collections import defaultdict

import pytest
from freezegun import freeze_time
from pyairtable.formulas import (
    AND,
    BLANK,
    EQ,
    GT,
    GTE,
    LOWER,
    LTE,
    NE,
    OR,
    Field,
)
from requests import HTTPError

from adobe_vipm.adobe.errors import AdobeProductNotFoundError
from adobe_vipm.airtable.models import (
    AirTableBaseInfo,
    create_client_discount_codes,
    create_discount_redemptions,
    create_gc_agreement_deployments,
    create_gc_main_agreement,
    create_offers,
    get_adobe_product_by_marketplace_sku,
    get_agreement_deployment_view_link,
    get_customer_discount_redemptions,
    get_discount_code_model,
    get_discount_redemption_model,
    get_discount_value_model,
    get_discount_values,
    get_existing_discount_codes,
    get_gc_agreement_deployment_model,
    get_gc_agreement_deployments_by_main_agreement,
    get_gc_agreement_deployments_to_check,
    get_gc_main_agreement,
    get_gc_main_agreement_model,
    get_offer_ids_by_membership_id,
    get_offer_model,
    get_pricelist_model,
    get_prices_for_3yc_skus,
    get_prices_for_skus,
    get_sku_adobe_mapping_model,
    get_skus_with_available_prices,
    get_skus_with_available_prices_3yc,
    get_transfer_by_authorization_membership_or_customer,
    get_transfer_link,
    get_transfer_model,
    get_transfers_to_check,
    get_transfers_to_process,
    get_visible_discount_codes,
)
from adobe_vipm.flows.constants import MARKET_SEGMENT_COMMERCIAL


def test_airtable_base_info_for_migrations(settings):
    api_key = "airtable-token"
    base_id = "base-id"
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": api_key,
        "AIRTABLE_BASES": {"PRD-1111": "base-id"},
    }

    result = AirTableBaseInfo.for_migrations("PRD-1111")

    assert result.api_key == api_key
    assert result.base_id == base_id


def test_get_transfer_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_transfer_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_get_offer_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_offer_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_get_offer_ids_by_membership_id(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_offer_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_offer_model",
        return_value=mocked_offer_model,
    )
    mocked_offer = mocker.MagicMock(offer_id="offer-id")
    mocked_offer_model.all.return_value = [mocked_offer]

    result = get_offer_ids_by_membership_id("product_id", "member_id")

    assert result == ["offer-id"]
    mocked_offer_model.all.assert_called_once_with(formula=EQ(Field("membership_id"), "member_id"))


def test_create_offers(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_offer = mocker.MagicMock()
    mocked_transfer = mocker.MagicMock()
    mocked_offer_model = mocker.MagicMock(return_value=mocked_offer)
    mocker.patch(
        "adobe_vipm.airtable.models.get_offer_model",
        return_value=mocked_offer_model,
    )
    offers = [
        {
            "transfer": [mocked_transfer],
            "offer_id": "offer-id",
            "quantity": 234,
            "renewal_date": dt.date(2022, 11, 23),
        }
    ]

    create_offers("product_id", offers)  # act

    mocked_offer_model.batch_save.assert_called_once_with([mocked_offer])
    mocked_offer_model.assert_called_once_with(
        transfer=[mocked_transfer],
        offer_id=offers[0]["offer_id"],
        quantity=offers[0]["quantity"],
        renewal_date=offers[0]["renewal_date"],
    )


def test_airtable_base_info_for_discounts(settings):
    api_key = "airtable-token"
    base_id = "discounts-base-id"
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": api_key,
        "AIRTABLE_DISCOUNTS_ID": base_id,
    }

    result = AirTableBaseInfo.for_discounts()

    assert result.api_key == api_key
    assert result.base_id == base_id


def test_get_discount_redemption_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_discount_redemption_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_create_discount_redemptions(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocked_redemption = mocker.MagicMock()
    mocked_redemption_model = mocker.MagicMock(return_value=mocked_redemption)
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_redemption_model",
        return_value=mocked_redemption_model,
    )
    redemptions = [
        {
            "code": "CODE-1",
            "customer_id": "customer-id",
            "order_id": "ORD-1234-5678",
            "redeemed_at": dt.datetime(2026, 8, 12, 10, 0, tzinfo=dt.UTC),
        }
    ]

    create_discount_redemptions(redemptions)  # act

    mocked_redemption_model.batch_save.assert_called_once_with([mocked_redemption])
    mocked_redemption_model.assert_called_once_with(
        code=redemptions[0]["code"],
        customer_id=redemptions[0]["customer_id"],
        order_id=redemptions[0]["order_id"],
        redeemed_at=redemptions[0]["redeemed_at"],
    )


def test_get_discount_code_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_discount_code_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_get_discount_value_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_discount_value_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id
    assert result.meta.table_name == "Discount Values"


def test_get_existing_discount_codes(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocked_discount_code_model = mocker.MagicMock()
    mocked_discount_code_model.all.return_value = [mocker.MagicMock(code="CODE-1")]
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocked_discount_code_model,
    )

    result = get_existing_discount_codes(["CODE-1", "CODE-2"], "COM", "customer-id")  # act

    assert result == {"CODE-1"}
    mocked_discount_code_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("market_segment"), "COM"),
            OR(EQ(Field("Code"), "CODE-1"), EQ(Field("Code"), "CODE-2")),
            OR(
                EQ(Field("source"), "API"),
                EQ(Field("target_customer_id"), "customer-id"),
            ),
        )
    )


@freeze_time("2026-08-12 10:00:00")
def test_create_client_discount_codes(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocked_discount_code = mocker.MagicMock()
    mocked_discount_code_model = mocker.MagicMock(return_value=mocked_discount_code)
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocked_discount_code_model,
    )
    mocked_discount_value = mocker.MagicMock()
    mocked_discount_value_model = mocker.MagicMock(return_value=mocked_discount_value)
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )
    discount = {
        "id": "55555555-8768-4e8a-9a2f-fb6a6b08f563",
        "name": "Easter Flexible Discount",
        "description": "Exclusive 26 fixed off on Adobe Technical Communication Suite",
        "code": "EASTER_26",
        "category": "STANDARD",
        "startDate": "2025-06-12T10:00:48Z",
        "endDate": "2026-03-07T10:16Z",
        "status": "ACTIVE",
        "qualification": {"baseOfferIds": ["65304769CA01A12"]},
        "outcomes": [
            {
                "type": "FIXED_DISCOUNT",
                "discountValues": [{"country": "US", "currency": "USD", "value": 26.0}],
            }
        ],
    }

    create_client_discount_codes([discount], "COM", "adobe-customer-id")  # act

    now = dt.datetime(2026, 8, 12, 10, 0, tzinfo=dt.UTC)
    mocked_discount_code_model.batch_save.assert_called_once_with([mocked_discount_code])
    mocked_discount_code_model.assert_called_once_with(
        code="EASTER_26",
        market_segment="COM",
        source="Client",
        target_customer_id="adobe-customer-id",
        name="Easter Flexible Discount",
        description="Exclusive 26 fixed off on Adobe Technical Communication Suite",
        adobe_discount_id="55555555-8768-4e8a-9a2f-fb6a6b08f563",
        category="STANDARD",
        status="ACTIVE",
        discount_type="FIXED_DISCOUNT",
        start_date=dt.datetime(2025, 6, 12, 10, 0, 48, tzinfo=dt.UTC),
        end_date=dt.datetime(2026, 3, 7, 10, 16, tzinfo=dt.UTC),
        reusable=False,
        discount_lock_end_date=None,
        target_offer_ids="65304769CA",
        qualifying_offer_ids="",
        enrichment_status="PENDING",
        synchronized_at=now,
        created_at=now,
        updated_at=now,
    )
    # One Discount Values row per country of the fixed-type outcome.
    mocked_discount_value_model.batch_save.assert_called_once_with([mocked_discount_value])
    mocked_discount_value_model.assert_called_once_with(
        code="EASTER_26",
        market_segment="COM",
        value=26.0,
        target_customer_id="adobe-customer-id",
        country="US",
        currency="USD",
    )


@freeze_time("2026-08-12 10:00:00")
def test_create_client_discount_codes_reusable_intro(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocked_discount_code = mocker.MagicMock()
    mocked_discount_code_model = mocker.MagicMock(return_value=mocked_discount_code)
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocked_discount_code_model,
    )
    mocked_discount_value_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )
    discount = {
        "code": "INTRO_10",
        "category": "INTRO",
        "status": "ACTIVE",
        "discountLockEndDate": "2027-03-07T10:16Z",
        "outcomes": [{"type": "PERCENTAGE_DISCOUNT", "discountValues": [{"value": 10.0}]}],
    }

    create_client_discount_codes([discount], "COM", "intro-customer-id")  # act

    fields = mocked_discount_code_model.mock_calls[0].kwargs
    assert fields["target_customer_id"] == "intro-customer-id"
    assert fields["reusable"] is True
    assert fields["discount_lock_end_date"] == dt.datetime(2027, 3, 7, 10, 16, tzinfo=dt.UTC)
    assert fields["discount_type"] == "PERCENTAGE"
    # The only order-type enrichment the TDR fixes: INTRO is net-new only.
    assert fields["applicable_order_types"] == ["NEW"]
    # A percentage is country-agnostic: a single row without country nor currency.
    mocked_discount_value_model.assert_called_once_with(
        code="INTRO_10",
        market_segment="COM",
        value=10.0,
        target_customer_id="intro-customer-id",
    )
    mocked_discount_value_model.batch_save.assert_called_once()


def test_create_client_discount_codes_skips_incomplete_values(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocker.MagicMock(),
    )
    mocked_discount_value_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )
    discount = {
        "code": "FIXED_199",
        "outcomes": [
            {
                "type": "FIXED_PRICE",
                "discountValues": [
                    {"country": "US", "currency": "USD", "value": 199.0},
                    {"currency": "EUR", "value": 180.0},
                    {"country": "GB", "currency": "GBP"},
                ],
            },
            {"type": "FIXED_PRICE"},
        ],
    }

    create_client_discount_codes([discount], "COM", "adobe-customer-id")  # act

    # Fixed-type values without a country or without an amount are skipped.
    mocked_discount_value_model.assert_called_once_with(
        code="FIXED_199",
        market_segment="COM",
        value=199.0,
        target_customer_id="adobe-customer-id",
        country="US",
        currency="USD",
    )


def test_create_client_discount_codes_without_values(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocker.MagicMock(),
    )
    mocked_discount_value_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )

    create_client_discount_codes(
        [{"code": "NO_VALUES", "outcomes": []}], "COM", "adobe-customer-id"
    )  # act

    mocked_discount_value_model.batch_save.assert_not_called()


def test_get_transfers_to_process(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_transfer_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_transfer_model",
        return_value=mocked_transfer_model,
    )
    mocked_transfer = mocker.MagicMock()
    mocked_transfer_model.all.return_value = [mocked_transfer]

    result = get_transfers_to_process("product_id")

    assert result == [mocked_transfer]
    mocked_transfer_model.all.assert_called_once_with(
        formula=OR(EQ(Field("status"), "init"), EQ(Field("status"), "rescheduled")),
    )


def test_get_transfers_to_check(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_transfer_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_transfer_model", return_value=mocked_transfer_model
    )
    mocked_transfer = mocker.MagicMock()
    mocked_transfer_model.all.return_value = [mocked_transfer]

    result = get_transfers_to_check("product_id")

    assert result == [mocked_transfer]
    mocked_transfer_model.all.assert_called_once_with(formula=EQ(Field("status"), "running"))


def test_get_transfer_by_authorization_membership_or_customer(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_transfer_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_transfer_model", return_value=mocked_transfer_model
    )
    mocked_transfer = mocker.MagicMock()
    mocked_transfer_model.all.return_value = [mocked_transfer]

    result = get_transfer_by_authorization_membership_or_customer(
        "product_id", "authorization_uk", "membership_id"
    )

    assert result == mocked_transfer
    mocked_transfer_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("authorization_uk"), "authorization_uk"),
            OR(
                EQ(LOWER(Field("membership_id")), LOWER("membership_id")),
                EQ(Field("customer_id"), "membership_id"),
            ),
            NE(Field("status"), "duplicated"),
        ),
    )


def test_get_transfer_link(mocker):
    transfer = mocker.MagicMock()
    transfer.id = "record-id"
    transfer.meta.base.id = "base-id"
    transfer.meta.table.id = "table-id"
    transfer.meta.table.schema().view().id = "view-id"

    result = get_transfer_link(transfer)

    assert result == "https://airtable.com/base-id/table-id/view-id/record-id"


def test_get_transfer_link_exception(mocker):
    transfer = mocker.MagicMock()
    transfer.meta.table.schema.side_effect = HTTPError()

    result = get_transfer_link(transfer)

    assert result is None


def test_airtable_base_info_for_pricing(settings):
    api_key = "airtable-token"
    base_id = "pricing-base-id"
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": api_key,
        "AIRTABLE_PRICING_BASES": {"PRD-1111": "pricing-base-id"},
    }

    result = AirTableBaseInfo.for_pricing("PRD-1111")

    assert result.api_key == api_key
    assert result.base_id == base_id


def test_get_pricelist_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_pricelist_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_get_prices_for_skus(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    price_item_1 = mocker.MagicMock()
    price_item_1.sku = "sku-1"
    price_item_1.unit_pp = 12.44
    price_item_2 = mocker.MagicMock()
    price_item_2.sku = "sku-2"
    price_item_2.unit_pp = 31.23
    mocked_pricelist_model.all.return_value = [price_item_1, price_item_2]

    result = get_prices_for_skus("product_id", "currency", ["sku-1", "sku-2"])

    assert result == {"sku-1": 12.44, "sku-2": 31.23}
    mocked_pricelist_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("currency"), "currency"),
            EQ(Field("valid_until"), BLANK()),
            OR(EQ(Field("sku"), "sku-1"), EQ(Field("sku"), "sku-2")),
        ),
    )


def test_get_prices_for_skus_empty(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    price_item_1 = mocker.MagicMock()
    price_item_1.sku = "sku-1"
    price_item_1.unit_pp = 12.44
    price_item_2 = mocker.MagicMock()
    price_item_2.sku = "sku-2"
    price_item_2.unit_pp = 31.23
    mocked_pricelist_model.all.return_value = [price_item_1, price_item_2]

    result = get_prices_for_skus("product_id", "currency", [])

    assert result == {}


def test_get_prices_for_skus_falls_back_to_historical_for_missing(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    current_item = mocker.MagicMock()
    current_item.sku = "sku-1"
    current_item.unit_pp = 12.44
    historical_item = mocker.MagicMock()
    historical_item.sku = "sku-2"
    historical_item.unit_pp = 9.99
    mocked_pricelist_model.all.side_effect = [[current_item], [historical_item]]

    result = get_prices_for_skus("product_id", "currency", ["sku-1", "sku-2"])

    assert result == {"sku-1": 12.44, "sku-2": 9.99}
    assert mocked_pricelist_model.all.call_count == 2
    # the fallback queries historical rows (populated valid_until) for the missing SKU only
    assert mocked_pricelist_model.all.call_args_list[1] == mocker.call(
        formula=AND(
            EQ(Field("currency"), "currency"),
            NE(Field("valid_until"), BLANK()),
            OR(EQ(Field("sku"), "sku-2")),
        ),
        sort=["-valid_until"],
    )


def test_get_prices_for_skus_historical_fallback_uses_newest(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    newest = mocker.MagicMock()
    newest.sku = "sku-1"
    newest.unit_pp = 8.00
    older = mocker.MagicMock()
    older.sku = "sku-1"
    older.unit_pp = 5.00
    # sorted by -valid_until, so the newest row comes first
    mocked_pricelist_model.all.side_effect = [[], [newest, older]]

    result = get_prices_for_skus("product_id", "currency", ["sku-1"])

    assert result == {"sku-1": 8.00}


def test_get_prices_for_skus_missing_everywhere(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.side_effect = [[], []]

    result = get_prices_for_skus("product_id", "currency", ["sku-1"])

    assert result == {}
    assert mocked_pricelist_model.all.call_count == 2


@freeze_time("2024-06-01")
def test_get_skus_with_available_prices(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.return_value = [
        mocker.MagicMock(partial_sku="sku-1"),
        mocker.MagicMock(partial_sku="sku-2"),
    ]

    result = get_skus_with_available_prices("product_id", "currency", ["sku-1", "sku-2"])

    assert result == {"sku-1", "sku-2"}
    # A SKU is available when its price row is open-ended or its valid_until is
    # today or later; a future valid_until is a scheduled change, not an expiry.
    mocked_pricelist_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("currency"), "currency"),
            OR(
                EQ(Field("valid_until"), BLANK()),
                GTE(Field("valid_until"), dt.date(2024, 6, 1)),
            ),
            OR(EQ(Field("partial_sku"), "sku-1"), EQ(Field("partial_sku"), "sku-2")),
        ),
    )


def test_get_skus_with_available_prices_skus_empty(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.return_value = [
        mocker.MagicMock(partial_sku="sku-1"),
        mocker.MagicMock(partial_sku="sku-2"),
    ]

    result = get_skus_with_available_prices("product_id", "currency", [])

    assert result == set()


def test_get_skus_with_available_prices_3yc(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.return_value = [
        mocker.MagicMock(partial_sku="sku-1"),
        mocker.MagicMock(partial_sku="sku-2"),
    ]

    result = get_skus_with_available_prices_3yc(
        "product_id", "currency", dt.date.fromisoformat("2024-01-01"), ["sku-1", "sku-2"]
    )

    assert result == {"sku-1", "sku-2"}
    mocked_pricelist_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("currency"), "currency"),
            OR(
                EQ(Field("valid_until"), BLANK()),
                AND(
                    LTE(Field("valid_from"), dt.date(2024, 1, 1)),
                    GT(Field("valid_until"), dt.date(2024, 1, 1)),
                ),
            ),
            OR(EQ(Field("partial_sku"), "sku-1"), EQ(Field("partial_sku"), "sku-2")),
        ),
        sort=["-valid_until"],
    )


def test_get_skus_with_available_prices_3yc_skus_empty(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.return_value = [
        mocker.MagicMock(partial_sku="sku-1"),
        mocker.MagicMock(partial_sku="sku-2"),
    ]

    result = get_skus_with_available_prices_3yc(
        "product_id", "currency", dt.date.fromisoformat("2024-01-01"), []
    )

    assert result == set()


def test_get_prices_for_3yc_skus(mocker, settings, mocked_pricelist_cache):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    price_item_1 = mocker.MagicMock()
    price_item_1.sku = "sku-1"
    price_item_1.currency = "currency"
    price_item_1.valid_from = dt.date.fromisoformat("2024-01-01")
    price_item_1.valid_until = dt.date.fromisoformat("2025-01-01")
    price_item_1.unit_pp = 12.44
    price_item_2 = mocker.MagicMock()
    price_item_2.sku = "sku-2"
    price_item_2.currency = "currency"
    price_item_2.valid_from = dt.date.fromisoformat("2024-01-01")
    price_item_2.valid_until = None
    price_item_2.unit_pp = 31.23
    price_item_3 = mocker.MagicMock()
    price_item_3.sku = "sku-1"
    price_item_3.unit_pp = 43.10
    price_item_3.currency = "currency"
    price_item_3.valid_from = dt.date.fromisoformat("2024-01-01")
    price_item_3.valid_until = None
    mocked_pricelist_model.all.return_value = [price_item_1, price_item_2, price_item_3]

    result = get_prices_for_3yc_skus(
        "product_id",
        "currency",
        dt.date.fromisoformat("2024-03-03"),
        ["sku-1", "sku-2"],
    )

    assert result == {"sku-1": 12.44, "sku-2": 31.23}
    mocked_pricelist_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("currency"), "currency"),
            OR(
                EQ(Field("valid_until"), BLANK()),
                AND(
                    LTE(Field("valid_from"), dt.date(2024, 3, 3)),
                    GT(Field("valid_until"), dt.date(2024, 3, 3)),
                ),
            ),
            OR(EQ(Field("sku"), "sku-1"), EQ(Field("sku"), "sku-2")),
        ),
        sort=["-valid_until"],
    )
    assert mocked_pricelist_cache == {
        "sku-1": [
            {
                "currency": price_item_1.currency,
                "valid_from": price_item_1.valid_from,
                "valid_until": price_item_1.valid_until,
                "unit_pp": price_item_1.unit_pp,
            }
        ],
        "sku-2": [],
    }


def test_get_prices_for_3yc_skus_falls_back_to_most_recent_when_no_window_match(
    mocker, settings, mocked_pricelist_cache
):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    newest_historical = mocker.MagicMock()
    newest_historical.sku = "sku-1"
    newest_historical.unit_pp = 8.00
    older_historical = mocker.MagicMock()
    older_historical.sku = "sku-1"
    older_historical.unit_pp = 5.00
    # first call: no row covers the start date; second call: fallback historical lookup,
    # sorted by -valid_until, so the newest row comes first
    mocked_pricelist_model.all.side_effect = [[], [newest_historical, older_historical]]

    result = get_prices_for_3yc_skus(
        "product_id",
        "currency",
        dt.date.fromisoformat("2024-03-03"),
        ["sku-1"],
    )

    assert result == {"sku-1": 8.00}
    assert mocked_pricelist_model.all.call_count == 2
    assert mocked_pricelist_model.all.call_args_list[1] == mocker.call(
        formula=AND(
            EQ(Field("currency"), "currency"),
            NE(Field("valid_until"), BLANK()),
            OR(EQ(Field("sku"), "sku-1")),
        ),
        sort=["-valid_until"],
    )
    # fallback prices aren't guaranteed correct at future lookups, so they're not cached
    assert mocked_pricelist_cache == {"sku-1": []}


def test_get_prices_for_3yc_skus_missing_everywhere(mocker, settings, mocked_pricelist_cache):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    mocked_pricelist_model.all.side_effect = [[], []]

    result = get_prices_for_3yc_skus(
        "product_id",
        "currency",
        dt.date.fromisoformat("2024-03-03"),
        ["sku-1"],
    )

    assert result == {}
    assert mocked_pricelist_model.all.call_count == 2


def test_get_prices_for_3yc_skus_hit_cache(mocker, settings, mock_pricelist_cache_factory):
    cache = defaultdict(list)
    cache["sku-1"].append({
        "currency": "currency",
        "valid_from": dt.date.fromisoformat("2024-01-01"),
        "valid_until": dt.date.fromisoformat("2025-01-01"),
        "unit_pp": 12.44,
    })
    mock_pricelist_cache_factory(cache=cache)
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )
    price_item_2 = mocker.MagicMock()
    price_item_2.sku = "sku-2"
    price_item_2.currency = "currency"
    price_item_2.valid_from = dt.date.fromisoformat("2024-01-01")
    price_item_2.valid_until = None
    price_item_2.unit_pp = 31.23
    mocked_pricelist_model.all.return_value = [price_item_2]

    result = get_prices_for_3yc_skus(
        "product_id",
        "currency",
        dt.date.fromisoformat("2024-03-03"),
        ["sku-1", "sku-2"],
    )

    assert result == {"sku-1": 12.44, "sku-2": 31.23}
    mocked_pricelist_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("currency"), "currency"),
            OR(
                EQ(Field("valid_until"), BLANK()),
                AND(
                    LTE(Field("valid_from"), dt.date(2024, 3, 3)),
                    GT(Field("valid_until"), dt.date(2024, 3, 3)),
                ),
            ),
            OR(EQ(Field("sku"), "sku-2")),
        ),
        sort=["-valid_until"],
    )


def test_get_prices_for_3yc_skus_just_cache(mocker, settings, mock_pricelist_cache_factory):
    cache = defaultdict(list)
    cache["sku-1"].append({
        "currency": "currency",
        "valid_from": dt.date.fromisoformat("2024-01-01"),
        "valid_until": dt.date.fromisoformat("2025-01-01"),
        "unit_pp": 12.44,
    })
    mock_pricelist_cache_factory(cache=cache)
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_PRICING_BASES": {"product_id": "base_id"},
    }
    mocked_pricelist_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_pricelist_model",
        return_value=mocked_pricelist_model,
    )

    result = get_prices_for_3yc_skus(
        "product_id",
        "currency",
        dt.date.fromisoformat("2024-03-03"),
        ["sku-1"],
    )

    assert result == {"sku-1": 12.44}
    mocked_pricelist_model.all.assert_not_called()


def test_get_gc_main_agreement_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_gc_main_agreement_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_get_gc_agreement_deployment_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_gc_agreement_deployment_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_create_gc_agreement_deployments(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_agreement_deployment = mocker.MagicMock()
    mocked_gc_agreement_deployment_model = mocker.MagicMock(
        return_value=mocked_gc_agreement_deployment
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployment_model,
    )
    agreement_deployment = [
        {
            "deployment_id": "deployment_id",
            "status": "pending",
            "customer_id": "customer_id",
            "product_id": "product_id",
            "main_agreement_id": "main_agreement_id",
            "account_id": "account_id",
            "seller_id": "seller_id",
            "membership_id": "membership_id",
            "transfer_id": "transfer_id",
            "deployment_currency": "USD",
            "deployment_country": "US",
            "licensee_id": "licensee_id",
            "agreement_id": "agreement_id",
            "authorization_id": "authorization_id",
            "price_list_id": "price_list_id",
            "listing_id": "listing_id",
            "error_description": "error_description",
        }
    ]

    create_gc_agreement_deployments("product_id", agreement_deployment)  # act

    mocked_gc_agreement_deployment_model.batch_save.assert_called_once_with([
        mocked_gc_agreement_deployment
    ])
    mocked_gc_agreement_deployment_model.assert_called_once_with(
        deployment_id=agreement_deployment[0]["deployment_id"],
        status=agreement_deployment[0]["status"],
        customer_id=agreement_deployment[0]["customer_id"],
        product_id=agreement_deployment[0]["product_id"],
        main_agreement_id=agreement_deployment[0]["main_agreement_id"],
        account_id=agreement_deployment[0]["account_id"],
        seller_id=agreement_deployment[0]["seller_id"],
        membership_id=agreement_deployment[0]["membership_id"],
        transfer_id=agreement_deployment[0]["transfer_id"],
        deployment_currency=agreement_deployment[0]["deployment_currency"],
        deployment_country=agreement_deployment[0]["deployment_country"],
        licensee_id=agreement_deployment[0]["licensee_id"],
        agreement_id=agreement_deployment[0]["agreement_id"],
        authorization_id=agreement_deployment[0]["authorization_id"],
        price_list_id=agreement_deployment[0]["price_list_id"],
        listing_id=agreement_deployment[0]["listing_id"],
        error_description=agreement_deployment[0]["error_description"],
    )


def test_create_gc_main_agreement(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_main_agreement = mocker.MagicMock()
    mocked_get_gc_main_agreement_model = mocker.MagicMock(return_value=mocked_gc_main_agreement)
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_main_agreement_model",
        return_value=mocked_get_gc_main_agreement_model,
    )
    main_agreement = {
        "membership_id": "membership_id",
        "authorization_uk": "authorization_uk",
        "main_agreement_id": "main_agreement_id",
        "transfer_id": "transfer_id",
        "customer_id": "customer_id",
        "status": "pending",
        "error_description": "error_description",
    }

    create_gc_main_agreement("product_id", main_agreement)  # act

    mocked_gc_main_agreement.save.assert_called_once()
    mocked_get_gc_main_agreement_model.assert_called_once_with(
        membership_id=main_agreement["membership_id"],
        authorization_uk=main_agreement["authorization_uk"],
        main_agreement_id=main_agreement["main_agreement_id"],
        transfer_id=main_agreement["transfer_id"],
        customer_id=main_agreement["customer_id"],
        status=main_agreement["status"],
        error_description=main_agreement["error_description"],
    )


def test_get_gc_main_agreement(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_main_agreement_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_main_agreement_model",
        return_value=mocked_gc_main_agreement_model,
    )
    mocked_gc_main_agreement = mocker.MagicMock()
    mocked_gc_main_agreement_model.all.return_value = [mocked_gc_main_agreement]

    result = get_gc_main_agreement("product_id", "authorization_uk", "main_agreement_id")

    assert result == mocked_gc_main_agreement
    mocked_gc_main_agreement_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("authorization_uk"), "authorization_uk"),
            OR(
                EQ(Field("membership_id"), "main_agreement_id"),
                EQ(Field("customer_id"), "main_agreement_id"),
            ),
        ),
    )


def test_get_gc_main_agreement_empty_response(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_main_agreement_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_main_agreement_model",
        return_value=mocked_gc_main_agreement_model,
    )
    mocked_gc_main_agreement_model.all.return_value = []

    result = get_gc_main_agreement("product_id", "authorization_uk", "main_agreement_id")

    assert result is None
    mocked_gc_main_agreement_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("authorization_uk"), "authorization_uk"),
            OR(
                EQ(Field("membership_id"), "main_agreement_id"),
                EQ(Field("customer_id"), "main_agreement_id"),
            ),
        ),
    )


def test_get_gc_agreement_deployments_by_main_agreement(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployments = mocker.MagicMock()
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployments]

    result = get_gc_agreement_deployments_by_main_agreement("product_id", "main_agreement_id")

    assert result == [gc_agreement_deployments]
    mocked_gc_agreement_deployments_model.all.assert_called_once_with(
        formula=AND(EQ(Field("main_agreement_id"), "main_agreement_id")),
    )


def test_get_gc_agreement_deployments_to_check(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    gc_agreement_deployments = mocker.MagicMock()
    mocked_gc_agreement_deployments_model.all.return_value = [gc_agreement_deployments]

    result = get_gc_agreement_deployments_to_check("product_id")

    assert result == [gc_agreement_deployments]
    mocked_gc_agreement_deployments_model.all.assert_called_once_with(
        formula=EQ(Field("status"), "pending"),
    )


def test_get_agreement_deployment_view_link(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    mocked_gc_agreement_deployments_model.id = "record-id"
    mocked_gc_agreement_deployments_model.meta.base.id = "base-id"
    mocked_gc_agreement_deployments_model.meta.table.id = "table-id"
    mocked_gc_agreement_deployments_model.meta.table.schema().view().id = "view-id"

    result = get_agreement_deployment_view_link("product_id")

    assert result == "https://airtable.com/base-id/table-id/view-id/record-id"


def test_get_agreement_deployment_view_link_exception(mocker, settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_BASES": {"product_id": "base_id"},
    }
    mocked_gc_agreement_deployments_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_gc_agreement_deployment_model",
        return_value=mocked_gc_agreement_deployments_model,
    )
    mocked_gc_agreement_deployments_model.meta.table.schema.side_effect = HTTPError()

    result = get_agreement_deployment_view_link("product_id")

    assert result is None


def test_get_sku_adobe_mapping_model():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_sku_adobe_mapping_model(base_info)

    assert result.meta.api.api_key == base_info.api_key
    assert result.meta.base.id == base_info.base_id


def test_adobe_product_mapping_from_short_id(mocker):
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")
    adobe_product_mapping_model = get_sku_adobe_mapping_model(base_info)
    mocked_entity = mocker.MagicMock()
    mocker.patch.object(
        adobe_product_mapping_model,
        "first",
        return_value=mocked_entity,
    )

    result = adobe_product_mapping_model.from_short_id("65304578CA", "COM")

    assert result == mocked_entity
    adobe_product_mapping_model.first.assert_called_once_with(
        formula=AND(
            EQ(Field("vendor_external_id"), "65304578CA"),
            EQ(Field("segment"), "COM"),
        )
    )


def test_adobe_product_mapping_from_short_id_not_found(mocker):
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")
    adobe_product_mapping_model = get_sku_adobe_mapping_model(base_info)
    mocker.patch.object(
        adobe_product_mapping_model,
        "first",
        return_value=None,
    )

    with pytest.raises(AdobeProductNotFoundError) as exc_info:
        adobe_product_mapping_model.from_short_id("non_existent_sku", "COM")

    assert "AdobeProduct with vendor_external_id `non_existent_sku` not found." in str(
        exc_info.value
    )
    adobe_product_mapping_model.first.assert_called_once_with(
        formula=AND(
            EQ(Field("vendor_external_id"), "non_existent_sku"),
            EQ(Field("segment"), "COM"),
        )
    )


# FIX: it has multiple act blocks
def test_get_adobe_product_by_marketplace_sku(mocker, mock_get_sku_adobe_mapping_model):  # noqa: AAA02
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")
    mocker.patch(
        "adobe_vipm.airtable.models.AirTableBaseInfo.for_sku_mapping",
        return_value=base_info,
    )
    mocker.patch(
        "adobe_vipm.airtable.models.get_sku_adobe_mapping_model",
        return_value=mock_get_sku_adobe_mapping_model,
    )

    with pytest.raises(AdobeProductNotFoundError):
        get_adobe_product_by_marketplace_sku("vendor_external_id", MARKET_SEGMENT_COMMERCIAL)

    result = get_adobe_product_by_marketplace_sku("65304578CA", MARKET_SEGMENT_COMMERCIAL)

    assert result.vendor_external_id == "65304578CA"
    assert result.sku == "65304578CA01A12"
    assert not result.is_consumable()
    assert result.is_license()
    assert result.is_valid_3yc_type()


@pytest.mark.parametrize(
    ("record_fields", "expected_auto_renew_supported"),
    [
        ({"auto_renew_supported": True}, True),
        ({}, False),
    ],
)
def test_adobe_product_mapping_auto_renew_supported(
    requests_mocker, record_fields, expected_auto_renew_supported
):
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")
    adobe_product_mapping_model = get_sku_adobe_mapping_model(base_info)
    requests_mocker.get(
        "https://api.airtable.com/v0/base-id/SKU%20Mapping",
        json={
            "records": [
                {
                    "id": "rec123",
                    "createdTime": "2024-01-01T00:00:00.000Z",
                    "fields": {"vendor_external_id": "30012480CC", **record_fields},
                }
            ]
        },
    )

    result = adobe_product_mapping_model.from_short_id("30012480CC", "COM")

    assert result.auto_renew_supported is expected_auto_renew_supported


def test_adobe_product_mapping_retry_strategy_configured():
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")

    result = get_sku_adobe_mapping_model(base_info)

    assert set(result.meta.retry_strategy.status_forcelist) == {429, 500, 502, 503, 504}


def test_adobe_product_mapping_from_short_id_retries_on_transient_server_error(requests_mocker):
    base_info = AirTableBaseInfo(api_key="api-key", base_id="base-id")
    adobe_product_mapping_model = get_sku_adobe_mapping_model(base_info)
    records_url = "https://api.airtable.com/v0/base-id/SKU%20Mapping"
    requests_mocker.get(
        records_url,
        status=500,
        json={"type": "SERVER_ERROR", "message": "Server encountered an error"},
    )
    requests_mocker.get(
        records_url,
        status=200,
        json={
            "records": [
                {
                    "id": "rec123",
                    "createdTime": "2024-01-01T00:00:00.000Z",
                    "fields": {
                        "vendor_external_id": "65304578CA",
                        "sku": "65304578CA01A12",
                        "segment": "COM",
                        "name": "Some Adobe Product",
                        "type_3yc": "License",
                    },
                }
            ]
        },
    )

    result = adobe_product_mapping_model.from_short_id("65304578CA", "COM")

    assert result.vendor_external_id == "65304578CA"
    assert result.sku == "65304578CA01A12"


@pytest.fixture
def discounts_settings(settings):
    settings.EXTENSION_CONFIG = {
        "AIRTABLE_API_TOKEN": "api_key",
        "AIRTABLE_DISCOUNTS_ID": "discounts-base-id",
    }
    return settings


def test_get_visible_discount_codes(mocker, discounts_settings):
    rows = [mocker.MagicMock(code="OPEN"), mocker.MagicMock(code="CLOSED")]
    mocked_discount_code_model = mocker.MagicMock()
    mocked_discount_code_model.all.return_value = rows
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocked_discount_code_model,
    )

    result = get_visible_discount_codes("COM", "P100")  # act

    assert result == rows
    mocked_discount_code_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("market_segment"), "COM"),
            EQ(Field("retired_at"), BLANK()),
            OR(EQ(Field("source"), "API"), EQ(Field("target_customer_id"), "P100")),
        )
    )


def test_get_visible_discount_codes_without_customer(mocker, discounts_settings):
    mocked_discount_code_model = mocker.MagicMock()
    mocked_discount_code_model.all.return_value = []
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_code_model",
        return_value=mocked_discount_code_model,
    )

    result = get_visible_discount_codes("COM", None)  # act

    assert result == []
    mocked_discount_code_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("market_segment"), "COM"),
            EQ(Field("retired_at"), BLANK()),
            EQ(Field("source"), "API"),
        )
    )


def test_get_discount_values(mocker, discounts_settings):
    rows = [mocker.MagicMock(code="CODE-1")]
    mocked_discount_value_model = mocker.MagicMock()
    mocked_discount_value_model.all.return_value = rows
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )

    result = get_discount_values(["CODE-1", "CODE-2"], "COM", "customer-id")  # act

    assert result == rows
    mocked_discount_value_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("market_segment"), "COM"),
            OR(EQ(Field("code"), "CODE-1"), EQ(Field("code"), "CODE-2")),
            OR(
                EQ(Field("target_customer_id"), BLANK()),
                EQ(Field("target_customer_id"), "customer-id"),
            ),
        )
    )


def test_get_discount_values_without_customer(mocker, discounts_settings):
    mocked_discount_value_model = mocker.MagicMock()
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_value_model",
        return_value=mocked_discount_value_model,
    )

    get_discount_values(["CODE-1"], "COM", None)  # act

    mocked_discount_value_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("market_segment"), "COM"),
            OR(EQ(Field("code"), "CODE-1")),
            EQ(Field("target_customer_id"), BLANK()),
        )
    )


def test_get_discount_values_without_codes(mocker, discounts_settings):
    mocked_get_model = mocker.patch("adobe_vipm.airtable.models.get_discount_value_model")

    result = get_discount_values([], "COM", "customer-id")  # act

    assert result == []
    mocked_get_model.assert_not_called()


def test_get_customer_discount_redemptions(mocker, discounts_settings):
    rows = [mocker.MagicMock(code="CODE-1")]
    mocked_redemption_model = mocker.MagicMock()
    mocked_redemption_model.all.return_value = rows
    mocker.patch(
        "adobe_vipm.airtable.models.get_discount_redemption_model",
        return_value=mocked_redemption_model,
    )

    result = get_customer_discount_redemptions("P100", ["CODE-1", "CODE-2"])  # act

    assert result == rows
    mocked_redemption_model.all.assert_called_once_with(
        formula=AND(
            EQ(Field("customer_id"), "P100"),
            OR(EQ(Field("code"), "CODE-1"), EQ(Field("code"), "CODE-2")),
        )
    )


@pytest.mark.parametrize(("customer_id", "codes"), [(None, ["CODE-1"]), ("P100", [])])
def test_get_customer_discount_redemptions_without_customer_or_codes(
    mocker, discounts_settings, customer_id, codes
):
    mocked_get_model = mocker.patch("adobe_vipm.airtable.models.get_discount_redemption_model")

    result = get_customer_discount_redemptions(customer_id, codes)  # act

    assert result == []
    mocked_get_model.assert_not_called()

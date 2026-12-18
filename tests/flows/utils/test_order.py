import pytest

from adobe_vipm.flows.constants import ItemTermsModel, OrderType
from adobe_vipm.flows.utils import (
    get_administrative_item_ids,
    get_adobe_order_id,
    is_change_order,
    is_configuration_order,
    is_purchase_order,
    is_termination_order,
    is_transfer_order,
    set_adobe_order_id,
    split_downsizes_upsizes_new,
)
from adobe_vipm.flows.utils.order import is_administrative_item


def test_adobe_order_id(order_factory):
    mock_order = order_factory(external_ids={"vendor": "fake_vendor_id"})

    result = get_adobe_order_id(mock_order)

    assert result == "fake_vendor_id"


def test_set_adobe_order_id(order_factory):
    mock_order = order_factory(external_ids={"vendor": None})

    result = set_adobe_order_id(mock_order, "fake_order_id")

    assert result["externalIds"]["vendor"] == "fake_order_id"


@pytest.mark.parametrize(
    ("order_type", "is_new_customer", "expected_result"),
    [
        (OrderType.PURCHASE, True, True),
        (OrderType.PURCHASE, False, False),
        ("no_purchase_order_type", True, False),
    ],
)
def test_is_purchase_order(order_type, is_new_customer, expected_result, mocker, order_factory):
    mocker.patch("adobe_vipm.flows.utils.order.is_new_customer", return_value=is_new_customer)
    mock_order = order_factory(order_type=order_type)

    result = is_purchase_order(mock_order)

    assert result is expected_result


@pytest.mark.parametrize(
    ("order_type", "is_new_customer", "expected_result"),
    [
        (OrderType.PURCHASE, False, True),
        (OrderType.PURCHASE, True, False),
        ("no_purchase_order_type", False, False),
    ],
)
def test_is_transfer_order(order_type, is_new_customer, expected_result, mocker, order_factory):
    mocker.patch("adobe_vipm.flows.utils.order.is_new_customer", return_value=is_new_customer)
    mock_order = order_factory(order_type=order_type)

    result = is_transfer_order(mock_order)

    assert result is expected_result


@pytest.mark.parametrize(
    ("order_type", "expected_result"),
    [
        (OrderType.CHANGE, True),
        ("no_change_order_type", False),
    ],
)
def test_is_change_order(order_type, expected_result, order_factory):
    mock_order = order_factory(order_type=order_type)

    result = is_change_order(mock_order)

    assert result is expected_result


@pytest.mark.parametrize(
    ("order_type", "expected_result"),
    [
        (OrderType.TERMINATION, True),
        ("no_termination_order_type", False),
    ],
)
def test_is_termination_order(order_type, expected_result, order_factory):
    mock_order = order_factory(order_type=order_type)

    result = is_termination_order(mock_order)

    assert result is expected_result


@pytest.mark.parametrize(
    ("order_type", "expected_result"),
    [
        (OrderType.CONFIGURATION, True),
        ("no_configuration_order_type", False),
    ],
)
def test_is_configuration_order(order_type, expected_result, order_factory):
    mock_order = order_factory(order_type=order_type)

    result = is_configuration_order(mock_order)

    assert result is expected_result


def test_split_downsizes_upsizes_new_leaves_out_excluded_items(order_factory, lines_factory):
    downsize_line = lines_factory(line_id=1, item_id=1, old_quantity=10, quantity=8)
    upsize_line = lines_factory(line_id=2, item_id=2, old_quantity=10, quantity=12)
    new_line = lines_factory(line_id=3, item_id=3, old_quantity=0, quantity=5)
    administrative_line = lines_factory(
        line_id=4,
        item_id=4,
        external_vendor_id="any-administrative-item",
        old_quantity=0,
        quantity=1,
    )
    order = order_factory(lines=downsize_line + upsize_line + new_line + administrative_line)

    result = split_downsizes_upsizes_new(order, {administrative_line[0]["item"]["id"]})

    assert result == (downsize_line, upsize_line, new_line)


def test_split_downsizes_upsizes_new_keeps_every_line_by_default(order_factory, lines_factory):
    new_line = lines_factory(line_id=1, item_id=1, old_quantity=0, quantity=5)
    administrative_line = lines_factory(
        line_id=2, item_id=2, external_vendor_id="any-administrative-item", quantity=1
    )
    order = order_factory(lines=new_line + administrative_line)

    result = split_downsizes_upsizes_new(order)

    assert result == ([], [], new_line + administrative_line)


@pytest.mark.parametrize(
    ("term_model", "quantity_not_applicable", "expected_result"),
    [
        (ItemTermsModel.ONE_TIME, True, True),
        (ItemTermsModel.ONE_TIME, False, False),
        (ItemTermsModel.ONE_TIME, None, False),
        (ItemTermsModel.QUANTITY, True, False),
    ],
)
def test_is_administrative_item(
    term_model, quantity_not_applicable, expected_result, items_factory
):
    item = items_factory(
        term_period="one-time",
        term_model=term_model,
        quantity_not_applicable=quantity_not_applicable,
    )[0]

    result = is_administrative_item(item)

    assert result is expected_result


def test_get_administrative_item_ids(mocker, mock_mpt_client, items_factory, lines_factory):
    administrative_item = items_factory(
        item_id=2, term_period="one-time", term_model="one-time", quantity_not_applicable=True
    )
    credit_pack_item = items_factory(
        item_id=3, term_period="one-time", term_model="one-time", quantity_not_applicable=False
    )
    mocked_get_items = mocker.patch(
        "adobe_vipm.flows.utils.order.get_product_onetime_items_by_ids",
        autospec=True,
        return_value=administrative_item + credit_pack_item,
    )
    lines = (
        lines_factory(line_id=1, item_id=3)
        + lines_factory(line_id=2, item_id=2)
        + lines_factory(line_id=3, item_id=1)
        + lines_factory(line_id=4, item_id=2)
    )

    result = get_administrative_item_ids(mock_mpt_client, "PRD-1111-1111", lines)

    assert result == {"ITM-1234-1234-1234-0002"}
    mocked_get_items.assert_called_once_with(
        mock_mpt_client,
        "PRD-1111-1111",
        ["ITM-1234-1234-1234-0001", "ITM-1234-1234-1234-0002", "ITM-1234-1234-1234-0003"],
    )


def test_get_administrative_item_ids_without_lines(mocker, mock_mpt_client):
    mocked_get_items = mocker.patch(
        "adobe_vipm.flows.utils.order.get_product_onetime_items_by_ids", autospec=True
    )

    result = get_administrative_item_ids(mock_mpt_client, "PRD-1111-1111", [])

    assert result == set()
    mocked_get_items.assert_not_called()

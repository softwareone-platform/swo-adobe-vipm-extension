import pytest
from mpt_extension_sdk.mpt_http.wrap_http_error import MPTHttpError

from adobe_vipm.adobe.constants import (
    ThreeYearCommitmentStatus,
)
from adobe_vipm.flows.constants import Param
from adobe_vipm.flows.mpt import (
    get_agreements_by_3yc_commitment_request_invitation,
    get_agreements_by_3yc_commitment_request_status,
    get_gc_price_lists_by_currency,
)


@pytest.mark.parametrize("is_recommitment", [True, False])
def test_get_agreements_by_3yc_commitment_request_status(mocker, settings, is_recommitment):
    param_external_id = (
        Param.THREE_YC_COMMITMENT_REQUEST_STATUS.value
        if not is_recommitment
        else Param.THREE_YC_RECOMMITMENT_REQUEST_STATUS.value
    )
    request_type_param_ext_id = (
        Param.THREE_YC.value if not is_recommitment else Param.THREE_YC_RECOMMITMENT.value
    )
    request_type_param_phase = "ordering" if not is_recommitment else "fulfillment"
    enroll_status_condition = (
        "any(parameters.fulfillment,and("
        f"eq(externalId,'{param_external_id}'),"
        f"in(displayValue,({ThreeYearCommitmentStatus.REQUESTED.value},{ThreeYearCommitmentStatus.ACCEPTED.value}))"
        ")"
        ")"
    )
    request_3yc_condition = (
        f"any(parameters.{request_type_param_phase},and("
        f"eq(externalId,'{request_type_param_ext_id}'),"
        "like(displayValue,*Yes*)"
        ")"
        ")"
    )
    status_condition = "eq(status,'Active')"
    product_condition = f"in(product.id,({','.join(settings.MPT_PRODUCTS_IDS)}))"
    rql_query = (
        f"and({status_condition},{enroll_status_condition}"
        f",{request_3yc_condition},{product_condition})&select=parameters"
    )
    mocked_get_by_query = mocker.patch(
        "adobe_vipm.flows.mpt.get_agreements_by_query", return_value=[{"id": "AGR-0001"}]
    )
    mocked_client = mocker.MagicMock()

    result = get_agreements_by_3yc_commitment_request_status(
        mocked_client, is_recommitment=is_recommitment
    )

    assert result == [{"id": "AGR-0001"}]
    mocked_get_by_query.assert_called_once_with(mocked_client, rql_query)


@pytest.mark.parametrize("status", ["Active", "processing"])
def test_get_agreements_by_3yc_commitment_request_invitation(
    mock_mpt_client, mock_mpt_get_agreements_by_query, status, settings
):

    rql_query = (
        f"and(eq(status,'{status}'),any(parameters.fulfillment,and(eq(externalId,'3YCCommitmentRequestStatus'),"
        f"in(displayValue,(REQUESTED,ACCEPTED)))),in(product.id,({','.join(settings.MPT_PRODUCTS_IDS)})))"
        "&select=lines,parameters,assets,subscriptions,product,listing"
    )

    get_agreements_by_3yc_commitment_request_invitation(
        mock_mpt_client, ("REQUESTED", "ACCEPTED"), status=status
    )  # act

    mock_mpt_get_agreements_by_query.assert_called_once_with(mock_mpt_client, rql_query)


def test_get_gc_price_lists_by_currency_reads_all_pages(
    requests_mocker, mpt_client, price_lists_url_factory, price_lists_page_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0),
        json=price_lists_page_factory([{"id": "PRC-1"}, {"id": "PRC-2"}], 3),
    )
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 2),
        json=price_lists_page_factory([{"id": "PRC-3"}], 3, 2),
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")

    assert result == [{"id": "PRC-1"}, {"id": "PRC-2"}, {"id": "PRC-3"}]


def test_get_gc_price_lists_by_currency_single_page(
    requests_mocker, mpt_client, price_lists_url_factory, price_lists_page_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0),
        json=price_lists_page_factory([{"id": "PRC-1"}], 1),
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")

    assert result == [{"id": "PRC-1"}]


def test_get_gc_price_lists_by_currency_stops_on_empty_page(
    requests_mocker, mpt_client, price_lists_url_factory, price_lists_page_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0),
        json=price_lists_page_factory([], 5),
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")

    assert result == []


def test_get_gc_price_lists_by_currency_http_error(
    requests_mocker, mpt_client, price_lists_url_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0),
        status=400,
        body="Bad Request",
    )

    with pytest.raises(MPTHttpError):
        get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")


def test_get_gc_price_lists_by_currency_keeps_price_list_repeated_across_pages_once(
    requests_mocker, mpt_client, price_lists_url_factory, price_lists_page_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0),
        json=price_lists_page_factory([{"id": "PRC-1"}, {"id": "PRC-2"}], 3),
    )
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 2),
        json=price_lists_page_factory([{"id": "PRC-2"}], 3, 2),
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")

    assert result == [{"id": "PRC-1"}, {"id": "PRC-2"}]


def test_get_gc_price_lists_by_currency_without_total_stops_on_short_page(
    requests_mocker, mpt_client, price_lists_url_factory
):
    first_page = [{"id": f"PRC-{index}"} for index in range(100)]
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 0), json={"data": first_page}
    )
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "USD", 100), json={"data": [{"id": "PRC-100"}]}
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "USD")

    assert result == [*first_page, {"id": "PRC-100"}]


def test_get_gc_price_lists_by_currency_encodes_query_values(
    requests_mocker, mpt_client, price_lists_url_factory, price_lists_page_factory
):
    requests_mocker.get(
        price_lists_url_factory("PRD-1111-1111", "US%26D", 0),
        json=price_lists_page_factory([{"id": "PRC-1"}], 1),
    )

    result = get_gc_price_lists_by_currency(mpt_client, "PRD-1111-1111", "US&D")

    assert result == [{"id": "PRC-1"}]

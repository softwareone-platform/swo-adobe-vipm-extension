import functools
import logging
from urllib.parse import quote

from django.conf import settings
from mpt_extension_sdk.mpt_http.base import MPTClient
from mpt_extension_sdk.mpt_http.mpt import get_agreements_by_query
from mpt_extension_sdk.mpt_http.wrap_http_error import wrap_mpt_http_error

from adobe_vipm.adobe.constants import ThreeYearCommitmentStatus
from adobe_vipm.flows.constants import Param

logger = logging.getLogger(__name__)

MPT_PAGE_LIMIT = 100


def get_agreements_by_3yc_commitment_request_status(
    mpt_client: MPTClient,
    *,
    is_recommitment: bool,
) -> list[dict]:
    """
    Retrieves active agreements having 3YC parameter enabled and 3YC status Requested or Accepted.

    Args:
        mpt_client: MPT API Client.
        is_recommitment: True if filter by recommitment status, otherwise by commitment status.

    Returns:
        Agreements.
    """
    param_external_id = (
        Param.THREE_YC_COMMITMENT_REQUEST_STATUS.value
        if not is_recommitment
        else Param.THREE_YC_RECOMMITMENT_REQUEST_STATUS.value
    )
    request_type_param_ext_id = (
        Param.THREE_YC.value if not is_recommitment else Param.THREE_YC_RECOMMITMENT.value
    )
    request_type_param_phase = (
        Param.PHASE_ORDERING.value if not is_recommitment else Param.PHASE_FULFILLMENT.value
    )

    enroll_status_condition = (
        "any(parameters.fulfillment,and("
        f"eq(externalId,'{param_external_id}'),"
        f"in(displayValue,({ThreeYearCommitmentStatus.REQUESTED},{ThreeYearCommitmentStatus.ACCEPTED}))"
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
        f"and({status_condition},{enroll_status_condition},"
        f"{request_3yc_condition},{product_condition})&select=parameters"
    )
    return get_agreements_by_query(mpt_client, rql_query)


def get_agreements_by_3yc_commitment_request_invitation(
    mpt_client: MPTClient, enroll_statuses: tuple[str, ...], status: str = "Active"
) -> list[dict]:
    """
    Retrieves active agreements having 3YC parameter enabled with provided 3YC statuses.

    Args:
        mpt_client: MPT API Client.
        enroll_statuses: Required enroll statuses.
        status: Agreement status.

    Returns:
        Agreements.
    """
    param_condition = (
        f"any(parameters.fulfillment,"
        f"and(eq(externalId,'3YCCommitmentRequestStatus'),in(displayValue,({','.join(enroll_statuses)}))))"
    )
    status_condition = f"eq(status,'{status}')"

    rql_query = (
        f"and({status_condition},{param_condition},in(product.id,({','.join(settings.MPT_PRODUCTS_IDS)})))"
        "&select=lines,parameters,assets,subscriptions,product,listing"
    )
    return get_agreements_by_query(mpt_client, rql_query)


def _has_more_pages(page: dict, fetched_count: int, limit: int) -> bool:
    """Check whether an MPT collection has items after the page just read."""
    page_size = len(page["data"])
    if not page_size:
        return False
    total = page.get("$meta", {}).get("pagination", {}).get("total")
    if total is None:
        return page_size == limit
    return fetched_count < total


def _get_all_pages(mpt_client: MPTClient, url: str, limit: int = MPT_PAGE_LIMIT) -> list[dict]:
    """
    Retrieves every page of an MPT collection query.

    Stops at the reported total or, when the response has no total, at the first short page.

    Args:
        mpt_client: MPT API Client.
        url: Collection URL with its RQL query, without limit and offset.
        limit: Page size.

    Returns:
        Items of all pages.
    """
    all_items: list[dict] = []
    while True:
        response = mpt_client.get(f"{url}&limit={limit}&offset={len(all_items)}")
        response.raise_for_status()
        page = response.json()
        page_items = page["data"]
        all_items.extend(page_items)
        if not _has_more_pages(page, len(all_items), limit):
            return all_items


@wrap_mpt_http_error
def get_gc_price_lists_by_currency(
    mpt_client: MPTClient, product_id: str, currency: str
) -> list[dict]:
    """
    Retrieves every price list of a product in a currency, reading all result pages.

    Pages are sorted by ID, and a price list returned on two pages is kept once.

    Args:
        mpt_client: MPT API Client.
        product_id: Product ID.
        currency: Price list currency.

    Returns:
        Price lists.
    """
    url = (
        "/catalog/price-lists"
        f"?eq(product.id,'{quote(product_id, safe='')}')"
        f"&eq(currency,'{quote(currency, safe='')}')"
        "&order=id"
    )
    price_lists = _get_all_pages(mpt_client, url)
    return list({price_list["id"]: price_list for price_list in price_lists}.values())


@functools.cache
def get_cached_gc_price_lists_by_currency(
    mpt_client: MPTClient, product_id: str, currency: str
) -> list[dict]:
    """
    Retrieves every price list of a product in a currency, fetched once per process.

    Args:
        mpt_client: MPT API Client.
        product_id: Product ID.
        currency: Price list currency.

    Returns:
        Price lists.
    """
    return get_gc_price_lists_by_currency(mpt_client, product_id, currency)

from enum import StrEnum

from adobe_vipm.adobe.constants import (
    MAXLEN_ADDRESS_LINE_1,
    MAXLEN_ADDRESS_LINE_2,
    MAXLEN_CITY,
    MAXLEN_COMPANY_NAME,
    MAXLEN_PHONE_NUMBER,
    MAXLEN_POSTAL_CODE,
    MINLEN_COMPANY_NAME,
    MINQTY_CONSUMABLES,
    MINQTY_LICENSES,
)
from adobe_vipm.flows.errors import ValidationError


class OrderType(StrEnum):
    """Order types."""

    PURCHASE = "Purchase"
    CHANGE = "Change"
    TERMINATION = "Termination"
    CONFIGURATION = "Configuration"


class RenewalPath(StrEnum):
    """Values of the renewalPath property carried by the renewal payload."""

    ANNIVERSARY = "anniversary"
    NOW = "now"


class Param(StrEnum):
    """Parameters external ids."""

    ADDRESS = "address"
    ADOBE_SKU = "adobeSKU"
    AGENCY_TYPE = "companyAgencyType"
    COMPANY_NAME = "companyName"
    CONTACT = "contact"
    CUSTOMER_ID = "customerId"
    MEMBERSHIP_ID = "membershipId"
    COTERM_DATE = "cotermDate"
    AGREEMENT_TYPE = "agreementType"
    THREE_YC = "3YC"
    THREE_YC_RECOMMITMENT = "3YCRecommit"
    THREE_YC_LICENSES = "3YCLicenses"
    THREE_YC_MIN_LICENSES = "3YCMinLicenses"
    THREE_YC_CONSUMABLES = "3YCConsumables"
    THREE_YC_MIN_CONSUMABLES = "3YCMinConsumables"
    THREE_YC_ENROLL_STATUS = "3YCEnrollStatus"
    THREE_YC_COMMITMENT_REQUEST_STATUS = "3YCCommitmentRequestStatus"
    THREE_YC_COMMITMENT_REQUEST_LICENSES = "3YCCommitmentRequestLicenses"
    THREE_YC_COMMITMENT_REQUEST_CONSUMABLES = "3YCCommitmentRequestConsumables"
    THREE_YC_COMMITMENT_REQUEST_START_DATE = "3YCCommitmentRequestStartDate"
    THREE_YC_COMMITMENT_REQUEST_END_DATE = "3YCCommitmentRequestEndDate"
    THREE_YC_RECOMMITMENT_REQUEST_STATUS = "3YCRecommitmentRequestStatus"
    THREE_YC_RECOMMITMENT_REQUEST_LICENSES = "3YCRecommitmentRequestLicenses"
    THREE_YC_RECOMMITMENT_REQUEST_CONSUMABLES = "3YCRecommitmentRequestConsumables"
    THREE_YC_RECOMMITMENT_REQUEST_START_DATE = "3YCRecommitmentRequestStartDate"
    THREE_YC_RECOMMITMENT_REQUEST_END_DATE = "3YCRecommitmentRequestEndDate"
    THREE_YC_START_DATE = "3YCStartDate"
    THREE_YC_END_DATE = "3YCEndDate"
    MARKET_SEGMENT_ELIGIBILITY_STATUS = "marketSegmentEligibilityStatus"
    MARKET_EDUCATION_SUB_SEGMENTS = "educationSubSegment"
    CURRENT_QUANTITY = "currentQuantity"
    USED_QUANTITY = "usedQuantity"
    RENEWAL_QUANTITY = "renewalQuantity"
    RENEWED_QUANTITY = "renewedQuantity"
    RENEWAL_DATE = "renewalDate"
    DUE_DATE = "dueDate"
    RETRY_COUNT = "retryCount"
    GLOBAL_CUSTOMER = "globalCustomer"
    DEPLOYMENTS = "deployments"
    DEPLOYMENT_ID = "deploymentId"
    LAST_SYNC_DATE = "lastSyncDate"
    CHANGE_RESELLER_CODE = "changeResellerCode"
    ADOBE_CUSTOMER_ADMIN_EMAIL = "adobeCustomerAdminEmail"
    PHASE_ORDERING = "ordering"
    PHASE_FULFILLMENT = "fulfillment"
    FLEXIBLE_DISCOUNTS = "flexibleDiscounts"
    LINKED_MEMBERSHIP_ID = "lmID"
    LINKED_MEMBERSHIP_NAME = "lmName"
    LINKED_MEMBERSHIP_TYPE = "lmType"
    LINKED_MEMBERSHIP_ROLE = "lmRole"
    LINKED_MEMBERSHIP_CREATED = "lmCreated"
    ADOBE_ORDER_IDS = "adobeOrderIds"
    LATE_RENEWALS_INFO = "lateRenewalsInfo"
    SWITCH_PAYLOAD = "switchPayload"
    RENEWAL_PAYLOAD = "renewalPayload"


PARAM_REQUIRED_CUSTOMER_ORDER = (
    Param.COMPANY_NAME.value,
    Param.ADDRESS.value,
    Param.CONTACT.value,
)

PARAM_OPTIONAL_CUSTOMER_ORDER = (
    Param.THREE_YC.value,
    Param.THREE_YC_CONSUMABLES.value,
    Param.THREE_YC_LICENSES.value,
)

PARAM_REQUIRED_CUSTOMER_ORDER_LGA = (Param.AGENCY_TYPE.value,)

PARAM_NEW_CUSTOMER_PARAMETERS = (
    PARAM_REQUIRED_CUSTOMER_ORDER
    + PARAM_OPTIONAL_CUSTOMER_ORDER
    + PARAM_REQUIRED_CUSTOMER_ORDER_LGA
)


STATUS_MARKET_SEGMENT_ELIGIBLE = "eligible"
STATUS_MARKET_SEGMENT_NOT_ELIGIBLE = "not-eligible"
STATUS_MARKET_SEGMENT_PENDING = "pending"

TRANSFER_CUSTOMER_PARAMETERS = (
    Param.ADOBE_CUSTOMER_ADMIN_EMAIL.value,
    Param.CHANGE_RESELLER_CODE.value,
)

GOVERNMENT_AGENCY_TYPE_FEDERAL = "FEDERAL"
GOVERNMENT_AGENCY_TYPE_STATE = "STATE"

VALID_GOVERNMENT_AGENCY_TYPES = {GOVERNMENT_AGENCY_TYPE_FEDERAL, GOVERNMENT_AGENCY_TYPE_STATE}

CANCELLATION_WINDOW_DAYS = 14
EARLY_RENEWAL_LOOKBACK_DAYS = 30
GLOBAL_SUFFIX = "_global"
NUMBER_OF_DAYS_ALLOW_DOWNSIZE_IF_3YC = 365

ADOBE_ERR_MSG = "The `{title}` is not valid: {details}."

ERR_ADOBE_COMPANY_NAME = ValidationError("VIPM0001", ADOBE_ERR_MSG)
ERR_ADOBE_ADDRESS = ValidationError("VIPM0003", ADOBE_ERR_MSG)
ERR_ADOBE_CONTACT = ValidationError("VIPM0004", ADOBE_ERR_MSG)
ERR_ADOBE_MEMBERSHIP_ID = ValidationError("VIPM0005", ADOBE_ERR_MSG)
ERR_ADOBE_AGENCY_TYPE = ValidationError("VIPM0005", ADOBE_ERR_MSG)
ERR_ADOBE_MEMBERSHIP_ID_ITEM = ValidationError(
    "VIPM0006",
    "The provided `{title}` contains the item with SKU `{item_sku}` "
    "that is not part of the product definition.",
)
ERR_ADOBE_MEMBERSHIP_ID_INACTIVE_ACCOUNT = ValidationError(
    "VIPM0007",
    "Customer account is inactive or blocked. Adobe status code is `{status}`.",
)

ERR_ADOBE_CUSTOMER_ADMIN_EMAIL = ValidationError(
    "VIPM0037", "The customer admin Email is not valid"
)

ERR_COMPANY_NAME_LENGTH = ValidationError(
    "VIPM0008",
    "The provided `{title}` length must be between "
    f"{MINLEN_COMPANY_NAME} and {MAXLEN_COMPANY_NAME} characters.",
)
ERR_COMPANY_NAME_CHARS = ValidationError(
    "VIPM0009",
    "The provided `{title}` must only contain letters, digits, spaces, "
    "commas, periods, ampersands, hyphens, apostrophes, parentheses, "
    "forward slashes, backslashes, double quotes, and underscores.",
)
ERR_ADDRESS = ValidationError(
    "VIPM0010",
    "The `{title}` contains invalid components: {errors}.",
)

ERR_COUNTRY_CODE = "The provided `Country` is not valid"
ERR_STATE_OR_PROVINCE = "The provided `State/Region` is not valid"
ERR_STATE_DID_YOU_MEAN = " (Did you mean {suggestion} ?)"
ERR_POSTAL_CODE_FORMAT = "The provided `ZIP/Postal code` is not valid"
ERR_POSTAL_CODE_LENGTH = (
    "The provided `ZIP/Postal code` is too long, "
    f"the maximum length is {MAXLEN_POSTAL_CODE} characters"
)
ERR_ADDRESS_LINE_1_LENGTH = (
    "The provided `Address line 1` is too long, the maximum "
    f"length is {MAXLEN_ADDRESS_LINE_1} characters"
)
ERR_ADDRESS_LINE_2_LENGTH = (
    "The provided `Address line 2` is too long, the maximum "
    f"length is {MAXLEN_ADDRESS_LINE_2} characters"
)
ERR_CITY_LENGTH = f"The provided `City` is too long, the maximum length is {MAXLEN_CITY} characters"
ERR_CONTACT = ValidationError(
    "VIPM0011",
    "The `{title}` contains invalid components: {errors}.",
)
ERR_FIRST_NAME_FORMAT = (
    "The provided `First name` must only contain letters, "
    "digits, spaces, commas, periods, ampersands, apostrophes, "
    "backslashes, and double quotes."
)
ERR_LAST_NAME_FORMAT = (
    "The provided `Last name` must only contain letters, "
    "digits, spaces, commas, periods, ampersands, apostrophes, "
    "backslashes, and double quotes."
)
ERR_EMAIL_FORMAT = "The provided `Email` is not valid"
ERR_PHONE_NUMBER_LENGTH = (
    "The provided `Phone number` is too long, "
    f"the maximum length is {MAXLEN_PHONE_NUMBER} characters"
)

ERR_VIPM_UNHANDLED_EXCEPTION = ValidationError(
    "VIPM0012",
    "Order can't be processed. Failure reason: {error}.",
)

ERR_3YC_QUANTITY_LICENSES = ValidationError(
    "VIPM0013",
    f"The `{{title}}` must be an integer number equal to {MINQTY_LICENSES} or greater.",
)

ERR_3YC_QUANTITY_CONSUMABLES = ValidationError(
    "VIPM0014",
    f"The `{{title}}` must be an integer number equal to {MINQTY_CONSUMABLES} or greater.",
)

ERR_3YC_NO_MINIMUMS = ValidationError(
    "VIPM0015",
    "To request 3-year commitment benefits you must fill at least one parameter between "
    "`{title_min_licenses}` and `{title_min_consumables}`.",
)
ERR_DUPLICATED_ITEMS = ValidationError(
    "VIPM0016",
    "The order cannot contain multiple lines for the same item: {duplicates}.",
)
ERR_EXISTING_ITEMS = ValidationError(
    "VIPM0017", "The order cannot contain new lines for an existing item: {duplicates}."
)

ERR_ADOBE_ERROR = ValidationError("VIPM0011", "Adobe returned an error: {details}.")
ERR_ADOBE_MEMBERSHIP_ID_EMPTY = ValidationError(
    "VIPM0018", "No active items have been found for this membership."
)

ERR_ADOBE_MEMBERSHIP_PROCESSING = ValidationError(
    "VIPM0032", "Error processing the membership {membership_id}: {error}"
)

ERR_ADOBE_RESSELLER_CHANGE_PREVIEW = ValidationError(
    "VIPM0036", "Error processing the reseller change code {reseller_change_code}: {error}"
)


ERR_ADOBE_RESSELLER_CHANGE_LINES = ValidationError(
    "VIPM0036",
    (
        "Due to reseller change requirements, it is not possible "
        "to add additional items to this order. Only "
        "the automatically included item can be processed"
    ),
)
ERR_ADOBE_GOVERNMENT_VALIDATE_IS_LGA = ValidationError(
    "VIPM0038",
    (
        "This Adobe account is for a Large Government Agency. "
        "Please use the Adobe VIP Marketplace for Large Government Agencies product."
    ),
)

ERR_ADOBE_GOVERNMENT_VALIDATE_IS_NOT_LGA = ValidationError(
    "VIPM0039",
    (
        "This Adobe account is a Government account. "
        "Please use the Adobe VIP Marketplace for Government product."
    ),
)

ERR_PROCESSING_TRANSFER_LINES = ValidationError(
    "VIPM0042", "Errors processing transfer lines: {details}"
)

ERR_ADOBE_MEMBERSHIP_NOT_FOUND = "Membership not found"
ERR_ADOBE_UNEXPECTED_ERROR = "Adobe returned an unexpected error"


MPT_ORDER_STATUS_PROCESSING = "Processing"
MPT_ORDER_STATUS_QUERYING = "Querying"
MPT_ORDER_STATUS_COMPLETED = "Completed"

TEMPLATE_NAME_TRANSFER = "Transfer"
TEMPLATE_NAME_BULK_MIGRATE = "BulkMigrate"
TEMPLATE_NAME_PURCHASE = "Purchase"
TEMPLATE_NAME_CHANGE = "Change"
TEMPLATE_NAME_DELAYED = "Delayed"
TEMPLATE_NAME_TERMINATION = "Termination"
TEMPLATE_NAME_SCREENING = "Screening"
TEMPLATE_ASSET_DEFAULT = "Default"
TEMPLATE_CONFIGURATION_AUTORENEWAL_ENABLE = "EnableAutoRenewal"
TEMPLATE_CONFIGURATION_AUTORENEWAL_DISABLE = "DisableAutoRenewal"
TEMPLATE_SUBSCRIPTION_AUTORENEWAL_ENABLE = "Renewing"
TEMPLATE_SUBSCRIPTION_AUTORENEWAL_DISABLE = "Expiring"
TEMPLATE_SUBSCRIPTION_EXPIRED = "Expired"
TEMPLATE_SUBSCRIPTION_TERMINATION = "Terminated"
TEMPLATE_NAME_QUERY_3YC = "3ycAccept"
TEMPLATE_EDUCATION_QUERY_SUBSEGMENT = "EduSubSegment"

MARKET_SEGMENT_COMMERCIAL = "COM"
MARKET_SEGMENT_EDUCATION = "EDU"
MARKET_SEGMENT_GOVERNMENT = "GOV"
MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY = "GOV_LGA"

MARKET_SEGMENTS = {
    MARKET_SEGMENT_COMMERCIAL: "COM",
    MARKET_SEGMENT_GOVERNMENT: "GOV",
    MARKET_SEGMENT_EDUCATION: "EDU",
    MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY: "GOV",
}

MARKET_SEGMENT_TO_AIRTABLE_SEGMENT = {
    MARKET_SEGMENT_COMMERCIAL: "Commercial",
    MARKET_SEGMENT_GOVERNMENT: "Government",
    MARKET_SEGMENT_EDUCATION: "Education",
    MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY: "LargeGovernment",
}


FAKE_CUSTOMERS_IDS = {
    MARKET_SEGMENT_COMMERCIAL: "1234567890",
    MARKET_SEGMENT_GOVERNMENT: "1234567890GOV",
    MARKET_SEGMENT_EDUCATION: "1234567890EDU",
    MARKET_SEGMENT_LARGE_GOVERNMENT_AGENCY: "1234567890GOV",
}

ERR_INVALID_TERMINATION_ORDER_QUANTITY = ValidationError(
    "VIPM0033",
    "Cannot return the entire quantity of all subscriptions in this order. "
    "Consider disabling auto-renewal for these subscriptions "
    "instead using a Configuration Order.",
)

ERR_DOWNSIZE_MINIMUM_3YC_LICENSES = (
    "The order has failed. The reduction in quantity would place the account"
    " below the minimum commitment of {minimum_licenses} licenses for the three-year commitment."
)


ERR_DOWNSIZE_MINIMUM_3YC_CONSUMABLES = (
    "The order has failed. The reduction in quantity would place the account below the minimum"
    " commitment of {minimum_consumables} consumables for the three-year commitment."
)


ERR_DOWNSIZE_MINIMUM_3YC_GENERIC = (
    "The order has failed. The reduction in quantity would place the account below the "
    "minimum commitment of {minimum_licenses} licenses or {minimum_consumables} consumables"
    " for the three-year commitment."
)

ERR_DOWNSIZE_MINIMUM_3YC_VALIDATION = ValidationError(
    "VIPM0020",
    "{error}",
)

ERR_COMMITMENT_3YC_LICENSES = (
    "The quantity selected of {selected_licenses} would place the account below the "
    "minimum commitment of {minimum_licenses} licenses for the three-year commitment."
)

ERR_COMMITMENT_3YC_CONSUMABLES = (
    "The quantity selected of {selected_consumables} would place the account below the "
    "minimum commitment of {minimum_consumables} consumables for the three-year commitment."
)

ERR_COMMITMENT_3YC_VALIDATION = ValidationError(
    "VIPM0034",
    "{error}",
)

ERR_COMMITMENT_3YC_EXPIRED_REJECTED_NO_COMPLIANT = ValidationError(
    "VIPM0035",
    "The 3-year commitment is in status {status}. Please contact support to renew the commitment.",
)

ERR_UPDATING_TRANSFER_ITEMS = ValidationError(
    "VIPM0021",
    "Do not add or remove items, and do not modify the quantities of any items. "
    "You may make these changes using a Change order once this order completes.",
)

ERR_NO_RETURABLE_ERRORS_FOUND = ValidationError(
    "VIPM0022",
    "No Adobe orders that match the desired quantity delta have been found for the "
    "following SKUs: {non_returnable_skus}.",
)

ERR_INVALID_RENEWAL_STATE = ValidationError(
    "VIPM0023", "Can't update renewal quantity. Adobe API error: {error}."
)

ERR_MARKET_SEGMENT_NOT_ELIGIBLE = ValidationError(
    "VIPM0024", "The agreement is not eligible for market segment {segment}."
)

ERR_DUE_DATE_REACHED = ValidationError(
    "VIPM0025",
    "Due date {due_date} for order processing is reached.",
)

ERR_COTERM_DATE_IN_LAST_24_HOURS = ValidationError(
    "VIPM0034",
    "Orders cannot be placed within 24 hours of the renewal date. "
    "Please wait until after the renewal date and make your required "
    "changes with Change, Configuration, or Termination Orders.",
)

ERR_UNRECOVERABLE_ADOBE_ORDER_STATUS = ValidationError(
    "VIPM0026",
    "Unrecoverable Adobe Order status: {description}",
)

ERR_UNEXPECTED_ADOBE_ERROR_STATUS = ValidationError(
    "VIPM0027",
    "Unexpected status ({status}) received from Adobe.",
)

ERR_ADOBE_TRANSFER_PREVIEW = ValidationError(
    "VIPM0028",
    "Adobe API transfer validation error. {error}.",
)

ERR_MEMBERSHIP_ITEMS_DONT_MATCH = ValidationError(
    "VIPM0029",
    "The items owned by the given membership don't match the order (sku or quantity): {lines}.",
)

ERR_MEMBERSHIP_HAS_BEEN_TRANSFERED = ValidationError(
    "VIPM0030",
    "Membership has already been migrated.",
)

ERR_ADOBE_SUBSCRIPTION_UPDATE_ERROR = ValidationError("VIPM0031", "{error}")

ERR_NO_SUBSCRIPTIONS_WITHOUT_DEPLOYMENT = (
    "No subscriptions found without deployment ID to be added to the main agreement",
)

ERR_CUSTOMER_LOST_EXCEPTION = ValidationError("VIPM0039", "{error}")

ERR_SKU_AVAILABILITY = ValidationError(
    "VIPM0038",
    "The following SKUs are expired: {missing_skus}. Available SKUs: {available_skus}.",
)

ERR_SKU_NOT_FOUND = ValidationError(
    "VIPM0041",
    "{message}",
)

ERR_LGA_QUANTITIES = ValidationError(
    "VIPM0040",
    "The quantity selected must be greater than 100 licenses for Large Government Agency.",
)

ERR_MANUAL_RENEWAL_PREVIEW_FAILED = ValidationError(
    "VIPM0043",
    "Manual renewal preview failed for subscription {subscription_id}: {error}.",
)

ERR_MANUAL_RENEWAL_ORDER_FAILED = ValidationError(
    "VIPM0044",
    "Manual renewal order failed for subscription {subscription_id}: {error}.",
)

ERR_RENEWAL_SUBSCRIPTION_NOT_FOUND = ValidationError(
    "VIPM0045",
    "The Adobe subscription {subscription_id} referenced by the renewal plan was not found.",
)

ERR_RENEWAL_PREVIEW_FAILED = ValidationError(
    "VIPM0046",
    "The renewal preview validation failed: {error}.",
)

ERR_RENEWAL_NET_NEW_FAILED = ValidationError(
    "VIPM0047",
    "Failed to create the scheduled subscription for offer {offer_id}: {error}.",
)

ERR_RENEWAL_SUBSCRIPTION_UPDATE_FAILED = ValidationError(
    "VIPM0048",
    "Failed to update the auto-renewal preference of subscription {subscription_id}: {error}.",
)

ERR_RENEWAL_ORDER_FAILED = ValidationError(
    "VIPM0049",
    "The renewal order failed: {error}.",
)

ERR_RENEWAL_RETURN_FAILED = ValidationError(
    "VIPM0050",
    "Failed to return the previous renewal order for subscription {subscription_id}: {error}.",
)

ERR_RENEWAL_RETURN_WINDOW_CLOSED = ValidationError(
    "VIPM0053",
    "The previous renewal order {order_id} of subscription {subscription_id} was placed on "
    "{creation_date}, outside the {window_days}-day return window, so it cannot be returned.",
)

ERR_PARTIAL_RETURN_INCOMPLETE = ValidationError(
    "VIPM0058",
    "The downsize could not be completed after part of it was already returned to Adobe. "
    "Returned lines were not undone. {details}. Error: {error}.",
)

ERR_RETURN_VIOLATES_3YC = ValidationError(
    "VIPM0059",
    "Adobe rejected the return because it would reduce the three-year commitment below its "
    "minimum commit quantity: {error}.",
)

ERR_ADOBE_ACCOUNT_COMPLIANCE_BLOCK = ValidationError(
    "VIPM0060",
    "Account creation failed during screening as part of Adobe's ongoing trade compliance "
    "program. Please contact your SoftwareOne representative.",
)

ERR_AUTO_RENEWAL_NOT_SUPPORTED = ValidationError(
    "VIPM0061",
    "Auto-renewal cannot be turned on for {items}: Adobe does not support auto-renewal "
    "for these items. Please keep auto-renewal off for them.",
)

ERR_EARLY_RENEWAL_IN_PROGRESS = ValidationError(
    "VIPM0051",
    "An early renewal has already been placed for this agreement, so Change, "
    "Configuration and Termination orders are locked until it takes effect at "
    "the anniversary date. Please re-open the renewal wizard to make "
    "renewal-affecting changes.",
)

ERR_RENEWAL_STAGED = ValidationError(
    "VIPM0054",
    "A renewal has been staged for this agreement, so Change, Configuration and "
    "Termination orders are locked until it takes effect at the anniversary date. "
    "Please re-open the renewal wizard to make renewal-affecting changes.",
)

ERR_FLEX_DISCOUNT_CODE_LIMIT = ValidationError(
    "VIPM0052",
    "Only one flexible discount code per line item is allowed: {error}.",
)

ERR_RENEWAL_FLEX_DISCOUNT_REFUSED = ValidationError(
    "VIPM0055",
    "Adobe did not confirm the flexible discount code(s) of the renewal plan, "
    "so nothing was changed: {refusals}.",
)

ERR_RENEWAL_NOW_FLEX_DISCOUNT_REFUSED = ValidationError(
    "VIPM0056",
    "Adobe did not confirm the flexible discount code(s) selected for the early renewal, "
    "so nothing was renewed or invoiced: {refusals}.",
)

ERR_LAPSED_GLOBAL_CUSTOMER_REVIVAL = ValidationError(
    "VIPM0062",
    "The lapsed membership has been transferred, but it belongs to a global sales customer, "
    "whose account revival cannot be completed automatically. Please contact support.",
)

ERR_RENEWAL_PLANNED_DATE_PASSED = ValidationError(
    "VIPM0057",
    "This renewal plan was built for the {planned_date} renewal date, but the customer's "
    "renewal date is now {coterm_date}, so nothing was changed. Please re-open the renewal "
    "wizard to plan the next renewal.",
)


class AssetStatus(StrEnum):
    """MPT asset statuses."""

    ACTIVE = "Active"
    TERMINATED = "Terminated"


class SubscriptionStatus(StrEnum):
    """MPT subscription statuses."""

    TERMINATED = "Terminated"
    EXPIRED = "Expired"
    ACTIVE = "Active"


class AgreementStatus(StrEnum):
    """MPT agreement statuses."""

    NEW = "New"
    DRAFT = "Draft"
    PROVISIONING = "Provisioning"
    UPDATING = "Updating"
    ACTIVE = "Active"
    TERMINATED = "Terminated"
    FAILED = "Failed"
    DELETED = "Deleted"


class TeamsColorCode(StrEnum):
    """Color codes for the Teams notifications."""

    # TODO: add all used colors
    ORANGE = "FFA500"


class ItemTermsModel(StrEnum):
    """MPT item terms model."""

    ONE_TIME = "one-time"
    USAGE = "usage"
    QUANTITY = "quantity"


# Placeholder one-time item used to carry an early renewal ("renew now") that
# has no quantity/discount changes. It has no counterpart in the Adobe/Airtable
# SKU catalog, so it must be skipped wherever agreement lines are resolved
# against Adobe SKUs. Order lines drop it in split_downsizes_upsizes_new.
ITEM_EXTERNAL_ID_EARLY_RENEWAL_NO_CHANGE = "adobe-early-renewal-no-change"


class AgreementType(StrEnum):
    """Agreement type parameter values."""

    NEW = "New"
    MIGRATE = "Migrate"
    TRANSFER = "Transfer"


AGREEMENT_VISIBLE_PARAMETERS: dict[str, list[str]] = {
    AgreementType.NEW.value: [
        Param.AGREEMENT_TYPE.value,
        Param.COMPANY_NAME.value,
        Param.ADDRESS.value,
        Param.CONTACT.value,
        Param.CUSTOMER_ID.value,
        Param.COTERM_DATE.value,
        Param.DUE_DATE.value,
        Param.LAST_SYNC_DATE.value,
        Param.THREE_YC.value,
        Param.THREE_YC_LICENSES.value,
        Param.THREE_YC_CONSUMABLES.value,
        Param.THREE_YC_ENROLL_STATUS.value,
        Param.THREE_YC_START_DATE.value,
        Param.THREE_YC_END_DATE.value,
        Param.THREE_YC_COMMITMENT_REQUEST_STATUS.value,
        Param.THREE_YC_RECOMMITMENT.value,
        Param.THREE_YC_RECOMMITMENT_REQUEST_STATUS.value,
        Param.GLOBAL_CUSTOMER.value,
        Param.DEPLOYMENT_ID.value,
        Param.DEPLOYMENTS.value,
    ],
    AgreementType.MIGRATE.value: [
        Param.AGREEMENT_TYPE.value,
        Param.COMPANY_NAME.value,
        Param.ADDRESS.value,
        Param.CONTACT.value,
        Param.MEMBERSHIP_ID.value,
        Param.CUSTOMER_ID.value,
        Param.COTERM_DATE.value,
        Param.DUE_DATE.value,
        Param.LAST_SYNC_DATE.value,
        Param.THREE_YC.value,
        Param.THREE_YC_LICENSES.value,
        Param.THREE_YC_CONSUMABLES.value,
        Param.THREE_YC_ENROLL_STATUS.value,
        Param.THREE_YC_START_DATE.value,
        Param.THREE_YC_END_DATE.value,
        Param.THREE_YC_COMMITMENT_REQUEST_STATUS.value,
        Param.THREE_YC_RECOMMITMENT.value,
        Param.THREE_YC_RECOMMITMENT_REQUEST_STATUS.value,
        Param.GLOBAL_CUSTOMER.value,
        Param.DEPLOYMENT_ID.value,
        Param.DEPLOYMENTS.value,
    ],
    AgreementType.TRANSFER.value: [
        Param.AGREEMENT_TYPE.value,
        Param.COMPANY_NAME.value,
        Param.ADDRESS.value,
        Param.CONTACT.value,
        Param.ADOBE_CUSTOMER_ADMIN_EMAIL.value,
        Param.CHANGE_RESELLER_CODE.value,
        Param.CUSTOMER_ID.value,
        Param.COTERM_DATE.value,
        Param.DUE_DATE.value,
        Param.LAST_SYNC_DATE.value,
        Param.THREE_YC.value,
        Param.THREE_YC_LICENSES.value,
        Param.THREE_YC_CONSUMABLES.value,
        Param.THREE_YC_ENROLL_STATUS.value,
        Param.THREE_YC_START_DATE.value,
        Param.THREE_YC_END_DATE.value,
        Param.THREE_YC_COMMITMENT_REQUEST_STATUS.value,
        Param.THREE_YC_RECOMMITMENT.value,
        Param.THREE_YC_RECOMMITMENT_REQUEST_STATUS.value,
        Param.GLOBAL_CUSTOMER.value,
        Param.DEPLOYMENT_ID.value,
        Param.DEPLOYMENTS.value,
    ],
    "GOV_LGA": [
        Param.AGENCY_TYPE.value,
    ],
    "EDU": [
        Param.MARKET_EDUCATION_SUB_SEGMENTS.value,
    ],
}

# Architecture

This document describes the structure, major components, boundaries, and layer
responsibilities of `swo-adobe-vipm-extension`. For configuration, local setup,
external systems, testing, and migrations, see the documents linked below.

## Purpose

`swo-adobe-vipm-extension` is a SoftwareOne Marketplace Platform (MPT) extension
for the Adobe VIP Marketplace program. It fulfils and validates Adobe orders
(purchase, change, transfer, reseller transfer, termination, configuration),
synchronises agreements, subscriptions, and pricing from Adobe, manages
three-year commitments (3YC), and runs reseller/transfer operational jobs.

It is built on the MPT Extension SDK and runs as the registered `swo.mpt.ext`
extension (`pyproject.toml` `[project.entry-points."swo.mpt.ext"]` ->
`adobe_vipm.apps:ExtensionConfig`).

## Entry points

- `adobe_vipm/apps.py` — Django `ExtensionConfig` (SDK `DjAppConfig`).
- `adobe_vipm/extension.py` — registers the SDK hooks:
  - order fulfilment event listener (`orders`) -> `fulfill_order(client, order)`
  - order validation endpoint (`POST /v1/orders/validate`) -> `validate_order(client, order)`
- `adobe_vipm/management/commands/` — Django management commands run by the
  worker (see Management commands).

## Layers

1. **Entry layer** (`extension.py`) — receives order events and validation requests.
2. **Fulfilment** (`flows/fulfillment/`) — `fulfill_order()` in `base.py` routes by
   order type to `purchase.py`, `change.py`, `transfer.py`, `reseller_transfer.py`,
   `termination.py`, and `configuration.py` (change-order downsizes use Adobe
   partial returns through `downsize_returns.py` and `return_submission.py`,
   documented in [partial-returns.md](partial-returns.md)); change orders carrying a
   `switchPayload` or `renewalPayload` ordering parameter are routed to
   `switch.py` (mid-term upgrades), `renewal.py` (at-anniversary renewals) and
   `renewal_now.py` (renew-now renewals, `renewalPath: "now"`, documented in
   [renew-now.md](renew-now.md)); configuration orders carrying a
   `renewalPayload` are routed to the same two renewal flows, because the
   renewal wizard submits a plan that changes only renew decisions as a
   configuration order, and `renewal.py` keeps the configuration templates for
   them; `switch.py` fails a mid-term upgrade while a renewal is in place for the
   agreement (`FailSwitchWhileRenewalInPlace`: an early renewal pending effect,
   `VIPM0051`, or an at-anniversary renewal staged, `VIPM0054`), from the same
   reads in `flows/utils/renewal_lock.py` that refuse native Change,
   Configuration and Termination orders at validation, because the upgrade
   wizard creates its order directly in Processing and draft validation never
   runs for it; the SWITCH order commits each line with the `offerId` of the
   `PREVIEW_SWITCH` line with the same `extLineItemNumber` (the customer's
   discount level), not the payload's Level 1 offer from Adobe's
   offer-switch-paths, keeping the payload's offer and warning operations only
   when the preview returns no such line for the same product (partial SKU);
   each committed offer is logged next to the payload's and the preview's, and
   operations are warned, without failing the order, when a committed offer is
   not at the customer's discount level for its offer type (a level Adobe does
   not return is not compared, and the line is logged as not verified);
   once Adobe completes a SWITCH, `switch.py` sets the renewal quantity of
   every switched subscription that is still active and set to auto-renew to its
   current quantity (`AlignSwitchRenewalQuantities`, through the Adobe client's
   idempotent-write session, which also retries PATCH; Adobe ignores a renewal
   quantity while auto-renewal is off), and a failure there is reported rather
   than failing the order, since the SWITCH cannot be undone; the at-anniversary
   flow in `renewal.py` first fails the order with `VIPM0057`, before any Adobe
   change, when the payload's `plannedCotermDate` (the coterm date the wizard
   built the plan for) differs from Adobe's current coterm date
   (`ValidatePlannedCotermDate`: an order still processing after the anniversary
   would otherwise apply the plan to the following year's renewal; a payload
   without the date skips the check), then enables auto-renewal, stores the plan's discount codes
   (each codes update also sends the renewal quantity, because Adobe resets it to the current
   quantity on an update that omits it: a planned increase already there, so the codes are
   previewed at it, otherwise the quantity the subscription holds) and confirms them with Adobe before it creates any net-new scheduled subscription
   (`ValidateRenewalDiscountCodes`: Adobe validates codes only through
   `PREVIEW_RENEWAL`, so an automated preview judges the codes stored on the
   existing subscriptions and a line-item preview judges the net-new offers'
   codes; any code without `result: SUCCESS` fails the order), then increases,
   decreases and disables the renewal quantities; a confirmed failure at any step
   restores every subscription it changed to its snapshot, clearing an added code
   with `reset-flex-discount-codes` because an empty list does not clear it, and
   any other error that escapes before the order completes (for example a
   transport failure, after which the order is retried) reverses the same
   changes first (`ReverseRenewalChangesOnError`), so a retry starts from the
   customer's own state; only the confirmed codes are recorded as redeemed; `renewal.py` also hosts the 3YC
   committed-minimum floor guard (`Validate3YCRenewalFloor`)
   that both renewal flows run before mutating Adobe; `purchase.py` reads the
   status of the Adobe customer account right after it is created or re-read
   (`CheckAccountStatus`, statuses in `AdobeCustomerStatus`): while the account
   is Pending (`1002`) the run stops before any preview or `NEW` order is sent
   to Adobe, and the status is evaluated again on the next run; the step does
   not update the order while Pending, so the customer ID saved by
   `CreateCustomer` and the normal due date handling (`SetupDueDate`) still
   apply; while the account is in Screening (`1023`), `RollScreeningDueDate`,
   which runs before `SetupDueDate`, moves `dueDate` to today +
   `DUE_DATE_DAYS`, writing the order only when the value changes (at most once
   a day); because the roll comes before the expiry check, an order in
   Screening is not failed on the due date, even when the date was reached
   while the account was still Pending; a Compliance Block (`1022`) fails the
   order with `VIPM0060` and then alerts operations once (error log and Teams
   card with the order, the agreement and the Adobe customer ID); it uses
   `mark_order_as_failed` and not
   `switch_order_to_failed`, because the agreement of a new Purchase order is
   not Active yet, so there is nothing to synchronize and no synchronization
   error can drop the alert or replace the error; while the account is in
   Screening (`1023`) the step sets the `Screening` processing template and
   stops the run the same way as for Pending; any other status continues,
   after the `Purchase` template is restored when the order is on the
   `Screening` template; a template is written only when it differs from the
   order's current one (compared by id); in Screening, when the product has no
   template named `Screening`, the step logs a warning and keeps the current
   template; for other statuses the restore is skipped when the Screening
   template cannot be identified; a restore falls back to the product's
   default processing template, with a warning, when the product has no
   template named `Purchase`; a Marketplace or connection error while the
   template is set or restored is logged and the order keeps its current
   template, still waiting in Screening and still continuing otherwise;
   `shared.py` holds common
   utilities, the `SelectFlexDiscounts` step that reads the Airtable discount
   store and ranks the candidate codes of new/upsize lines (selection rules in
   `flows/utils/flex_discounts.py`; the Adobe client then cascades through the
   ranked codes on `PREVIEW` rejection and commits only the requested, confirmed
   code on the `NEW` order, and `RecordDiscountRedemptions` records the codes the
   completed order redeemed, read from its `flexibleDiscounts` parameter), and the
   flexible-discount-code-per-line validation used by
   switch/renewal fulfillment. A transfer of a lapsed membership (every item
   past its renewal date) that the mass migration has not processed is revived:
   validation accepts the lines the client chose, or adds the expired items
   when the order has none, instead of failing with `VIPM0018`, and `transfer.py`
   submits the Adobe transfer, keeps its id in `adobeOrderIds`, and once Adobe
   completes it places a new order for the order lines, with the same purchase
   steps as the reseller-change account revival. A global sales customer's
   revival fails with `VIPM0062`, since it does not handle deployments.
3. **Validation** (`flows/validation/`) — `validate_order()` in `base.py` routes to
   per-type validators (`purchase.py`, `change.py`, `transfer.py`, `termination.py`,
   `configuration.py`). A native configuration order that turns auto-renewal on
   (Adobe has it off) for an item whose `auto_renew_supported` box is unchecked in
   the Airtable SKU mapping fails validation with `VIPM0061`, because Adobe
   refuses that update with error 3120; renewal-wizard configuration orders skip
   this check. The validation payload lists subscriptions without their lines and
   external ids, so the check reads each subscription it needs from MPT. The platform calls configuration draft validation only when the
   product's "Configuration order validation (draft)" setting is on and a
   `ValidateConfigurationOrderDraft` webhook exists, so the configuration
   fulfillment flow runs the same check (`RejectUnsupportedAutoRenewal`, from
   `flows/utils/auto_renewal.py`) and fails the order with `VIPM0061` before any
   Adobe update.
4. **Sync** (`flows/sync/`) — Adobe-to-MPT synchronisation for `agreement.py`,
   `subscription.py`, and `asset.py`, with `price_manager.py` for pricing. A
   scheduled (`1009`) Adobe subscription carries pre-activation data, so until it
   activates the agreement sync updates only its `autoRenew` flag and its Renewal
   quantity and Last sync date parameters on the Marketplace subscription.
   Administrative items, one-time with no quantity (`terms.model` `one-time` and
   `quantityNotApplicable`), such as the renewal marker without line changes or
   Reseller Transfer, are not Adobe products: the agreement sync skips their
   lines, and `SetupContext` leaves them out of an order's downsize, upsize, and
   new lines. Order and agreement lines do not carry these item properties, so
   both read them from the catalog in one call.
5. **Integration clients** — the Adobe client (`adobe/`), Airtable (`airtable/`),
   and notification helpers (`notifications.py`) wrap external systems.

## Normal-order flexible discounts

Purchase and change validation and fulfillment rank new/upsize candidates using
the customer's license or consumable discount level and applicable 3YC price
window. Preview cascades through all ranked candidates; the bound is one call
per candidate plus a final undiscounted preview, rather than a fixed retry limit.
Candidate assembly only proposes store rows whose `enrichment_status` is
`COMPLETE` (rows still pending curation are never used), reads the 3YC term
from both the customer's commitment and its pending commitment request, extends a reusable code's window to its lock
end date only for customers who already hold it, and resolves the discount
level silently (no operations alert) because ranking is best effort.

While an Adobe order is `OPEN`, the order's `flexibleDiscounts` JSON stores each
preview-confirmed proposal as `requestedFlexDiscountCode`. On `COMPLETE`, these
proposals are reconciled with the committed Adobe response and replaced by
`flexDiscountCode` entries for successfully applied requested codes. Pending
proposals and discounts auto-applied by Adobe are not recorded as redemptions.
Previously stored `flexDiscountCode` entries can also be reconciled on retry.
Older pending orders that retained no requested codes cannot reconstruct their
selection from this parameter.

Redemption reads and writes are best effort after order completion. Failures
notify operations for manual backfill and allow agreement parameter cleanup and
synchronization to continue.

`flexibleDiscounts` is agreement-scoped, so the platform pre-fills a new order
with the value the agreement still holds. Every flow that records codes on it
clears the agreement value once the order completes (`NullifyFlexDiscountParam`):
purchase, change, switch, reseller transfer, lapsed-membership transfer and
both renewal flows. Purchase,
change, switch and renew now also discard a value the order did not write
(`DiscardCarriedOverFlexDiscounts`, while the order has no Adobe order id yet),
so a value left on an agreement is never read as this order's redemptions.
Renew now records its codes the way `SubmitNewOrder` does, with
`set_flex_discounts_parameter` on the completed `RENEWAL` order: one entry per
line with its `extLineItemNumber`, restricted to the code the plan selected
for the line (inherited codes excluded). The at-anniversary renewal places no
Adobe order, so it records one entry per subscription it applied a code on,
renewing and net-new alike, without `extLineItemNumber`, leaving out inherited
codes and codes Adobe did not confirm.

Mid-term upgrade (`SWITCH`) orders do not select candidates from the store: the
`switchPayload` already carries at most one `flexDiscountCodes` entry per line
item. `PREVIEW_SWITCH` validates those codes, and the `SWITCH` order commits
only the requested codes the preview applied (result `SUCCESS`). A code the
preview did not apply is dropped from its line and operations are warned; the
order is not failed. Auto-applied reusable discounts are not echoed back. The
applied codes follow the same `flexibleDiscounts` pending/complete lifecycle and
redemption recording described above.

Change-order late renewals (lines `CheckManualRenewalSubscriptions` moves to an
Adobe `RENEWAL` because the subscription is in `MANUAL_RENEWAL`) get the same
automatic best-code choice, restricted to store codes whose
`applicable_order_types` include `RENEWAL` (or are blank); `INTRO` codes never
apply. The renewal is first probed without codes, so an offer Adobe cannot renew
is still diverted to a new order; `PreviewRenewalOrders` then proposes the best
candidate on each `PREVIEW_RENEWAL` line and cascades on rejection, and
`SubmitRenewalOrders` commits only the requested code the preview applied,
re-shaping each preview line into a request line (no `pricing` or
`flexDiscounts`). That preview is priced (`fetch-price`), and `UpdatePrices`,
which runs after both previews, prices each late-renewal line at its
`discountedPartnerPrice`; a line with an excess quantity gets the
quantity-weighted blend of the renewal price and its new-line price, rounded to
2 decimals, and is only repriced when both prices are known, so a retry never
re-blends it. The accepted code and the renewal price are kept on the line's
`lateRenewalsInfo` entry (`flex_discount_code`, `renewal_unit_price`) across
retries, and `RecordRenewalFlexDiscounts` adds the
applied codes to `flexibleDiscounts` as entries without `extLineItemNumber`
(the `RENEWAL` lines are numbered apart from the `NEW` order lines), from which
the redemptions are recorded. An excess quantity above the subscription's
current quantity stays a new line and gets `NEW` codes.

Change-order validation runs the same split and priced renewal preview in
validation mode (`is_validation=True`), so the draft shows the renewal price and
discount the order will be fulfilled with: the split is always read from Adobe
and never persisted to `lateRenewalsInfo`, no existing `RENEWAL` order is looked
up, and a failed renewal preview is a draft error (`VIPM0043`) instead of a
failed order. Each validation of a draft with new or upsize lines therefore
reads the customer's subscriptions and runs one or more `PREVIEW_RENEWAL` calls
when a line is in `MANUAL_RENEWAL`. Fulfillment reads the state again and stays
authoritative if the subscription changed in between. Transfer and
reseller-transfer late renewals do not select renewal codes.

## Major components

| Package / module | Responsibility |
|---|---|
| `adobe_vipm/flows/` | Order fulfilment, validation, and sync orchestration |
| `adobe_vipm/adobe/client.py` + `adobe/mixins/` | Adobe VIPM API client (customer, order, subscription, transfer, deployment, reseller mixins) |
| `adobe_vipm/adobe/config.py` | `Config` singleton: authorizations, resellers, countries |
| `adobe_vipm/airtable/models.py` | `pyairtable` models for migration, pricing, SKU-mapping data, and discount code/redemption persistence |
| `adobe_vipm/notifications.py` | Microsoft Teams alerts (Adaptive Cards via `requests`) and MPT notifications (Jinja2 templates) |
| `adobe_vipm/management/commands/` | Worker commands for transfers, 3YC, resellers, and sync |

## Management commands

Run by the worker (locally via `make run` + the Django management interface, and
in deployment as worker jobs / CronJobs):

- `create_resellers` — create resellers in Adobe VIP Marketplace from an Excel file
- `process_transfers`, `check_running_transfers` — process and monitor agreement transfers
- `process_3yc`, `sync_3yc_enrol`, `process_3yc_expiration_notifications` — three-year-commitment lifecycle and expiration notifications
- `sync_agreements` — synchronise agreements from Adobe to MPT
- `check_gc_agreement_deployments` — verify global-customer agreement deployments

## External integrations

Adobe VIPM API (`adobe/`), Airtable (`airtable/`), the MPT API (via the SDK),
Microsoft Teams, NAV, and AWS SES email. See
[external-integrations.md](external-integrations.md) for purpose, auth, and
configuration of each.

## Boundaries

- External systems are reached only through their client module (`adobe/`,
  `airtable/`, `notifications.py`); flows depend on those clients, not raw HTTP.
- Configuration is read through Django settings / `EXTENSION_CONFIG`, not from the
  environment directly inside business logic. Adobe credentials and
  authorizations are loaded from mounted JSON files (see
  [deployment.md](deployment.md)).

## Deployment shape

Deployed from `deployment-manifest.yaml` as an **api** workload (webhooks and the
validation endpoint), a **worker** workload, and **CronJobs** for the management
commands. The container image is built from the multi-stage `Dockerfile` and
started via `swoext run`. See [deployment.md](deployment.md) for configuration.

## Related documentation

- [local-development.md](local-development.md) — local setup and run
- [contributing.md](contributing.md) — development workflow and commands
- [testing.md](testing.md) — test strategy and execution
- [deployment.md](deployment.md) — configuration and deployment model
- [external-integrations.md](external-integrations.md) — external systems
- [renew-now.md](renew-now.md) — renew-now fulfilment flow: return window and
  committed flex discount codes
- [partial-returns.md](partial-returns.md) — change-order downsizes: returnable
  pool, per-line return or deferral, renewal quantity reconciliation and error
  handling
- [migrations.md](migrations.md) — migration workflow

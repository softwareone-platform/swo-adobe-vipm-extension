import pytest

from adobe_vipm.flows.constants import Param
from adobe_vipm.flows.sync.agreement import AgreementSyncer


@pytest.fixture
def mock_check_update_airtable_missing_deployments(mocker, mocked_agreement_syncer):
    return mocker.patch.object(
        AgreementSyncer, "_check_update_airtable_missing_deployments", spec=True
    )


@pytest.fixture
def mock_process_orphaned_deployment_subscriptions(mocker, mocked_agreement_syncer):
    return mocker.patch.object(
        AgreementSyncer, "_process_orphaned_deployment_subscriptions", spec=True
    )


@pytest.fixture
def mock_get_transfer_by_authorization_membership_or_customer(mocker, mocked_agreement_syncer):
    return mocker.patch(
        "adobe_vipm.airtable.models.get_transfer_by_authorization_membership_or_customer", spec=True
    )


@pytest.fixture
def mpt_scheduled_subscription_factory(subscriptions_factory):
    def factory(
        *,
        auto_renew,
        renewal_quantity,
        subscription_id="SUB-1000-2000-3000",
        adobe_subscription_id="86e53d5d5941a299e229a1da8177d3NA",
    ):
        subscription = subscriptions_factory(
            subscription_id=subscription_id,
            adobe_subscription_id=adobe_subscription_id,
            auto_renew=auto_renew,
        )[0]
        subscription["parameters"]["fulfillment"].append({
            "externalId": Param.RENEWAL_QUANTITY.value,
            "value": renewal_quantity,
        })
        return subscription

    return factory

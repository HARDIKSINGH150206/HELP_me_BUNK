"""The api and worker-erp agree on where the ERP token lives (SYNC-11, ERP-08, ERP-09)."""

import uuid

from app.core.erp_token import token_key
from app.erp.credentials import TokenCache


def test_api_and_worker_use_one_token_key() -> None:  # ERP-08, ERP-09
    user_id = uuid.uuid4()
    assert token_key(user_id) == TokenCache.key(user_id) == f"erp:token:{user_id}"

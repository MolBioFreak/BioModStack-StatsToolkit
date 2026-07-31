from __future__ import annotations

import os


TEST_SOURCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
TEST_IMAGE_DIGEST = "sha256:" + "89abcdef" * 8

# Deployment identity is mandatory at configuration construction time. Some test
# modules construct Settings during import, so establish explicit valid fixture
# receipts before collection rather than weakening the production contract.
os.environ["BMS_STATS_SOURCE_REVISION"] = TEST_SOURCE_REVISION
os.environ["BMS_STATS_BUILT_SOURCE_REVISION"] = TEST_SOURCE_REVISION
os.environ["BMS_STATS_IMAGE_DIGEST"] = TEST_IMAGE_DIGEST

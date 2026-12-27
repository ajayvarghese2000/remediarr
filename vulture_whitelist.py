# Vulture false positives: these are only referenced via FastAPI route/event
# decorators or pytest autouse fixtures, so vulture can't see they're used.
# This file is NOT for silencing genuinely dead code — real orphaned
# functions/modules should be deleted, not whitelisted.
root  # app/main.py — FastAPI route
health  # app/main.py — FastAPI route
health_detailed  # app/main.py — FastAPI route
on_startup  # app/main.py — FastAPI startup event
jellyseerr_webhook  # app/webhooks/router.py — FastAPI route
sonarr_webhook  # app/webhooks/router.py — FastAPI route
radarr_webhook  # app/webhooks/router.py — FastAPI route
isolate_replacements  # tests/conftest.py, pytest autouse fixture
_clean_pending  # tests/test_router_auth.py — pytest autouse fixture
_stub_series  # tests/test_all_seasons_season0.py — pytest autouse fixture
_fast_retries  # tests/test_health_multi_instance.py — pytest autouse fixture

# FastAPI route decorators, dependencies and middleware
save_rules
sonarr_instance_webhook
radarr_instance_webhook
import_instances
configure_hooks
reveal_header
setup_hooks
disable_service
reconcile_imports
dashboard
ui_headers
validation
# Pydantic field validators and runtime mirrors of app/config.py
model_config
validate_issue_types
validate_keywords
check_url
check_name
SEERR_CLOSE_ISSUES
SEERR_COMMENT_ON_ACTION
REMEDIARR_ISSUE_COOLDOWN_SEC

# Account routes and SQLite connection settings
create_admin
sign_in
sign_out
update_account
row_factory

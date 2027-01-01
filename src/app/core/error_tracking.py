import sentry_sdk

from app.core.config import settings


def configure_error_tracking() -> None:
    """Report unhandled errors when SENTRY_DSN is set.

    Only the error and where it happened are sent: headers, cookies, bodies and local
    variables hold session tokens and customer data, and the SDK collects them by default.
    """
    if not settings.sentry_dsn:
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.environment,
        max_request_body_size="never",
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "off"}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
    )

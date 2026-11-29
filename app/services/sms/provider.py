from app.services.sms.base import SMSProvider
from app.services.sms.console import ConsoleSMSProvider


def get_sms_provider() -> SMSProvider:
    return ConsoleSMSProvider()

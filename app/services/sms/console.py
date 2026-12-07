import logging

from app.services.sms.base import SMSProvider


logger = logging.getLogger(__name__)


class ConsoleSMSProvider(SMSProvider):

    def send_otp(self, phone_number: str, otp: str) -> None:
        # This placeholder intentionally fails closed. Logging OTPs can expose
        # account access, and reporting success without delivery traps users.
        raise RuntimeError("No SMS delivery provider is configured.")

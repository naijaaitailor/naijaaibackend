import logging

from app.services.sms.base import SMSProvider


logger = logging.getLogger(__name__)


class ConsoleSMSProvider(SMSProvider):

    def send_otp(self, phone_number: str, otp: str) -> None:
        logger.info(
            "OTP DELIVERY | phone=%s | otp=%s",
            phone_number,
            otp,
        )

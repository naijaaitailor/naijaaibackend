from abc import ABC, abstractmethod


class SMSProvider(ABC):

    @abstractmethod
    def send_otp(self, phone_number: str, otp: str) -> None:
        raise NotImplementedError

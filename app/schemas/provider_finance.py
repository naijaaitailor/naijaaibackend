from pydantic import BaseModel, Field, field_validator


class BankAccountReplace(BaseModel):
    bank_code: str = Field(pattern=r"^\d{1,10}$")
    account_number: str = Field(pattern=r"^\d{10}$")
    current_password: str = Field(min_length=1, max_length=72)

    @field_validator("bank_code")
    @classmethod
    def trim_bank_code(cls, value: str) -> str:
        return value.strip()


class ReceivableReview(BaseModel):
    approve_recovery: bool
    reason: str = Field(min_length=5, max_length=500)


class SettlementApproval(BaseModel):
    reason: str | None = Field(default=None, max_length=500)

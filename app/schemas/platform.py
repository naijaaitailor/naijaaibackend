from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class RewardOption(BaseModel):
    plan_slug: str = Field(min_length=2, max_length=140, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    days: int = Field(ge=1, le=3660)


class ReferralMilestoneConfig(BaseModel):
    count: int = Field(ge=1, le=100_000)
    options: list[RewardOption] = Field(min_length=1, max_length=10)


class ReferralProgramConfig(BaseModel):
    enabled: bool = True
    eligibility_event: str = Field(pattern="^(verified_registration|first_subscription)$")
    expiration_days: int = Field(ge=1, le=3650)
    milestones: list[ReferralMilestoneConfig] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def unique_milestones(self):
        counts = [item.count for item in self.milestones]
        if counts != sorted(set(counts)):
            raise ValueError("Milestone counts must be unique and ordered from lowest to highest.")
        return self


class AIBillingConfig(BaseModel):
    free_quota: int = Field(ge=0, le=100_000)
    price_kobo: int = Field(ge=0, le=100_000_000)


class CommissionProgramConfig(BaseModel):
    seller_rate_bps: int = Field(default=200, ge=0, le=10_000)
    tailor_rate_bps: int = Field(default=300, ge=0, le=10_000)
    fee_policy: str = Field(default="deduct_from_provider", pattern="^deduct_from_provider$")
    collection_enabled: bool = False

    @model_validator(mode="after")
    def keep_collection_disabled_until_payment_rules_are_approved(self):
        if self.collection_enabled:
            raise ValueError("Commission collection remains disabled until the final fee policy is approved and payment flows are configured.")
        return self


class DiscoveryConfig(BaseModel):
    nearby_radius_km: int = Field(default=50, ge=1, le=500)


class PlatformConfig(BaseModel):
    ai_billing: AIBillingConfig
    referral_program: ReferralProgramConfig
    commission_program: CommissionProgramConfig = Field(default_factory=CommissionProgramConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)


class ReferralAwardOut(BaseModel):
    id: int
    milestone_count: int
    reward_options: list[RewardOption]
    status: str
    expires_at: datetime
    awarded_at: datetime | None
    subscription_id: int | None


class ReferralSummaryOut(BaseModel):
    code: str
    total_referrals: int
    eligible_referrals: int
    pending_referrals: int
    awards: list[ReferralAwardOut]


class ReferralAwardClaim(BaseModel):
    plan_slug: str = Field(min_length=2, max_length=140, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


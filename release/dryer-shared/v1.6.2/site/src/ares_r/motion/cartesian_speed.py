"""Versioned Cartesian speed resolution shared by demos, skills and UI adapters.

Orientation speed is NOT a joint-speed limit. Resolving a profile does not grant
motion authorization or commissioning; the caller retains that responsibility.
"""
from dataclasses import asdict, dataclass, replace
import math


@dataclass(frozen=True)
class CartesianSpeed:
    revision: str
    linear_speed_mm_s: float
    linear_acceleration_mm_s2: float
    orientation_speed_rad_s: float = .2
    orientation_acceleration_rad_s2: float = .2
    speed_envelope_id: str = 'legacy'

    def validate(self):
        if not self.revision:
            raise ValueError('SPEED_REVISION_REQUIRED')
        for key in ('linear_speed_mm_s','linear_acceleration_mm_s2','orientation_speed_rad_s','orientation_acceleration_rad_s2'):
            value=getattr(self,key)
            if isinstance(value,bool) or not math.isfinite(value) or not 0<value:
                raise ValueError('INVALID_CARTESIAN_SPEED:'+key)
        return self

    def apply(self,segment):
        self.validate()
        values=asdict(self);values.pop('revision')
        return replace(segment,**values)


def resolve_speed(profile, stage, *, legacy_speed_mm_s=20., legacy_acceleration_mm_s2=100.):
    """Exact stage override, then defaults; no hidden arm- or demo-specific rules."""
    if profile.get('schema_version')!=1 or not profile.get('revision'):
        raise ValueError('VERSIONED_CARTESIAN_PROFILE_REQUIRED')
    allowed=set(CartesianSpeed.__dataclass_fields__)-{'revision'}
    values=dict(linear_speed_mm_s=legacy_speed_mm_s,speed_envelope_id=profile.get('speed_envelope_id','legacy'),
                linear_acceleration_mm_s2=legacy_acceleration_mm_s2)
    for source in [profile.get('defaults',{}),profile.get('stages',{}).get(stage,{})]:
        if set(source)-allowed:raise ValueError('UNKNOWN_CARTESIAN_SPEED_FIELD')
        values.update(source)
    return CartesianSpeed(revision=profile['revision'],**values).validate()

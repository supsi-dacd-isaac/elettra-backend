"""Verified current identity context, independent of historical work attribution."""
from sqlalchemy import select

from app.core.supervision_definitions import STORED_ROLES
from app.models import GtfsAgencies


class IdentityAgencyError(RuntimeError):
    """An ordinary/invalid identity cannot become global through missing data."""


def is_global_supervisor(user):
    return user.role == 'supervisor' and user.company_id is None


async def verified_identity_agency(db, user, *, agency_name=None):
    if user.role not in STORED_ROLES:
        raise IdentityAgencyError('Verified identity context is unavailable.')
    if is_global_supervisor(user):
        # Even an old internal display hint cannot attribute a global actor to
        # its former agency. There is no agency lookup in this branch.
        return None, None
    if user.company_id is None:
        raise IdentityAgencyError('Verified identity context is unavailable.')
    if agency_name is None:
        agency_name = await db.scalar(select(GtfsAgencies.agency_name).where(GtfsAgencies.id == user.company_id))
    if not isinstance(agency_name, str) or not agency_name.strip():
        raise IdentityAgencyError('Verified identity context is unavailable.')
    return user.company_id, agency_name[:500]

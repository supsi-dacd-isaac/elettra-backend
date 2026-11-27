"""Explicit supervisor surface; HTTP method alone is never authorization."""

from fastapi import HTTPException, Request


# Private work is inspected only through the dedicated APIs added in step 6.
# These existing reads use local SQL/configuration, without external jobs.
SUPERVISOR_ROUTES = frozenset({
    ('GET', '/auth/me'),
    ('PUT', '/auth/me'),
    ('PUT', '/auth/me/password'),
    ('POST', '/auth/logout'),
    ('GET', '/api/v1/agency/agencies/{agency_id}'),
    ('GET', '/api/v1/user/bus-manufacturers/'),
    ('GET', '/api/v1/user/bus-manufacturers/{manufacturer_id}/models'),
    ('GET', '/api/v1/gtfs/datasets'),
    ('GET', '/api/v1/economic/defaults'),
})


def enforce_supervisor_route(user, request: Request) -> None:
    if user.role != 'supervisor':
        return
    route = request.scope.get('route')
    if (request.method, getattr(route, 'path', None)) not in SUPERVISOR_ROUTES:
        raise HTTPException(status_code=403, detail={
            'code': 'supervision_forbidden',
            'message': 'This operation is not available to the read-only supervisor.',
        })


def enforce_route_roles(user, request: Request):
    """Audit role denials at the credential boundary, before route execution."""
    def walk(dependency):
        allowed = getattr(dependency.call, 'allowed_roles', None)
        if allowed is not None and user.role not in allowed:
            raise HTTPException(status_code=403, detail=f'Access denied. Required role: {dependency.call.required_role}')
        for child in dependency.dependencies:
            walk(child)
    route = request.scope.get('route')
    if hasattr(route, 'dependant'):
        walk(route.dependant)

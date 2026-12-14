"""Validate a candidate image's configuration without opening any connections."""
import argparse
import sys

from app.core.deployment import check_release_settings, validate_deployment_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("api", "worker"))
    role = parser.parse_args().role
    try:
        validate_deployment_environment(role)
        from app.core.config import get_settings
        settings = get_settings(strict_file=True)
        check_release_settings(role, settings)
    except (ValueError, RuntimeError, OSError) as error:
        print(f"Invalid {role} configuration: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

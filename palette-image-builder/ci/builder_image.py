#!/usr/bin/env python3
"""Accept only an immutable PIB digest owned by the workflow repository owner."""
import argparse
import re


def docker_reference(resource, owner):
    pattern = rf'ghcr:{re.escape(owner.lower())}/palette-image-builder(?:-[a-z0-9._-]+)?@sha256:[0-9a-f]{{64}}'
    if not re.fullmatch(pattern, resource):
        raise ValueError('image_resource must be an immutable PIB ghcr: digest for this repository owner')
    return 'ghcr.io/' + resource.removeprefix('ghcr:')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('resource')
    parser.add_argument('--owner', required=True)
    args = parser.parse_args()
    try:
        print(docker_reference(args.resource, args.owner))
    except ValueError as error:
        parser.error(str(error))
